"""Table definitions for the lead-search benchmark.

Three ClickHouse layouts hold the *same* rows, so any difference in disk use
or query speed comes from the layout alone:

* ``leads_by_id``       ORDER BY lead_id. The "Postgres primary key" habit.
* ``leads_by_filter``   ORDER BY the columns users filter on most.
* ``leads_tuned``       ``leads_by_filter`` plus data-skipping indexes.

``signals`` is an append-only intent-event table (hiring, funding, ...).
``leads_dedup`` is a ReplacingMergeTree used for the duplicate-ingest test.
"""

from __future__ import annotations

LEAD_COLUMNS = """
    lead_id          UInt64,
    company_id       UInt32,
    company_name     String,
    company_domain   String,
    country          LowCardinality(String),
    industry         LowCardinality(String),
    employee_band    UInt8,              -- 1..7, see bench/generate.py EMPLOYEE_BANDS
    founded_year     UInt16,
    funding_stage    LowCardinality(String),  -- '' when unknown
    tech_tags        Array(LowCardinality(String)),
    full_name        String,
    title            String,
    seniority        LowCardinality(String),
    department       LowCardinality(String),
    email            String,             -- '' when unknown
    email_status     LowCardinality(String),
    phone            String,             -- '' when unknown
    source           LowCardinality(String),
    intent_score     UInt8,
    lead_score       UInt8,
    grade            LowCardinality(String),
    last_verified_at Date,
    updated_at       DateTime
"""

LAYOUTS: dict[str, str] = {
    "leads_by_id": f"""
        CREATE TABLE IF NOT EXISTS leads_by_id ({LEAD_COLUMNS})
        ENGINE = MergeTree
        ORDER BY lead_id
    """,
    "leads_by_filter": f"""
        CREATE TABLE IF NOT EXISTS leads_by_filter ({LEAD_COLUMNS})
        ENGINE = MergeTree
        ORDER BY (country, industry, employee_band, seniority, lead_id)
    """,
    "leads_tuned": f"""
        CREATE TABLE IF NOT EXISTS leads_tuned (
            {LEAD_COLUMNS},
            INDEX idx_email     email        TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_domain    company_domain TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_tags      tech_tags    TYPE bloom_filter(0.01) GRANULARITY 4,
            INDEX idx_grade     grade        TYPE set(8)       GRANULARITY 4,
            INDEX idx_intent    intent_score TYPE minmax       GRANULARITY 4
        )
        ENGINE = MergeTree
        ORDER BY (country, industry, employee_band, seniority, lead_id)
    """,
}

SIGNALS = """
    CREATE TABLE IF NOT EXISTS signals (
        company_id  UInt32,
        ts          DateTime,
        signal_type LowCardinality(String),
        strength    UInt8
    )
    ENGINE = MergeTree
    PARTITION BY toYYYYMM(ts)
    ORDER BY (signal_type, company_id, ts)
"""

DEDUP = f"""
    CREATE TABLE IF NOT EXISTS leads_dedup ({LEAD_COLUMNS})
    ENGINE = ReplacingMergeTree(updated_at)
    ORDER BY (company_domain, email, lead_id)
"""
