"""The query set: what a Lead Engine user actually does.

Every query has a ClickHouse form ({t} = the lead table under test) and a
PostgreSQL form, and both sort with a unique tie-breaker (lead_id) so results
can be compared row for row across layouts and databases.

Placeholders filled at run time:
  {email}  an email that exists in the data
  {domain} a company domain that exists in the data
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Query:
    name: str
    what: str      # plain-language description
    why: str       # what this query tests
    ch: str
    pg: str


TOP50_COLS = "lead_id, full_name, title, company_name, country, lead_score, grade, intent_score"

QUERIES: list[Query] = [
    Query(
        "q1_common_filter",
        "Top 50 VPs and C-levels at 51-500 person US SaaS companies with a valid email",
        "The everyday search. Filters match the leading columns of the filter-ordered layout.",
        f"""SELECT {TOP50_COLS} FROM {{t}}
            WHERE country = 'US' AND industry = 'SaaS' AND employee_band IN (3, 4)
              AND seniority IN ('VP', 'C-level') AND email_status = 'valid'
            ORDER BY lead_score DESC, lead_id LIMIT 50""",
        f"""SELECT {TOP50_COLS} FROM leads
            WHERE country = 'US' AND industry = 'SaaS' AND employee_band IN (3, 4)
              AND seniority IN ('VP', 'C-level') AND email_status = 'valid'
            ORDER BY lead_score DESC, lead_id LIMIT 50""",
    ),
    Query(
        "q2_niche_filter",
        "Top 50 founders at fintech companies in Pakistan",
        "A rare combination: few matching rows. Index pruning matters most here.",
        f"""SELECT {TOP50_COLS} FROM {{t}}
            WHERE country = 'PK' AND industry = 'Fintech' AND seniority = 'Founder'
            ORDER BY lead_score DESC, lead_id LIMIT 50""",
        f"""SELECT {TOP50_COLS} FROM leads
            WHERE country = 'PK' AND industry = 'Fintech' AND seniority = 'Founder'
            ORDER BY lead_score DESC, lead_id LIMIT 50""",
    ),
    Query(
        "q3_tech_tag",
        "Top 50 A/A+ leads at companies using Snowflake in the US, UK or Germany, by intent",
        "Filters on an array column that is not in the sort key.",
        f"""SELECT {TOP50_COLS} FROM {{t}}
            WHERE has(tech_tags, 'Snowflake') AND country IN ('US', 'UK', 'DE') AND grade IN ('A+', 'A')
            ORDER BY intent_score DESC, lead_id LIMIT 50""",
        f"""SELECT {TOP50_COLS} FROM leads
            WHERE tech_tags @> ARRAY['Snowflake'] AND country IN ('US', 'UK', 'DE') AND grade IN ('A+', 'A')
            ORDER BY intent_score DESC, lead_id LIMIT 50""",
    ),
    Query(
        "q4_no_key_prefix",
        "Top 50 A+ VPs anywhere, by intent",
        "No filter on the first sort-key column, so the sort key cannot prune. Worst case for a layout.",
        f"""SELECT {TOP50_COLS} FROM {{t}}
            WHERE grade = 'A+' AND seniority = 'VP'
            ORDER BY intent_score DESC, lead_id LIMIT 50""",
        f"""SELECT {TOP50_COLS} FROM leads
            WHERE grade = 'A+' AND seniority = 'VP'
            ORDER BY intent_score DESC, lead_id LIMIT 50""",
    ),
    Query(
        "q5_facet_counts",
        "Lead counts per country for SaaS leads with a valid email (the sidebar numbers)",
        "An aggregation over many rows, the kind dashboards and filter sidebars run constantly.",
        """SELECT country, count() AS n FROM {t}
           WHERE industry = 'SaaS' AND email_status = 'valid'
           GROUP BY country ORDER BY n DESC, country""",
        """SELECT country, count(*) AS n FROM leads
           WHERE industry = 'SaaS' AND email_status = 'valid'
           GROUP BY country ORDER BY n DESC, country""",
    ),
    Query(
        "q6_email_lookup",
        "Does this email already exist? (dedup check during ingestion)",
        "A point lookup on a column that is not in the sort key.",
        "SELECT lead_id, company_domain FROM {t} WHERE email = '{email}' ORDER BY lead_id",
        "SELECT lead_id, company_domain FROM leads WHERE email = '{email}' ORDER BY lead_id",
    ),
    Query(
        "q7_domain_lookup",
        "All known contacts at one company domain (enrichment check)",
        "Another point lookup not on the sort key.",
        "SELECT lead_id, full_name, title FROM {t} WHERE company_domain = '{domain}' ORDER BY lead_id",
        "SELECT lead_id, full_name, title FROM leads WHERE company_domain = '{domain}' ORDER BY lead_id",
    ),
    Query(
        "q8_intent_join",
        "Top 50 VP+ leads at companies with 3 or more hiring signals in the last 30 days",
        "Joins the intent-signal event table to the lead table.",
        f"""SELECT {TOP50_COLS} FROM {{t}}
            WHERE company_id IN (
                SELECT company_id FROM signals
                WHERE signal_type = 'hiring' AND ts >= toDateTime('2026-12-01 00:00:00') - INTERVAL 30 DAY
                GROUP BY company_id HAVING count() >= 3)
              AND seniority IN ('VP', 'C-level', 'Founder')
            ORDER BY intent_score DESC, lead_id LIMIT 50""",
        f"""SELECT {TOP50_COLS} FROM leads
            WHERE company_id IN (
                SELECT company_id FROM signals
                WHERE signal_type = 'hiring' AND ts >= TIMESTAMP '2026-12-01 00:00:00' - INTERVAL '30 days'
                GROUP BY company_id HAVING count(*) >= 3)
              AND seniority IN ('VP', 'C-level', 'Founder')
            ORDER BY intent_score DESC, lead_id LIMIT 50""",
    ),
]

# Mix used for the concurrency test: what a busy search page sends.
CONCURRENCY_MIX = ["q1_common_filter", "q2_niche_filter", "q3_tech_tag", "q5_facet_counts", "q6_email_lookup"]
