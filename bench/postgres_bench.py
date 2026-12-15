"""PostgreSQL baseline: the same rows and the same queries, with a sensible index set.

This is not a strawman. The indexes below are what a careful engineer would
add for these queries in a row store: a composite B-tree on the filter
columns, B-trees for the lookups, a GIN index for the array column.
"""

from __future__ import annotations

import random
import threading
import time

import psycopg

from .common import Timer, log, summarize_ms
from .queries import CONCURRENCY_MIX, QUERIES

DDL = """
DROP TABLE IF EXISTS leads;
DROP TABLE IF EXISTS signals;
CREATE TABLE leads (
    lead_id bigint PRIMARY KEY,
    company_id integer NOT NULL,
    company_name text NOT NULL,
    company_domain text NOT NULL,
    country text NOT NULL,
    industry text NOT NULL,
    employee_band smallint NOT NULL,
    founded_year smallint NOT NULL,
    funding_stage text NOT NULL,
    tech_tags text[] NOT NULL,
    full_name text NOT NULL,
    title text NOT NULL,
    seniority text NOT NULL,
    department text NOT NULL,
    email text NOT NULL,
    email_status text NOT NULL,
    phone text NOT NULL,
    source text NOT NULL,
    intent_score smallint NOT NULL,
    lead_score smallint NOT NULL,
    grade text NOT NULL,
    last_verified_at date NOT NULL,
    updated_at timestamp NOT NULL
);
CREATE TABLE signals (
    company_id integer NOT NULL,
    ts timestamp NOT NULL,
    signal_type text NOT NULL,
    strength smallint NOT NULL
);
"""

INDEXES = [
    "CREATE INDEX leads_filter_idx ON leads (country, industry, employee_band, seniority)",
    "CREATE INDEX leads_email_idx ON leads (email)",
    "CREATE INDEX leads_domain_idx ON leads (company_domain)",
    "CREATE INDEX leads_company_idx ON leads (company_id)",
    "CREATE INDEX leads_tags_gin ON leads USING gin (tech_tags)",
    "CREATE INDEX leads_grade_intent_idx ON leads (grade, intent_score DESC)",
    "CREATE INDEX signals_type_ts_idx ON signals (signal_type, ts, company_id)",
]


def connect(dsn: str) -> psycopg.Connection:
    return psycopg.connect(dsn, autocommit=True)


def load(dsn: str, leads_csv: str, signals_csv: str) -> dict:
    t: dict = {}
    with connect(dsn) as c:
        c.execute(DDL)
        for table, path in (("leads", leads_csv), ("signals", signals_csv)):
            with Timer() as tm:
                with c.cursor().copy(f"COPY {table} FROM STDIN WITH (FORMAT csv)") as cp, open(path, "rb") as f:
                    while chunk := f.read(8 << 20):
                        cp.write(chunk)
            t[f"copy_{table}_s"] = round(tm.seconds, 1)
            log.info("COPY %s in %.1fs", table, tm.seconds)
        with Timer() as tm:
            for ddl in INDEXES:
                c.execute(ddl)
        t["create_indexes_s"] = round(tm.seconds, 1)
        with Timer() as tm:
            c.execute("VACUUM (ANALYZE) leads")
            c.execute("VACUUM (ANALYZE) signals")
        t["vacuum_analyze_s"] = round(tm.seconds, 1)
    return t


def storage(dsn: str) -> list[dict]:
    with connect(dsn) as c:
        rows = c.execute("""
            SELECT relname, (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I', relname), false, true, '')))[1]::text::bigint,
                   pg_relation_size(relid) AS heap,
                   pg_indexes_size(relid) AS indexes,
                   pg_total_relation_size(relid) AS total
            FROM pg_stat_user_tables ORDER BY relname
        """).fetchall()
        idx = c.execute("""
            SELECT indexrelname, pg_relation_size(indexrelid) FROM pg_stat_user_indexes ORDER BY 2 DESC
        """).fetchall()
    out = [{"table": r[0], "rows": int(r[1]), "heap_bytes": int(r[2]), "index_bytes": int(r[3]),
            "total_bytes": int(r[4])} for r in rows]
    for r in out:
        r["total_bytes_per_row"] = round(r["total_bytes"] / r["rows"], 1) if r["rows"] else None
    return out + [{"index": i[0], "bytes": int(i[1])} for i in idx]


def run_queries(dsn: str, params: dict, warmup: int = 2, runs: int = 15) -> dict:
    results: dict = {}
    with connect(dsn) as c:
        for query in QUERIES:
            sql = query.pg.format(**params)
            for _ in range(warmup):
                c.execute(sql).fetchall()
            samples, rows = [], []
            for _ in range(runs):
                with Timer() as tm:
                    rows = c.execute(sql).fetchall()
                samples.append(tm.seconds)
            plan = c.execute("EXPLAIN " + sql).fetchall()
            stats = summarize_ms(samples)
            stats["result_rows"] = len(rows)
            stats["first_ids"] = [str(r[0]) for r in rows[:5]]
            stats["plan_top"] = [p[0].strip() for p in plan[:4]]
            results[query.name] = stats
            log.info("%-18s postgres         p50 %8.1f ms", query.name, stats["p50_ms"])
    return results


def concurrency(dsn: str, params: dict, levels=(1, 2, 4, 8, 16), seconds: float = 15.0) -> list[dict]:
    by_name = {x.name: x for x in QUERIES}
    mix = [by_name[n].pg.format(**params) for n in CONCURRENCY_MIX]
    out = []
    for n in levels:
        lat: list[float] = []
        lock = threading.Lock()
        errors = [0]
        stop_at = time.perf_counter() + seconds

        def worker(seed: int):
            rnd = random.Random(seed)
            mine = []
            with connect(dsn) as c:
                while time.perf_counter() < stop_at:
                    sql = rnd.choice(mix)
                    t0 = time.perf_counter()
                    try:
                        c.execute(sql).fetchall()
                    except Exception:
                        with lock:
                            errors[0] += 1
                        continue
                    mine.append(time.perf_counter() - t0)
            with lock:
                lat.extend(mine)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        t0 = time.perf_counter()
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        wall = time.perf_counter() - t0
        row = {"workers": n, "queries": len(lat), "qps": round(len(lat) / wall, 1), "errors": errors[0]}
        if lat:
            row.update(summarize_ms(lat))
        out.append(row)
        log.info("pg concurrency %2d workers: %.1f qps, p95 %s ms", n, row["qps"], row.get("p95_ms"))
    return out
