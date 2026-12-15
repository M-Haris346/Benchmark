# Benchmark results

*Generated from `results.json`. Run started 2026-12-15T07:58:43+00:00, finished 2026-12-15T08:08:42+00:00.*

## Setup

- Leads: **10,000,000** synthetic rows; intent signals: **30,000,000** rows
- Machine: 2 vCPU, 7.8 GB RAM (Linux-6.18.44-fc-v1782-x86_64-with-glibc2.39)
- ClickHouse engine 26.11.1.1 via chDB (in-process, single node)
- PostgreSQL 16, same rows, B-tree/GIN indexes (see `bench/postgres_bench.py`)
- Each query: 2 warm-up runs, then 15 timed runs; warm cache; ClickHouse query condition cache disabled

## Data shape

- Distinct companies: 946,001; leads per company: median 10, max 1,173
- Top countries: US 32.2%, UK 8.6%, IN 6.6%, DE 5.7%, CA 4.7%
- Grades: A 7.6%, A+ 0.9%, B 24.9%, C 37.4%, D 29.2%
- Missing email: 30.0%; missing phone: 70.0%
- Rows matching q1: 4,881; q2: 765

## Storage

| Table | Rows | Parts | On disk (compressed) | Uncompressed | Ratio | Bytes/row on disk | Skip-index size |
|---|---:|---:|---:|---:|---:|---:|---:|
| leads_by_filter | 10,000,000 | 1 | 724.5 MiB | 1.7 GiB | 2.38x | 76.0 | 0 B |
| leads_by_id | 10,000,000 | 1 | 846.3 MiB | 1.7 GiB | 2.04x | 88.7 | 0 B |
| leads_tuned | 10,000,000 | 1 | 724.5 MiB | 1.7 GiB | 2.38x | 76.0 | 10.0 MiB |
| signals | 30,000,000 | 7 | 214.1 MiB | 286.2 MiB | 1.34x | 7.5 | 0 B |

| PostgreSQL table | Rows | Heap | Indexes | Total | Bytes/row total |
|---|---:|---:|---:|---:|---:|
| leads | 10,000,000 | 2.5 GiB | 1.0 GiB | 3.6 GiB | 384.1 |
| signals | 30,000,000 | 1.7 GiB | 1.3 GiB | 3.0 GiB | 105.7 |

Largest columns in `leads_by_filter`:

| Column | On disk | Uncompressed | Ratio |
|---|---:|---:|---:|
| email | 127.3 MiB | 309.4 MiB | 2.43x |
| company_domain | 107.9 MiB | 290.1 MiB | 2.69x |
| full_name | 79.3 MiB | 186.0 MiB | 2.34x |
| company_name | 74.4 MiB | 196.1 MiB | 2.64x |
| lead_id | 47.4 MiB | 76.3 MiB | 1.61x |
| title | 46.8 MiB | 232.6 MiB | 4.97x |
| tech_tags | 45.4 MiB | 101.8 MiB | 2.24x |
| phone | 45.4 MiB | 110.6 MiB | 2.44x |

## Load times

- ClickHouse `scale`: 10,000,000
- ClickHouse `companies_upper_bound`: 2,000,000
- ClickHouse `generate_leads_s`: 23.7
- ClickHouse `generate_signals_s`: 7.4
- ClickHouse `signals_rows`: 30,000,000
- ClickHouse `insert_leads_by_filter_s`: 11.8
- ClickHouse `insert_leads_by_filter_rows_per_s`: 844,758
- ClickHouse `insert_leads_tuned_s`: 14.9
- ClickHouse `insert_leads_tuned_rows_per_s`: 669,391
- ClickHouse `optimize_leads_by_id_s`: 6.6
- ClickHouse `optimize_leads_by_filter_s`: 9.3
- ClickHouse `optimize_leads_tuned_s`: 10.5
- ClickHouse `optimize_signals_s`: 2.0
- ClickHouse `total_s`: 86.4
- PostgreSQL `copy_leads_s`: 63.9
- PostgreSQL `copy_signals_s`: 33.3
- PostgreSQL `create_indexes_s`: 120.9
- PostgreSQL `vacuum_analyze_s`: 6.7

## Query latency (p50 / p95, milliseconds)

| Query | CH: ORDER BY lead_id | CH: ORDER BY filters | CH: filters + skip indexes | PostgreSQL |
|---|---:|---:|---:|---:|
| `q1_common_filter` | 115 / 128 | 11.3 / 13.4 | 12.9 / 14.1 | 9.8 / 14.4 |
| `q2_niche_filter` | 78.0 / 89.1 | 8.4 / 9.9 | 8.0 / 8.9 | 1.0 / 3.5 |
| `q3_tech_tag` | 195 / 222 | 105 / 122 | 102 / 109 | 162 / 197 |
| `q4_no_key_prefix` | 79.7 / 90.5 | 63.9 / 91.0 | 65.5 / 71.6 | 1.9 / 2.9 |
| `q5_facet_counts` | 27.7 / 39.7 | 11.4 / 14.5 | 9.7 / 14.7 | 969 / 1,095 |
| `q6_email_lookup` | 186 / 196 | 183 / 215 | 10.6 / 14.8 | 0.1 / 0.2 |
| `q7_domain_lookup` | 172 / 191 | 175 / 206 | 9.4 / 12.1 | 0.1 / 0.2 |
| `q8_intent_join` | 112 / 124 | 108 / 124 | 107 / 120 | 2,401 / 2,830 |

## Rows ClickHouse read per query

| Query | What it asks | CH: ORDER BY lead_id | CH: ORDER BY filters | CH: filters + skip indexes |
|---|---|---:|---:|---:|
| `q1_common_filter` | Top 50 VPs and C-levels at 51-500 person US SaaS companies with a valid email | 10,396,527 | 65,536 | 65,536 |
| `q2_niche_filter` | Top 50 founders at fintech companies in Pakistan | 10,401,408 | 32,768 | 32,768 |
| `q3_tech_tag` | Top 50 A/A+ leads at companies using Snowflake in the US, UK or Germany, by intent | 10,393,216 | 4,972,544 | 4,972,544 |
| `q4_no_key_prefix` | Top 50 A+ VPs anywhere, by intent | 10,344,064 | 7,926,424 | 7,926,421 |
| `q5_facet_counts` | Lead counts per country for SaaS leads with a valid email (the sidebar numbers) | 10,000,000 | 1,483,534 | 1,483,499 |
| `q6_email_lookup` | Does this email already exist? (dedup check during ingestion) | 10,000,000 | 10,000,000 | 131,072 |
| `q7_domain_lookup` | All known contacts at one company domain (enrichment check) | 10,000,000 | 10,000,000 | 98,304 |
| `q8_intent_join` | Top 50 VP+ leads at companies with 3 or more hiring signals in the last 30 days | 11,359,875 | 10,016,387 | 10,016,387 |

## Concurrency (closed loop, mixed search queries)

| Workers | ClickHouse QPS | ClickHouse p50 / p95 ms | PostgreSQL QPS | PostgreSQL p50 / p95 ms |
|---:|---:|---:|---:|---:|
| 1 | 35.7 | 10.8 / 103 | 4.1 | 12.2 / 1,024 |
| 2 | 36.5 | 24.3 / 132 | 3.1 | 39.3 / 2,103 |
| 4 | 33.9 | 105 / 313 | 3.3 | 45.3 / 3,999 |
| 8 | 32.0 | 218 / 550 | 4.5 | 75.6 / 13,816 |
| 16 | 35.1 | 445 / 1,034 | 4.4 | 93.1 / 20,821 |

## Duplicate re-ingest (ReplacingMergeTree)

- Loaded 2,000,000 leads, then re-ingested 200,000 of them with a newer `updated_at`.
- `count()` right after: 2,200,000 (duplicates visible), p50 1.2 ms
- `count() FINAL`: 2,000,000 (deduplicated at read time), p50 219 ms
- Newest version kept: True
- `OPTIMIZE ... FINAL` took 2.69 s; afterwards plain `count()` = 2,000,000

## One-row inserts vs one batch

- 300 one-row INSERTs: 0.5 s, 300 data parts
- One INSERT of 300 rows: 0.003 s, 1 data part

## Projection for a second sort order (fixes q4)

`leads_tuned` plus `PROJECTION by_grade (SELECT * ORDER BY grade, seniority, intent_score, lead_id)`.

| Query | p50 / p95 ms with projection | Rows read | Same result as leads_tuned |
|---|---:|---:|:-:|
| `q4_no_key_prefix` | 8.7 / 52.8 | 32,768 | yes |
| `q1_common_filter` | 13.9 / 16.0 | 65,536 | yes |

Cost: the projection adds 796.4 MiB on disk (table itself 724.4 MiB); load + merge took 56.9 s.

## Query condition cache (same email lookup repeated, id-ordered table)

- Cache off: p50 188 ms, rows read 10,000,000
- Cache on, repeated query: p50 3.4 ms, rows read 8,192

## Correctness: do all engines return the same rows?

| Query | 3 ClickHouse layouts identical | Postgres same row count | Postgres same first rows |
|---|:-:|:-:|:-:|
| `q1_common_filter` | yes | yes | yes |
| `q2_niche_filter` | yes | yes | yes |
| `q3_tech_tag` | yes | yes | yes |
| `q4_no_key_prefix` | yes | yes | yes |
| `q5_facet_counts` | yes | yes | yes |
| `q6_email_lookup` | yes | yes | yes |
| `q7_domain_lookup` | yes | yes | yes |
| `q8_intent_join` | yes | yes | yes |
