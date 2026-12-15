"""Turn results/results.json into results/RESULTS.md (tables only, no opinions).

    python -m bench.report results/results.json --out results/RESULTS.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .common import human_bytes

LAYOUT_LABEL = {
    "leads_by_id": "CH: ORDER BY lead_id",
    "leads_by_filter": "CH: ORDER BY filters",
    "leads_tuned": "CH: filters + skip indexes",
}


def _ms(x) -> str:
    return "–" if x is None else (f"{x:,.1f}" if x < 100 else f"{x:,.0f}")


def render(r: dict) -> str:
    L: list[str] = []
    m = r["machine"]
    L.append("# Benchmark results\n")
    L.append(f"*Generated from `{Path(r.get('_source', 'results.json')).name}`. "
             f"Run started {r['started_at']}, finished {r['finished_at']}.*\n")
    L.append("## Setup\n")
    L.append(f"- Leads: **{r['scale']:,}** synthetic rows; intent signals: "
             f"**{r['clickhouse_load'].get('signals_rows', 0):,}** rows")
    L.append(f"- Machine: {m['cpus']} vCPU, {m['memory_gb']} GB RAM ({m['platform']})")
    L.append(f"- ClickHouse engine {r['clickhouse_version']} via chDB (in-process, single node)")
    if "postgres_queries" in r:
        L.append("- PostgreSQL 16, same rows, B-tree/GIN indexes (see `bench/postgres_bench.py`)")
    L.append(f"- Each query: {r['settings']['warmup']} warm-up runs, then {r['settings']['runs']} timed runs; "
             "warm cache; ClickHouse query condition cache disabled\n")

    p = r["data_profile"]
    L.append("## Data shape\n")
    L.append(f"- Distinct companies: {p['distinct_companies']:,}; leads per company: median "
             f"{p['median_leads_per_company']:g}, max {p['max_leads_per_company']:,}")
    L.append("- Top countries: " + ", ".join(f"{x['country']} {x['pct']}%" for x in p["top_countries_pct"]))
    L.append("- Grades: " + ", ".join(f"{x['grade']} {x['pct']}%" for x in p["grade_pct"]))
    L.append(f"- Missing email: {p['email_missing_pct']}%; missing phone: {p['phone_missing_pct']}%")
    L.append(f"- Rows matching q1: {p['matches_q1']:,}; q2: {p['matches_q2']:,}\n")

    L.append("## Storage\n")
    L.append("| Table | Rows | Parts | On disk (compressed) | Uncompressed | Ratio | Bytes/row on disk | Skip-index size |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for s in r["clickhouse_storage"]:
        L.append(f"| {s['table']} | {s['rows']:,} | {s['parts']} | {human_bytes(s['compressed'])} | "
                 f"{human_bytes(s['uncompressed'])} | {s['compression_ratio']}x | {s['compressed_bytes_per_row']} | "
                 f"{human_bytes(s['skip_index_bytes'])} |")
    if "postgres_storage" in r:
        L.append("\n| PostgreSQL table | Rows | Heap | Indexes | Total | Bytes/row total |")
        L.append("|---|---:|---:|---:|---:|---:|")
        for s in r["postgres_storage"]:
            if "table" in s:
                L.append(f"| {s['table']} | {s['rows']:,} | {human_bytes(s['heap_bytes'])} | "
                         f"{human_bytes(s['index_bytes'])} | {human_bytes(s['total_bytes'])} | {s['total_bytes_per_row']} |")
    L.append("\nLargest columns in `leads_by_filter`:\n")
    L.append("| Column | On disk | Uncompressed | Ratio |")
    L.append("|---|---:|---:|---:|")
    for c in r["clickhouse_columns"][:8]:
        L.append(f"| {c['name']} | {human_bytes(c['compressed'])} | {human_bytes(c['uncompressed'])} | {c['ratio']}x |")

    L.append("\n## Load times\n")
    for k, v in r["clickhouse_load"].items():
        L.append(f"- ClickHouse `{k}`: {v:,}" if isinstance(v, (int, float)) else f"- ClickHouse `{k}`: {v}")
    for k, v in r.get("postgres_load", {}).items():
        L.append(f"- PostgreSQL `{k}`: {v:,}")

    L.append("\n## Query latency (p50 / p95, milliseconds)\n")
    cols = list(LAYOUT_LABEL)
    head = "| Query | " + " | ".join(LAYOUT_LABEL[c] for c in cols)
    head += " | PostgreSQL |" if "postgres_queries" in r else " |"
    L.append(head)
    L.append("|---|" + "---:|" * (len(cols) + (1 if "postgres_queries" in r else 0)))
    for name, q in r["clickhouse_queries"].items():
        cells = [f"{_ms(q['layouts'][c]['p50_ms'])} / {_ms(q['layouts'][c]['p95_ms'])}" for c in cols]
        if "postgres_queries" in r:
            pq = r["postgres_queries"][name]
            cells.append(f"{_ms(pq['p50_ms'])} / {_ms(pq['p95_ms'])}")
        L.append(f"| `{name}` | " + " | ".join(cells) + " |")

    L.append("\n## Rows ClickHouse read per query\n")
    L.append("| Query | What it asks | " + " | ".join(LAYOUT_LABEL[c] for c in cols) + " |")
    L.append("|---|---|" + "---:|" * len(cols))
    for name, q in r["clickhouse_queries"].items():
        L.append(f"| `{name}` | {q['what']} | " + " | ".join(f"{q['layouts'][c]['rows_read']:,}" for c in cols) + " |")

    L.append("\n## Concurrency (closed loop, mixed search queries)\n")
    L.append("| Workers | ClickHouse QPS | ClickHouse p50 / p95 ms | PostgreSQL QPS | PostgreSQL p50 / p95 ms |")
    L.append("|---:|---:|---:|---:|---:|")
    pgc = {x["workers"]: x for x in r.get("postgres_concurrency", [])}
    for c in r["clickhouse_concurrency"]:
        pg = pgc.get(c["workers"], {})
        L.append(f"| {c['workers']} | {c['qps']} | {_ms(c.get('p50_ms'))} / {_ms(c.get('p95_ms'))} | "
                 f"{pg.get('qps', '–')} | {_ms(pg.get('p50_ms'))} / {_ms(pg.get('p95_ms'))} |")

    d = r["clickhouse_dedup"]
    L.append("\n## Duplicate re-ingest (ReplacingMergeTree)\n")
    L.append(f"- Loaded {d['base_rows']:,} leads, then re-ingested {d['reingested_rows']:,} of them with a newer `updated_at`.")
    L.append(f"- `count()` right after: {d['count_plain']:,} (duplicates visible), p50 {_ms(d['count_plain_ms']['p50_ms'])} ms")
    L.append(f"- `count() FINAL`: {d['count_final']:,} (deduplicated at read time), p50 {_ms(d['count_final_ms']['p50_ms'])} ms")
    L.append(f"- Newest version kept: {d['newest_version_kept']}")
    L.append(f"- `OPTIMIZE ... FINAL` took {d['optimize_final_s']} s; afterwards plain `count()` = {d['count_plain_after_optimize']:,}")

    si = r["clickhouse_small_inserts"]
    L.append("\n## One-row inserts vs one batch\n")
    L.append(f"- {si['rows']} one-row INSERTs: {si['one_row_per_insert']['seconds']} s, "
             f"{si['one_row_per_insert']['active_parts']} data parts")
    L.append(f"- One INSERT of {si['rows']} rows: {si['one_batch_insert']['seconds']} s, "
             f"{si['one_batch_insert']['active_parts']} data part")

    pj = r.get("clickhouse_projection")
    if pj:
        L.append("\n## Projection for a second sort order (fixes q4)\n")
        L.append("`leads_tuned` plus `PROJECTION by_grade (SELECT * ORDER BY grade, seniority, intent_score, lead_id)`.\n")
        L.append("| Query | p50 / p95 ms with projection | Rows read | Same result as leads_tuned |")
        L.append("|---|---:|---:|:-:|")
        for name in ("q4_no_key_prefix", "q1_common_filter"):
            v = pj[name]
            L.append(f"| `{name}` | {_ms(v['p50_ms'])} / {_ms(v['p95_ms'])} | {v['rows_read']:,} | "
                     f"{'yes' if v['same_result_as_leads_tuned'] else 'NO'} |")
        L.append(f"\nCost: the projection adds {human_bytes(pj['projection_bytes'])} on disk "
                 f"(table itself {human_bytes(pj['table_bytes_without_projection'])}); load + merge took {pj['load_s']} s.")

    cc = r.get("clickhouse_condition_cache")
    if cc:
        L.append("\n## Query condition cache (same email lookup repeated, id-ordered table)\n")
        L.append(f"- Cache off: p50 {_ms(cc['cache_off']['p50_ms'])} ms, rows read {cc['cache_off']['rows_read']:,}")
        L.append(f"- Cache on, repeated query: p50 {_ms(cc['cache_on_repeated']['p50_ms'])} ms, "
                 f"rows read {cc['cache_on_repeated']['rows_read']:,}")

    if "parity" in r:
        L.append("\n## Correctness: do all engines return the same rows?\n")
        L.append("| Query | 3 ClickHouse layouts identical | Postgres same row count | Postgres same first rows |")
        L.append("|---|:-:|:-:|:-:|")
        for name, v in r["parity"].items():
            L.append(f"| `{name}` | {'yes' if v['clickhouse_layouts_identical'] else 'NO'} | "
                     f"{'yes' if v['postgres_same_row_count'] else 'NO'} | {'yes' if v['postgres_same_first_rows'] else 'NO'} |")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    r = json.loads(Path(a.results).read_text())
    r["_source"] = a.results
    md = render(r)
    out = Path(a.out) if a.out else Path(a.results).with_name("RESULTS.md")
    out.write_text(md)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
