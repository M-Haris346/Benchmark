"""Correctness checks. Speed numbers mean nothing if the layouts return different rows."""

from __future__ import annotations

import hashlib
import os

import pytest

from bench import clickhouse_bench as chb
from bench.common import percentile
from bench.generate import lead_select
from bench.queries import QUERIES

SCALE = int(os.environ.get("TEST_SCALE", "50000"))


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    s = chb.connect(str(tmp_path_factory.mktemp("ch")))
    chb.load(s, SCALE, chunk=SCALE)
    return s


@pytest.fixture(scope="module")
def params(session):
    return chb.lookup_params(session, SCALE)


def test_generator_is_deterministic():
    import chdb

    a = chdb.query(lead_select(0, 2000, 1000), "CSV").bytes()
    b = chdb.query(lead_select(0, 2000, 1000), "CSV").bytes()
    assert hashlib.sha1(a).digest() == hashlib.sha1(b).digest()


def test_all_layouts_hold_the_same_rows(session):
    counts = {t: chb.scalar(session, f"SELECT count(), sum(cityHash64(lead_id, email, lead_score)) FROM {t}")
              for t in chb.LEAD_TABLES}
    assert len(set(counts.values())) == 1, counts


@pytest.mark.parametrize("query", QUERIES, ids=[q.name for q in QUERIES])
def test_every_layout_returns_identical_results(session, params, query):
    bodies = {t: chb.q(session, query.ch.format(t=t, **params) + chb.NO_CACHE).bytes() for t in chb.LEAD_TABLES}
    assert len(set(bodies.values())) == 1, {t: b[:80] for t, b in bodies.items()}
    assert bodies["leads_by_id"].strip(), f"{query.name} returned no rows; the test data is too small"


def test_lookup_params_exist(session, params):
    assert params["email"] and params["domain"]
    assert chb.scalar(session, f"SELECT count() FROM leads_by_id WHERE email = '{params['email']}'") != "0"


def test_dedup_keeps_newest_version(session):
    res = chb.dedup_test(session, base_rows=SCALE // 2)
    assert res["count_plain"] == res["base_rows"] + res["reingested_rows"]
    assert res["count_final"] == res["base_rows"]
    assert res["newest_version_kept"] is True
    assert res["count_plain_after_optimize"] == res["base_rows"]


def test_small_inserts_create_one_part_each(session):
    res = chb.small_inserts_test(session, inserts=20)
    assert res["one_row_per_insert"]["active_parts"] == 20
    assert res["one_batch_insert"]["active_parts"] == 1


def test_scores_and_grades_are_consistent(session):
    bad = chb.scalar(session, """
        SELECT count() FROM leads_by_id WHERE grade != multiIf(lead_score >= 80, 'A+', lead_score >= 65, 'A',
               lead_score >= 50, 'B', lead_score >= 35, 'C', 'D') OR lead_score > 100""")
    assert bad == "0"


@pytest.mark.skipif(not os.environ.get("BENCH_PG_DSN"), reason="set BENCH_PG_DSN to compare with Postgres")
def test_postgres_returns_the_same_rows(session, params, tmp_path):
    from bench import postgres_bench as pgb

    leads, sig = str(tmp_path / "l.csv"), str(tmp_path / "s.csv")
    chb.export_for_postgres(session, leads, sig)
    pgb.load(os.environ["BENCH_PG_DSN"], leads, sig)
    with pgb.connect(os.environ["BENCH_PG_DSN"]) as c:
        for query in QUERIES:
            pg_rows = c.execute(query.pg.format(**params)).fetchall()
            ch_body = chb.q(session, query.ch.format(t="leads_tuned", **params) + chb.NO_CACHE).bytes()
            ch_first = [ln.split(b",")[0].strip(b'"').decode() for ln in ch_body.splitlines()]
            assert [str(r[0]) for r in pg_rows] == ch_first, query.name


def test_percentile():
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50) == 5
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert percentile([42], 95) == 42
