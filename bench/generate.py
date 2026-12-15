"""Deterministic synthetic B2B lead data, generated inside ClickHouse.

Every value is a pure function of the row number and a fixed salt
(``cityHash64``), so the same SCALE always produces the same rows on any
machine. Nothing here is real data: names, companies and domains are
recombined from small word pools, and distributions are skewed on purpose
(many small companies, a US-heavy country mix, most leads with weak intent)
so filters behave like they do on real lead databases instead of on uniform
random noise.

The distributions are illustrative, not measured from any real dataset.
"""

from __future__ import annotations

REF_DATE = "2026-12-01 00:00:00"  # fixed "today" so runs are reproducible

COUNTRIES = [
    ("US", 34), ("UK", 9), ("IN", 7), ("DE", 6), ("CA", 5), ("FR", 4), ("AU", 4),
    ("NL", 3), ("BR", 3), ("SG", 2), ("AE", 2), ("PK", 2), ("ES", 2), ("IT", 2),
    ("SE", 2), ("JP", 2), ("MX", 2), ("IE", 1.5), ("CH", 1.5), ("PL", 1.5),
    ("ZA", 1), ("SA", 1), ("NG", 1), ("TR", 1), ("ID", 1), ("KR", 1), ("IL", 1),
    ("NZ", 1), ("AR", 1), ("EG", 1),
]
INDUSTRIES = [
    ("SaaS", 12), ("IT Services", 10), ("Manufacturing", 8), ("Healthcare", 7),
    ("Retail", 6), ("Marketing", 6), ("Consulting", 6), ("Fintech", 5),
    ("E-commerce", 5), ("Education", 5), ("Real Estate", 4), ("Logistics", 4),
    ("Construction", 4), ("Legal", 3), ("Media", 3), ("Hospitality", 3),
    ("Telecom", 2), ("Energy", 2), ("Automotive", 2), ("Biotech", 2),
    ("Insurance", 2), ("Cybersecurity", 2), ("Non-profit", 2), ("Government", 1),
]
# employee_band 1..7
EMPLOYEE_BANDS = [
    (1, 35, "1-10"), (2, 28, "11-50"), (3, 18, "51-200"), (4, 8, "201-500"),
    (5, 5, "501-1000"), (6, 4, "1001-5000"), (7, 2, "5000+"),
]
SENIORITY = [("IC", 45), ("Manager", 22), ("Director", 12), ("Founder", 9), ("VP", 6), ("C-level", 6)]
DEPARTMENTS = [
    ("Engineering", 22), ("Sales", 18), ("Marketing", 12), ("Operations", 12),
    ("Finance", 8), ("HR", 7), ("Product", 7), ("Customer Success", 6), ("IT", 5), ("Legal", 3),
]
FUNDING = [("", 60), ("Seed", 12), ("Series A", 10), ("Series B", 7), ("Series C+", 5),
           ("Bootstrapped", 4), ("Public", 2)]
EMAIL_STATUS = [("valid", 60), ("unknown", 17), ("risky", 15), ("invalid", 8)]
SOURCES = [("website", 40), ("registry", 25), ("api", 20), ("import", 10), ("manual", 5)]
SIGNAL_TYPES = [("web_visit", 40), ("hiring", 20), ("tech_adopted", 12), ("job_change", 12),
                ("news", 12), ("funding", 4)]
# (tag, probability a company uses it)
TECH_TAGS = [
    ("AWS", .30), ("Google Workspace", .35), ("Microsoft 365", .30), ("HubSpot", .12),
    ("Salesforce", .10), ("Shopify", .06), ("WordPress", .25), ("Stripe", .08),
    ("Zendesk", .05), ("Intercom", .04), ("Slack", .20), ("Jira", .12), ("GitHub", .10),
    ("Azure", .10), ("GCP", .07), ("Snowflake", .02), ("Databricks", .015), ("Segment", .02),
    ("Marketo", .02), ("Pipedrive", .03), ("Zoho", .04), ("SAP", .02), ("Oracle", .02),
    ("Workday", .015), ("Okta", .02), ("Cloudflare", .08), ("Vercel", .02), ("Twilio", .02),
    ("Mailchimp", .07), ("Klaviyo", .02),
]
FIRST = """Ahmed Aisha Alex Ali Amelia Ana Andrea Arjun Ayesha Ben Bilal Carlos Chen Chloe
Daniel David Diego Elena Emma Erik Fatima Felix Hana Hassan Isabel Ivan James Jin Jonas
Julia Kai Karan Laura Leila Lucas Luis Maria Mark Maya Mehmet Michael Mohammed Nadia Noah
Nora Oliver Omar Priya Rahul Ravi Sara Sarah Sebastian Sofia Sophie Thomas Usman Victor
Wei Yuki Zain Zara Grace Hiro Ines Jakub Kofi Lena Mateo Nina Olga Pedro Rosa Sanjay Tariq
Uma Vera Will Yara Zoe""".split()
LAST = """Smith Khan Garcia Mueller Patel Wang Kim Silva Rossi Novak Ahmed Johnson Brown Lee
Martin Lopez Gonzalez Schmidt Singh Chen Ali Hussain Nguyen Kowalski Jansen Dubois Moreau
Tanaka Sato Ivanov Petrov Hansen Larsen Andersson Nilsson Costa Pereira Fernandez Sanchez
Romero Okafor Mensah Cohen Levi Yilmaz Demir Shah Malik Qureshi Siddiqui Rahman Begum
Murphy Kelly Walsh OBrien Taylor Wilson Clark Lewis Walker Young King Wright Scott Green
Baker Adams Nelson Hill Campbell Mitchell Roberts Carter Phillips Evans Turner Torres
Parker Collins Edwards""".split()
CO_A = """Blue North Bright Clear Swift Prime Nova Peak Summit Silver Iron Green Red Urban
Smart Quantum Vertex Apex Core Next Open True Bold Pure Rapid Solid Global Metro Atlas
Orbit Pixel Cloud Data Signal Harbor River Stone Cedar Maple Falcon""".split()
CO_B = """Labs Systems Works Group Partners Solutions Digital Logistics Health Capital Media
Analytics Foods Retail Studio Networks Dynamics Ventures Holdings Tech Energy Motors Care
Learning Realty Legal Consulting Security Cloud Commerce""".split()
TLDS = ["com", "com", "com", "io", "co", "net", "de", "co.uk", "in", "ai"]


def _q(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _arr(values) -> str:
    return "[" + ",".join(_q(v) if isinstance(v, str) else str(v) for v in values) + "]"


def _u(key: str, salt: str) -> str:
    """Uniform [0,1) from a key expression and a salt."""
    return f"(cityHash64({key}, {_q(salt)}) % 1000000) / 1000000.0"


def _pick(pairs, key: str, salt: str) -> str:
    """Weighted pick: value whose cumulative weight first exceeds a uniform draw."""
    vals = [p[0] for p in pairs]
    total = sum(p[1] for p in pairs)
    cum, acc = [], 0.0
    for p in pairs:
        acc += p[1] / total
        cum.append(round(acc, 6))
    cum[-1] = 1.000001
    return f"{_arr(vals)}[arrayFirstIndex(c -> c > {_u(key, salt)}, {_arr(cum)})]"


def _pool(words, key: str, salt: str) -> str:
    return f"{_arr(words)}[1 + cityHash64({key}, {_q(salt)}) % {len(words)}]"


def lead_select(start: int, count: int, n_companies: int) -> str:
    """SELECT producing `count` leads with lead_id in [start, start+count)."""
    co = "company_id"
    tags_expr = (
        f"arrayFilter((t, p) -> (cityHash64({co}, t) % 1000) / 1000.0 < p, "
        f"{_arr([t for t, _ in TECH_TAGS])}, {_arr([p for _, p in TECH_TAGS])})"
    )
    band_points = "[4, 8, 12, 14, 15, 15, 12]"
    return f"""
    SELECT
        lead_id, company_id, company_name, company_domain, country, industry,
        employee_band, founded_year, funding_stage, tech_tags,
        concat(first, ' ', last) AS full_name,
        multiIf(
            seniority = 'C-level', multiIf(department = 'Engineering', 'CTO', department = 'Marketing', 'CMO',
                                           department = 'Finance', 'CFO', department = 'Operations', 'COO',
                                           department = 'Sales', 'CRO', 'CEO'),
            seniority = 'Founder', 'Co-Founder',
            seniority = 'VP', concat('VP of ', department),
            seniority = 'Director', concat('Director of ', department),
            seniority = 'Manager', concat(department, ' Manager'),
            concat(department, ' Specialist')) AS title,
        seniority, department,
        if(has_email, concat(lower(first), '.', lower(last), '@', company_domain), '') AS email,
        if(has_email, email_status_raw, 'missing') AS email_status,
        if(has_phone, concat('+', toString(10000000000 + cityHash64(lead_id, 'phone') % 89999999999)), '') AS phone,
        source, intent_score,
        toUInt8(least(100,
            multiIf(seniority = 'C-level', 25, seniority = 'Founder', 25, seniority = 'VP', 22,
                    seniority = 'Director', 18, seniority = 'Manager', 12, 5)
          + multiIf(email_status = 'valid', 20, email_status = 'risky', 8, email_status = 'unknown', 5, 0)
          + {band_points}[employee_band]
          + intent_score * 0.25
          + if(has_phone, 5, 0)
          + if(funding_stage != '', 5, 0)
          + length(tech_tags))) AS lead_score,
        multiIf(lead_score >= 80, 'A+', lead_score >= 65, 'A', lead_score >= 50, 'B',
                lead_score >= 35, 'C', 'D') AS grade,
        toDate(toDateTime({_q(REF_DATE)}) - toIntervalDay(cityHash64(lead_id, 'ver') % 700)) AS last_verified_at,
        toDateTime({_q(REF_DATE)}) - toIntervalSecond(cityHash64(lead_id, 'upd') % (86400 * 365)) AS updated_at
    FROM (
        SELECT
            number AS lead_id,
            toUInt32(floor({n_companies} * pow({_u('number', 'co')}, 1.6))) AS company_id,
            concat({_pool(CO_A, 'company_id', 'na')}, ' ', {_pool(CO_B, 'company_id', 'nb')}) AS company_name,
            concat(lower({_pool(CO_A, 'company_id', 'na')}), lower({_pool(CO_B, 'company_id', 'nb')}),
                   '-', toString(company_id), '.', {_pool(TLDS, 'company_id', 'tld')}) AS company_domain,
            {_pick(COUNTRIES, co, 'country')} AS country,
            {_pick(INDUSTRIES, co, 'industry')} AS industry,
            toUInt8({_pick([(b, w) for b, w, _ in EMPLOYEE_BANDS], co, 'band')}) AS employee_band,
            toUInt16(2025 - floor(75 * pow({_u(co, 'founded')}, 2.2))) AS founded_year,
            {_pick(FUNDING, co, 'funding')} AS funding_stage,
            {tags_expr} AS tech_tags,
            {_pool(FIRST, 'number', 'first')} AS first,
            {_pool(LAST, 'number', 'last')} AS last,
            {_pick(SENIORITY, 'number', 'seniority')} AS seniority,
            {_pick(DEPARTMENTS, 'number', 'dept')} AS department,
            {_u('number', 'hasemail')} < 0.70 AS has_email,
            {_pick(EMAIL_STATUS, 'number', 'estatus')} AS email_status_raw,
            {_u('number', 'hasphone')} < 0.30 AS has_phone,
            {_pick(SOURCES, 'number', 'source')} AS source,
            toUInt8(floor(100 * pow({_u(co, 'intent')}, 2.5))) AS intent_score
        FROM numbers({start}, {count})
    )
    """


def signal_select(start: int, count: int, n_companies: int) -> str:
    return f"""
    SELECT
        toUInt32(floor({n_companies} * pow({_u('number', 'sigco')}, 1.3))) AS company_id,
        toDateTime({_q(REF_DATE)}) - toIntervalSecond(cityHash64(number, 'sigts') % (86400 * 180)) AS ts,
        {_pick(SIGNAL_TYPES, 'number', 'sigtype')} AS signal_type,
        toUInt8(1 + cityHash64(number, 'sigstr') % 100) AS strength
    FROM numbers({start}, {count})
    """
