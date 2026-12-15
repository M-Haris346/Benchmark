"""Run the whole benchmark and write results/results.json.

    python -m bench.run --scale 10000000
    python -m bench.run --scale 200000 --runs 5 --concurrency-seconds 3   # quick check
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import sys
import tempfile

from . import clickhouse_bench as chb
from .common import Timer, log, machine_info, write_json


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scale", type=int, default=10_000_000, help="number of leads (default 10M)")
    ap.add_argument("--data-dir", default=os.environ.get("BENCH_DATA_DIR", "./.chdata"))
    ap.add_argument("--runs", type=int, default=15, help="timed runs per query")
    ap.add_argument("--warmup", type=int, default=2)
    ap.add_argument("--concurrency-seconds", type=float, default=15.0)
    ap.add_argument("--concurrency-levels", default="1,2,4,8,16")
    ap.add_argument("--dedup-rows", type=int, default=2_000_000)
    ap.add_argument("--postgres-dsn", default=os.environ.get("BENCH_PG_DSN"),
                    help="e.g. postgresql://postgres:bench@localhost/bench ; omit to skip Postgres")
    ap.add_argument("--out", default="results.json")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)

    levels = tuple(int(x) for x in args.concurrency_levels.split(","))
    result: dict = {
        "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "machine": machine_info(),
        "scale": args.scale,
        "settings": {k: v for k, v in vars(args).items() if k != "postgres_dsn"},
    }

    s = chb.connect(args.data_dir)
    result["clickhouse_version"] = chb.scalar(s, "SELECT version()")
    with Timer() as tm:
        result["clickhouse_load"] = chb.load(s, args.scale)
    result["clickhouse_load"]["total_s"] = round(tm.seconds, 1)
    result["clickhouse_storage"] = chb.storage(s)
    result["clickhouse_columns"] = chb.column_sizes(s)
    params = chb.lookup_params(s, args.scale)
    result["lookup_params"] = params
    result["data_profile"] = profile(s)

    result["clickhouse_queries"] = chb.run_queries(s, params, args.warmup, args.runs)
    result["clickhouse_concurrency"] = chb.concurrency(s, params, levels=levels, seconds=args.concurrency_seconds)
    result["clickhouse_projection"] = chb.projection_test(s, params)
    result["clickhouse_condition_cache"] = chb.condition_cache_test(s, params)
    result["clickhouse_dedup"] = chb.dedup_test(s, min(args.dedup_rows, args.scale))
    result["clickhouse_small_inserts"] = chb.small_inserts_test(s)

    if args.postgres_dsn:
        from . import postgres_bench as pgb

        with tempfile.TemporaryDirectory() as tmp:
            leads_csv, sig_csv = os.path.join(tmp, "leads.csv"), os.path.join(tmp, "signals.csv")
            os.chmod(tmp, 0o755)
            with Timer() as tm:
                chb.export_for_postgres(s, leads_csv, sig_csv)
            log.info("exported CSV for Postgres in %.1fs", tm.seconds)
            result["postgres_load"] = pgb.load(args.postgres_dsn, leads_csv, sig_csv)
        result["postgres_storage"] = pgb.storage(args.postgres_dsn)
        result["postgres_queries"] = pgb.run_queries(args.postgres_dsn, params, args.warmup, args.runs)
        result["postgres_concurrency"] = pgb.concurrency(args.postgres_dsn, params, levels=levels,
                                                         seconds=args.concurrency_seconds)
        result["parity"] = parity(result)

    result["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    write_json(args.out, result)
    return 0


def profile(s) -> dict:
    """A few distribution facts so readers can see the data is skewed, not uniform."""
    import json

    def rows(sql):
        txt = chb.q(s, sql, "JSONEachRow").bytes().decode()
        return [json.loads(x) for x in txt.splitlines() if x.strip()]

    return {
        "distinct_companies": int(chb.scalar(s, "SELECT uniqExact(company_id) FROM leads_by_id")),
        "max_leads_per_company": int(chb.scalar(
            s, "SELECT max(c) FROM (SELECT count() c FROM leads_by_id GROUP BY company_id)")),
        "median_leads_per_company": float(chb.scalar(
            s, "SELECT median(c) FROM (SELECT count() c FROM leads_by_id GROUP BY company_id)")),
        "top_countries_pct": rows("SELECT country, round(100 * count() / (SELECT count() FROM leads_by_id), 1) AS pct "
                                  "FROM leads_by_id GROUP BY country ORDER BY pct DESC LIMIT 5"),
        "grade_pct": rows("SELECT grade, round(100 * count() / (SELECT count() FROM leads_by_id), 1) AS pct "
                          "FROM leads_by_id GROUP BY grade ORDER BY grade"),
        "email_missing_pct": float(chb.scalar(s, "SELECT round(100 * countIf(email = '') / count(), 1) FROM leads_by_id")),
        "phone_missing_pct": float(chb.scalar(s, "SELECT round(100 * countIf(phone = '') / count(), 1) FROM leads_by_id")),
        "a_plus_without_email": int(chb.scalar(s, "SELECT countIf(grade = 'A+' AND email = '') FROM leads_by_id")),
        "matches_q1": int(chb.scalar(s, "SELECT count() FROM leads_by_id WHERE country='US' AND industry='SaaS' "
                                        "AND employee_band IN (3,4) AND seniority IN ('VP','C-level') AND email_status='valid'")),
        "matches_q2": int(chb.scalar(s, "SELECT count() FROM leads_by_id WHERE country='PK' AND industry='Fintech' "
                                        "AND seniority='Founder'")),
    }


def parity(result: dict) -> dict:
    """Do all three ClickHouse layouts and Postgres return the same rows?"""
    out = {}
    for name, qres in result["clickhouse_queries"].items():
        lay = qres["layouts"]
        shas = {v["result_sha1"] for v in lay.values()}
        ch_first = next(iter(lay.values()))["first_ids"]
        pg = result["postgres_queries"][name]
        out[name] = {
            "clickhouse_layouts_identical": len(shas) == 1,
            "postgres_same_row_count": pg["result_rows"] == next(iter(lay.values()))["result_rows"],
            "postgres_same_first_rows": pg["first_ids"] == ch_first,
        }
    return out


if __name__ == "__main__":
    raise SystemExit(main())
