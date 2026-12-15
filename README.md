# Lead-search benchmark: ClickHouse layouts vs PostgreSQL on 10M synthetic B2B leads

How should a B2B lead database be laid out so that "top 50 VPs at US SaaS companies" stays fast as it grows toward hundreds of millions of rows? This repo measures it instead of guessing.

It generates **10 million synthetic leads and 30 million intent signals**, loads the identical rows into three ClickHouse layouts and into PostgreSQL 16, runs eight realistic queries, and checks that every engine returns the same rows.

> **Read this first.** Data is synthetic. The machine was a 2-vCPU, 7.8 GB cloud sandbox. ClickHouse ran in-process through [chDB](https://github.com/chdb-io/chdb) (the ClickHouse 26.11 engine embedded in Python), not as a server or cluster. These numbers compare *layouts and engines on the same hardware*; they are not production latencies. Full tables: [`results/RESULTS.md`](results/RESULTS.md). Raw numbers: [`results/results.json`](results/results.json).

## What the run showed (10M leads, 2 vCPU)

| # | Finding | Evidence |
|---|---|---|
| 1 | **The sort key is the biggest lever.** Ordering the table by the columns users filter on cut the everyday search from 115 ms to 11 ms and the rows read from 10.4M to 65K. | `q1_common_filter`, `leads_by_id` vs `leads_by_filter` |
| 2 | **Bloom-filter skip indexes fix lookups on other columns** for about 10 MiB of extra disk: "does this email exist?" went from 186 ms (full scan) to 10.6 ms. | `q6`, `q7`, `leads_tuned` |
| 3 | **A skip index does not help when the value is in every block.** Companies using Snowflake (2%) still appear in almost every 8,192-row block, so `q3` read 5M rows with or without the index. That needs a company-level table, not a lead-level index. | `q3_tech_tag` rows read |
| 4 | **A second sort order needs a projection, and it doubles the disk.** "Top A+ VPs anywhere" ignores the sort key (65 ms, 7.9M rows). A projection ordered by grade brought it to 8.7 ms and 33K rows, for about 0.8 GB more disk. | `clickhouse_projection` |
| 5 | **PostgreSQL wins point lookups and narrow top-k; ClickHouse wins anything that touches many rows.** Postgres: email lookup 0.1 ms, niche filter 1 ms. ClickHouse: sidebar counts 9.7 ms vs 969 ms, signals join 107 ms vs 2,401 ms. | latency table |
| 6 | **ClickHouse stored the leads in 5x less space**: 0.71 GiB vs 3.6 GiB in Postgres (heap + indexes). | storage tables |
| 7 | **On 2 vCPUs, more parallel users did not add throughput.** ClickHouse served about 35 queries/s of the mixed search load at 1 worker and at 16; only latency grew (p95 103 ms to 1,034 ms). Throughput comes from cores, replicas and caching. | concurrency table |
| 8 | **Batch inserts matter.** 300 one-row inserts created 300 data parts; one 300-row insert created 1. | small-insert test |
| 9 | **Deduplication at read time costs.** After re-ingesting 10% of 2M leads, `count() FINAL` took 219 ms vs 1.2 ms without `FINAL`; the newest version was kept. | dedup test |
| 10 | **All engines agree.** For all 8 queries the three ClickHouse layouts returned byte-identical results and Postgres returned the same rows in the same order. | parity table, `tests/` |

## What this suggests for ~500M leads (estimates, not measurements)

- **Disk.** These synthetic rows average 181 bytes before compression and compress 2.38x. If real rows are 1–2 KB and compress about as well, 500M leads take roughly **215–430 GB per copy, 0.65–1.3 TB with 3 copies**. Real text compresses differently; load a real sample and measure before buying disks.
- **Queries.** Queries that the sort key prunes read rows in proportion to the matching slice, so they grow with data but stay far below a full scan. Queries that scan (like `q3`, `q8`) read about 50x more rows at 500M; on 2 vCPUs that would be seconds, so they need more cores, pre-aggregation (materialized views for sidebar counts) or a company-level table.
- **Throughput.** At ~35 queries/s per 2 vCPUs for this mix at 10M rows, a target like 330 queries/s (10K users each searching every 30 s) cannot come from one server. It needs caching of popular filter combinations, pre-computed counts, and several replicas.

## Layouts compared

| Table | Engine | Sort key | Extras |
|---|---|---|---|
| `leads_by_id` | MergeTree | `lead_id` | none (the "primary key habit") |
| `leads_by_filter` | MergeTree | `(country, industry, employee_band, seniority, lead_id)` | none |
| `leads_tuned` | MergeTree | same as above | bloom filters on email, domain, tech_tags; set index on grade; minmax on intent |
| `leads` (Postgres) | heap | — | B-trees on filters, email, domain, company, (grade, intent); GIN on tech_tags |

## The eight queries

Defined once in [`bench/queries.py`](bench/queries.py), each with a ClickHouse and a Postgres form and a unique tie-breaker so results can be compared row for row.

| Query | Asks |
|---|---|
| `q1_common_filter` | Top 50 VPs and C-levels at 51–500 person US SaaS companies with a valid email |
| `q2_niche_filter` | Top 50 founders at fintech companies in Pakistan |
| `q3_tech_tag` | Top 50 A/A+ leads at companies using Snowflake in the US, UK or Germany |
| `q4_no_key_prefix` | Top 50 A+ VPs anywhere, by intent |
| `q5_facet_counts` | Lead counts per country for SaaS leads with a valid email |
| `q6_email_lookup` | Does this email already exist? |
| `q7_domain_lookup` | All contacts at one company domain |
| `q8_intent_join` | Top 50 VP+ leads at companies with 3+ hiring signals in 30 days |

## Run it

```bash
pip install -r requirements.txt

# quick check (about 20 s)
python -m bench.run --scale 200000 --runs 3 --concurrency-seconds 2 --out quick.json

# the full run in results/ (about 10 minutes on 2 vCPU), with a Postgres baseline
python -m bench.run --scale 10000000 --postgres-dsn postgresql://postgres:PASSWORD@localhost/bench
python -m bench.report results/results.json      # writes results/RESULTS.md

# correctness tests (add BENCH_PG_DSN to include Postgres parity)
pytest -q
```

CI runs the tests and a 200K-row benchmark against a real PostgreSQL 16 service on every push.

## How the data is made

[`bench/generate.py`](bench/generate.py) builds every row inside ClickHouse from the row number and a fixed salt, so the same scale gives the same data on any machine. Distributions are skewed on purpose: about 32% US, many small companies (median 10 leads per company, max 1,173), 30% of leads without an email, 70% without a phone, most leads with weak intent. Names and companies are recombined from small word pools; nothing is real. Scores are rule-based: seniority, email status, company size, intent, phone, funding and tool count add up to a 0–100 score, mapped to A+ through D.

## Limitations

- Synthetic rows are narrower (181 bytes) than real lead records, and synthetic text compresses differently from real text.
- 2 vCPUs, one node, in-process engine: no network, replication, ClickHouse Keeper or distributed queries were measured.
- Warm cache; the ClickHouse query condition cache was switched off for timed runs because repeating one query would otherwise measure the cache. Its effect is reported separately (188 ms to 3.4 ms for a repeated lookup).
- Postgres ran with modest tuning (1 GB shared buffers, 2 parallel workers). A different index set changes its numbers; the one used is in [`bench/postgres_bench.py`](bench/postgres_bench.py).
- The concurrency test is closed-loop on the same 2 vCPUs as the client.

## Layout of the repo

```
bench/generate.py         synthetic data, generated in SQL
bench/schema.py           the three ClickHouse layouts, signals, dedup table
bench/queries.py          the eight queries (ClickHouse + Postgres forms)
bench/clickhouse_bench.py load, storage, timing, concurrency, dedup, projection tests
bench/postgres_bench.py   Postgres load, indexes, timing, concurrency
bench/run.py              runs everything, writes results/results.json
bench/report.py           renders results/RESULTS.md
tests/test_bench.py       correctness: identical results across layouts and Postgres
```

Built by Muhammad Haris, with Claude (Anthropic) as pair programmer.
