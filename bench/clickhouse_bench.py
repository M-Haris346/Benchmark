"""ClickHouse side of the benchmark, run through chDB.

chDB is the ClickHouse engine (same MergeTree storage, same SQL) embedded in
the Python process. It has no network layer, no replication and no
ClickHouse Keeper, so it measures storage layout and query execution, not a
production cluster. See docs/METHODOLOGY.md.
"""

from __future__ import annotations

import hashlib
import random
import threading
import time

from chdb import session as chs

from .common import Timer, log, summarize_ms
from .generate import lead_select, signal_select
from .queries import CONCURRENCY_MIX, QUERIES
from .schema import DEDUP, LAYOUTS, SIGNALS

LEAD_TABLES = list(LAYOUTS)

# ClickHouse 25.x+ remembers which granules failed a predicate (the "query
# condition cache"). Repeating the same query in a benchmark would then
# measure the cache, not the layout, so it is switched off for every timed
# query. condition_cache_test() measures its effect separately.
NO_CACHE = " SETTINGS use_query_condition_cache = 0, use_query_condition_cache_for_top_k = 0"


def connect(path: str) -> chs.Session:
    return chs.Session(path)


def q(s: chs.Session, sql: str, fmt: str = "CSV"):
    return s.query(sql, fmt)


def scalar(s: chs.Session, sql: str):
    out = q(s, sql, "TabSeparated").bytes().decode().strip()
    return out


def load(s: chs.Session, scale: int, signals_per_lead: int = 3, chunk: int = 2_000_000) -> dict:
    """Create all tables and fill them. Returns load timings."""
    n_companies = max(1000, scale // 5)
    timings: dict = {"scale": scale, "companies_upper_bound": n_companies}
    for ddl in list(LAYOUTS.values()) + [SIGNALS]:
        q(s, ddl)

    existing = int(scalar(s, "SELECT count() FROM leads_by_id") or 0)
    if existing == scale:
        log.info("leads already loaded (%s rows), skipping generation", scale)
        timings["reused_existing_data"] = True
        return timings

    for t in LEAD_TABLES + ["signals"]:
        q(s, f"TRUNCATE TABLE {t}")

    with Timer() as tm:
        for start in range(0, scale, chunk):
            n = min(chunk, scale - start)
            q(s, f"INSERT INTO leads_by_id {lead_select(start, n, n_companies)}")
            log.info("generated leads %s..%s", start, start + n)
    timings["generate_leads_s"] = round(tm.seconds, 1)

    n_signals = scale * signals_per_lead
    with Timer() as tm:
        for start in range(0, n_signals, chunk * 2):
            n = min(chunk * 2, n_signals - start)
            q(s, f"INSERT INTO signals {signal_select(start, n, n_companies)}")
    timings["generate_signals_s"] = round(tm.seconds, 1)
    timings["signals_rows"] = n_signals

    # Copy the identical rows into the other layouts and time the insert:
    # this is the "how fast can each layout ingest" number.
    for t in LEAD_TABLES[1:]:
        with Timer() as tm:
            q(s, f"INSERT INTO {t} SELECT * FROM leads_by_id")
        timings[f"insert_{t}_s"] = round(tm.seconds, 1)
        timings[f"insert_{t}_rows_per_s"] = round(scale / tm.seconds)
        log.info("copied into %s in %.1fs", t, tm.seconds)

    # Merge every table down so all layouts are measured in the same steady state.
    for t in LEAD_TABLES + ["signals"]:
        with Timer() as tm:
            q(s, f"OPTIMIZE TABLE {t} FINAL")
        timings[f"optimize_{t}_s"] = round(tm.seconds, 1)
    return timings


def storage(s: chs.Session) -> list[dict]:
    rows = q(s, """
        SELECT table, sum(rows) AS rows, count() AS parts,
               sum(data_compressed_bytes) AS compressed,
               sum(data_uncompressed_bytes) AS uncompressed,
               sum(secondary_indices_compressed_bytes) AS skip_index_bytes,
               sum(primary_key_bytes_in_memory) AS primary_key_bytes
        FROM system.parts WHERE active AND database = currentDatabase()
        GROUP BY table ORDER BY table
    """, "JSONEachRow").bytes().decode()
    import json

    out = [json.loads(line) for line in rows.splitlines() if line.strip()]
    for r in out:
        for k in ("rows", "parts", "compressed", "uncompressed", "skip_index_bytes", "primary_key_bytes"):
            r[k] = int(r[k])
        r["compression_ratio"] = round(r["uncompressed"] / r["compressed"], 2) if r["compressed"] else None
        r["compressed_bytes_per_row"] = round(r["compressed"] / r["rows"], 1) if r["rows"] else None
        r["uncompressed_bytes_per_row"] = round(r["uncompressed"] / r["rows"], 1) if r["rows"] else None
    return out


def column_sizes(s: chs.Session, table: str = "leads_by_filter") -> list[dict]:
    import json

    rows = q(s, f"""
        SELECT name, type, data_compressed_bytes AS compressed, data_uncompressed_bytes AS uncompressed
        FROM system.columns WHERE database = currentDatabase() AND table = '{table}'
        ORDER BY compressed DESC
    """, "JSONEachRow").bytes().decode()
    out = [json.loads(line) for line in rows.splitlines() if line.strip()]
    for r in out:
        r["compressed"], r["uncompressed"] = int(r["compressed"]), int(r["uncompressed"])
        r["ratio"] = round(r["uncompressed"] / r["compressed"], 2) if r["compressed"] else None
    return out


def lookup_params(s: chs.Session, scale: int) -> dict:
    """Pick an email and a domain that exist, deterministically."""
    email = scalar(s, f"SELECT email FROM leads_by_id WHERE lead_id >= {scale // 2} AND email != '' ORDER BY lead_id LIMIT 1")
    domain = scalar(s, f"SELECT company_domain FROM leads_by_id WHERE lead_id >= {scale // 3} ORDER BY lead_id LIMIT 1")
    return {"email": email, "domain": domain}


def run_queries(s: chs.Session, params: dict, warmup: int = 2, runs: int = 15) -> dict:
    results: dict = {}
    for query in QUERIES:
        results[query.name] = {"what": query.what, "why": query.why, "layouts": {}}
        for t in LEAD_TABLES:
            sql = query.ch.format(t=t, **params) + NO_CACHE
            for _ in range(warmup):
                q(s, sql)
            samples, last = [], None
            for _ in range(runs):
                with Timer() as tm:
                    last = q(s, sql)
                samples.append(tm.seconds)
            body = last.bytes()
            stats = summarize_ms(samples)
            stats.update({
                "rows_read": int(last.storage_rows_read()),
                "bytes_read": int(last.storage_bytes_read()),
                "result_rows": body.count(b"\n"),
                "result_sha1": hashlib.sha1(body).hexdigest()[:12],
                "first_ids": [ln.split(b",")[0].strip(b'"').decode() for ln in body.splitlines()[:5]],
            })
            results[query.name]["layouts"][t] = stats
            log.info("%-18s %-16s p50 %8.1f ms  rows_read %s", query.name, t, stats["p50_ms"], stats["rows_read"])
    return results


def concurrency(s: chs.Session, params: dict, table: str = "leads_tuned",
                levels=(1, 2, 4, 8, 16), seconds: float = 15.0) -> list[dict]:
    """Closed-loop load: N workers each send the next query as soon as the last returns."""
    by_name = {x.name: x for x in QUERIES}
    mix = [by_name[n].ch.format(t=table, **params) + NO_CACHE for n in CONCURRENCY_MIX]
    out = []
    for n in levels:
        lat: list[float] = []
        errors: list[str] = []
        lock = threading.Lock()
        stop_at = time.perf_counter() + seconds

        def worker(seed: int):
            rnd = random.Random(seed)
            mine = []
            while time.perf_counter() < stop_at:
                sql = rnd.choice(mix)
                t0 = time.perf_counter()
                try:
                    q(s, sql)
                except Exception as e:  # keep going; report the count
                    with lock:
                        errors.append(repr(e)[:200])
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
        row = {"workers": n, "queries": len(lat), "qps": round(len(lat) / wall, 1), "errors": len(errors)}
        if lat:
            row.update(summarize_ms(lat))
        out.append(row)
        log.info("concurrency %2d workers: %.1f qps, p95 %s ms", n, row["qps"], row.get("p95_ms"))
    return out


def condition_cache_test(s: chs.Session, params: dict, runs: int = 10) -> dict:
    """Same email lookup on the id-ordered table, with and without the condition cache."""
    by_name = {x.name: x for x in QUERIES}
    base = by_name["q6_email_lookup"].ch.format(t="leads_by_id", **params)
    out = {}
    for label, sql in (("cache_off", base + NO_CACHE), ("cache_on_repeated", base)):
        q(s, sql)  # first run fills the cache when it is on
        samples, last = [], None
        for _ in range(runs):
            with Timer() as tm:
                last = q(s, sql)
            samples.append(tm.seconds)
        out[label] = summarize_ms(samples) | {"rows_read": int(last.storage_rows_read())}
    return out


def projection_test(s: chs.Session, params: dict, runs: int = 15) -> dict:
    """Can a projection fix q4 (no filter on the sort-key prefix)?

    A projection stores a second, differently sorted copy of the columns inside
    the same table; ClickHouse picks it automatically when it reads less.
    """
    q(s, "DROP TABLE IF EXISTS leads_proj")
    q(s, "CREATE TABLE leads_proj AS leads_tuned")
    q(s, "ALTER TABLE leads_proj ADD PROJECTION by_grade (SELECT * ORDER BY grade, seniority, intent_score, lead_id)")
    with Timer() as tm:
        q(s, "INSERT INTO leads_proj SELECT * FROM leads_tuned")
        q(s, "OPTIMIZE TABLE leads_proj FINAL")
    out: dict = {"load_s": round(tm.seconds, 1)}
    by_name = {x.name: x for x in QUERIES}
    for name in ("q4_no_key_prefix", "q1_common_filter"):
        sql = by_name[name].ch.format(t="leads_proj", **params) + NO_CACHE
        q(s, sql)
        samples, last = [], None
        for _ in range(runs):
            with Timer() as t2:
                last = q(s, sql)
            samples.append(t2.seconds)
        ref = q(s, by_name[name].ch.format(t="leads_tuned", **params) + NO_CACHE).bytes()
        out[name] = summarize_ms(samples) | {
            "rows_read": int(last.storage_rows_read()),
            "same_result_as_leads_tuned": hashlib.sha1(last.bytes()).digest() == hashlib.sha1(ref).digest(),
        }
    size = scalar(s, "SELECT sum(data_compressed_bytes) FROM system.parts WHERE active AND table = 'leads_proj'")
    proj = scalar(s, "SELECT sum(data_compressed_bytes) FROM system.projection_parts WHERE active AND table = 'leads_proj'")
    out["table_bytes_without_projection"] = int(size or 0)
    out["projection_bytes"] = int(proj or 0)
    q(s, "DROP TABLE leads_proj")
    return out


def dedup_test(s: chs.Session, base_rows: int = 2_000_000, dup_fraction: float = 0.10) -> dict:
    """Re-ingest 10% of leads with a newer updated_at and see what dedup costs."""
    q(s, "DROP TABLE IF EXISTS leads_dedup")
    q(s, DEDUP)
    q(s, f"INSERT INTO leads_dedup SELECT * FROM leads_by_id WHERE lead_id < {base_rows}")
    n_dup = int(base_rows * dup_fraction)
    q(s, f"""INSERT INTO leads_dedup
             SELECT * REPLACE (updated_at + INTERVAL 1 DAY AS updated_at, 'risky' AS email_status)
             FROM leads_by_id WHERE lead_id < {base_rows} AND lead_id % {round(1 / dup_fraction)} = 0
          """)
    res: dict = {"base_rows": base_rows, "reingested_rows": n_dup}
    res["count_plain"] = int(scalar(s, "SELECT count() FROM leads_dedup"))
    samples = []
    for _ in range(5):
        with Timer() as tm:
            res["count_final"] = int(scalar(s, "SELECT count() FROM leads_dedup FINAL"))
        samples.append(tm.seconds)
    res["count_final_ms"] = summarize_ms(samples)
    samples = []
    for _ in range(5):
        with Timer() as tm:
            scalar(s, "SELECT count() FROM leads_dedup")
        samples.append(tm.seconds)
    res["count_plain_ms"] = summarize_ms(samples)
    # The newest version must win.
    res["newest_version_kept"] = scalar(
        s, "SELECT countIf(email_status = 'risky' AND lead_id % 10 = 0) = countIf(lead_id % 10 = 0) FROM leads_dedup FINAL") == "1"
    with Timer() as tm:
        q(s, "OPTIMIZE TABLE leads_dedup FINAL")
    res["optimize_final_s"] = round(tm.seconds, 2)
    res["count_plain_after_optimize"] = int(scalar(s, "SELECT count() FROM leads_dedup"))
    q(s, "DROP TABLE leads_dedup")
    return res


def small_inserts_test(s: chs.Session, inserts: int = 300) -> dict:
    """Why ClickHouse wants batches: every INSERT creates a new data part."""
    q(s, "DROP TABLE IF EXISTS parts_demo")
    q(s, "CREATE TABLE parts_demo (id UInt64, v String) ENGINE = MergeTree ORDER BY id "
         "SETTINGS old_parts_lifetime = 1")
    q(s, "SYSTEM STOP MERGES parts_demo")
    with Timer() as single:
        for i in range(inserts):
            q(s, f"INSERT INTO parts_demo VALUES ({i}, 'x')")
    parts_single = int(scalar(s, "SELECT count() FROM system.parts WHERE active AND table = 'parts_demo'"))
    q(s, "TRUNCATE TABLE parts_demo")
    with Timer() as batch:
        q(s, f"INSERT INTO parts_demo SELECT number, 'x' FROM numbers({inserts})")
    parts_batch = int(scalar(s, "SELECT count() FROM system.parts WHERE active AND table = 'parts_demo'"))
    q(s, "DROP TABLE parts_demo")
    return {
        "rows": inserts,
        "one_row_per_insert": {"seconds": round(single.seconds, 2), "active_parts": parts_single},
        "one_batch_insert": {"seconds": round(batch.seconds, 3), "active_parts": parts_batch},
        "note": "merges were stopped to show the raw part count each pattern creates",
    }


def export_for_postgres(s: chs.Session, leads_path: str, signals_path: str) -> None:
    """Write the exact same rows as CSV, with arrays in Postgres literal form."""
    q(s, f"""
        SELECT lead_id, company_id, company_name, company_domain, country, industry, employee_band,
               founded_year, funding_stage,
               concat('{{', arrayStringConcat(arrayMap(x -> concat('"', x, '"'), tech_tags), ','), '}}') AS tech_tags,
               full_name, title, seniority, department, email, email_status, phone, source,
               intent_score, lead_score, grade, last_verified_at, updated_at
        FROM leads_by_id
        INTO OUTFILE '{leads_path}' TRUNCATE FORMAT CSV
    """)
    q(s, f"SELECT company_id, ts, signal_type, strength FROM signals INTO OUTFILE '{signals_path}' TRUNCATE FORMAT CSV")
