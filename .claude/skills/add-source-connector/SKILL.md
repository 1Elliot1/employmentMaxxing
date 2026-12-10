---
name: add-source-connector
description: Step-by-step workflow for adding or changing a EmploymentMaxxing job source connector (ATS boards like Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Workday CXS, JSON-LD careers pages; APIs like Adzuna, USAJOBS, Remotive, Himalayas, Jobicy, RemoteOK; RSS feeds like We Work Remotely and ProBlogger; or the JobSpy scraper plugin). Use it whenever you create a file under src/employmentmaxxing/connectors/, map a source's fields to NormalizedPosting, add a source to the registry, change a connector's rate limits or budgets, or fix a connector that broke. Covers scaffolding, field mapping, date confidence, politeness policy, fixtures, contract tests and docs.
---

# Add (or change) a source connector

A connector's whole job is to turn one source's responses into `NormalizedPosting`s **honestly**. The most important thing it reports is *when the job was really first posted and how sure we are*. The Real Job Score, the "posted within" filter and repost detection all depend on that, so a connector that reports a refreshed board date as `exact` silently breaks EmploymentMaxxing's core promise.

## 0. Before you start
- Read the source's section in `docs/SOURCES.md` (endpoint, fields, date field, limits, terms), plus SPEC §4.2 (contract), FR-401–409 (normalization) and NFR-POL (politeness).
- From M1 on, `src/employmentmaxxing/connectors/base.py` exists. **If its names differ from the template in `assets/`, update the template first** (in this skill folder) so later scaffolds stay correct, and mention it in the change.

## 1. Scaffold
```bash
uv run python .claude/skills/add-source-connector/scripts/scaffold_connector.py \
  --id workable --kind ats --display-name "Workable" \
  --attribution-url "https://www.workable.com" --tier 1
```
This creates, without overwriting anything:
- `src/employmentmaxxing/connectors/<kind_dir>/<id>.py` (from `assets/connector_template.py.tmpl`)
- `tests/integration/connectors/test_<id>.py` (from `assets/test_connector_template.py.tmpl`, prefilled with the AT-SRC test stubs)
- `tests/fixtures/<id>/` (empty, with a README listing the cases to record)

It then prints the line to add to `connectors/registry.py` and the checklist below.

## 2. Record fixtures first
Use the `record-test-fixture` skill. Minimum set: `board_basic` / `search_basic` (a normal response), plus at least one edge case (`empty`, `not_found_404`, pagination pages, or a malformed date). Write the mapping **against the fixture**, not against the docs. The fixture is the truth; SOURCES.md is the map.

## 3. Map fields → `NormalizedPosting`
Work through this table for every connector:

| Output | Rule |
|---|---|
| `source_job_id` | Stable ID from the source. Never a list index or a hash of mutable fields. Use a hash of the canonical URL only if the source has no ID (RSS without guid). |
| `title`, `company_name` | Raw display values. Normalization happens in `normalize/`, not here. |
| `url`, `apply_url`, `direct_url` | `direct_url` = the employer/ATS URL when known. It drives ATS discovery and verification (FR-303/503), so extract it whenever the source exposes it. |
| `locations_raw` | Every location string the source gives (multi-location matters). |
| `posted_claim_at` + `posted_confidence` | `exact` only for a true first-published field (Greenhouse `first_published`, Lever `createdAt`, Ashby `publishedAt`, SmartRecruiters `releasedDate`, Workable `published_on`, JSON-LD `datePosted`, USAJOBS `PublicationStartDate`). Board/feed/API dates → `approx`. Workday relative text → parse per FR-408 (`approx`/`lower_bound`). **When unsure, choose the weaker confidence.** |
| `posted_claim_text` | The raw date string, kept for display and debugging. |
| `valid_through` | JSON-LD `validThrough`, USAJOBS `ApplicationCloseDate`, Himalayas expiry, etc. |
| salary fields + `salary_origin` | `structured` if the source has fields. Adzuna `salary_is_predicted=1` → `predicted`. Otherwise leave null; `normalize/salary.py` parses the text later. |
| `employment_type_raw`, `remote_raw` | Pass through; the normalizers map them. |
| `description_html` | Raw HTML (it's sanitized centrally). Greenhouse content is entity-escaped, so unescape it first. Plain text only → wrap it in `<p>` blocks. |
| `raw` | The source item as-is (the orchestrator truncates it at 256 KB). |

Keep parsing **pure** (`normalize(raw, fetched_at)` has no I/O). Fetching lives in `fetch()`. That way most tests never touch the HTTP mock.

## 4. Declare the policy (politeness is part of correctness)
Set `ConnectorPolicy` from SOURCES.md: `per_host_concurrency` (≤ 2; Workday 1), `min_spacing_s` (0.25 documented APIs / 1.0 undocumented or feeds), `max_calls_per_day`/`per_month` (Remotive 4/day; Adzuna budgeted), `attribution` (name + URL, **required** for Remotive, Himalayas, RemoteOK, WWR), `provides_full_description` (False for snippet sources such as Adzuna). The orchestrator enforces the policy. The connector only declares it. Never sleep inside a connector.

## 5. Fetch behavior
- Use `ctx.http` (the shared client with rate limiting, retries, ETag support and secret-safe logging). Never create your own `httpx` client.
- Pagination: follow the source's scheme. Stop early when a date-sorted page is entirely older than `ctx.window_start` (FR-206). Cap pages per run (`ctx.max_pages`).
- Budget is spent automatically: `ctx.http` charges one call to `ctx.budget` before every real request, retries included (docs/DECISIONS.md D-013). Don't call `ctx.budget.spend()` yourself. A `BudgetExhausted` exception ends the target cleanly.
- Raise domain errors: `NotFound` (slug or board gone, so the company gets `not_found`), `RateLimited(retry_after)`, `SourceError`. The orchestrator turns these into `source_run` statuses.
- ATS connectors fetch **one company board** per target. Keyword sources fetch **one query** per target (built by FR-205 from role profiles).

## 6. Tests (contract tests, no network)
The scaffolded test file has stubs. Fill them all in:
- `test_AT_SRC_01_parse_<id>`: fixture → the expected count and the exact field values for one representative item (title, company, url, date + confidence, location list, salary origin).
- `test_AT_SRC_02_idempotent_<id>`: ingest twice → 0 new, 0 updated.
- `test_AT_SRC_03_retries_<id>` and `test_AT_SRC_04_rate_limit_<id>`: mocked 500s and 429s (sleep mocked).
- `test_AT_SRC_05_pagination_<id>` if paginated; `test_AT_SRC_07_sanitize_<id>` if the source returns HTML.
- Source-specific ACCEPTANCE tests (e.g. AT-SRC-06 Lever EU fallback, AT-SRC-10 WWR title split, AT-SRC-13 Remotive cap).
- A **date-confidence test** asserting the exact `posted_confidence` for each date shape the source can return.

## 7. Wire up and document
- Registry entry (the scaffold prints it); a default-enabled flag per SPEC §5.
- `docs/SOURCES.md`: remove "(verify)" for fields confirmed by your fixture, and fix anything that was wrong.
- The Sources page "good for" blurb (FR-1101).
- `docs/DECISIONS.md` entry if reality differed from the docs.
- Run the `milestone-gate` skill with `--quick` while iterating, and the full gate before calling the connector done.

## Common mistakes this skill exists to prevent
- Treating `updated_at` (Greenhouse) or a board's "posted" date as `exact`.
- Dropping `direct_url`, which silently disables verification for that source.
- Fetching full details for every item on huge boards (SmartRecruiters, Workday). Fetch details only for profile-matching or saved jobs.
- Calling a rate-limited source on every refresh and burning the daily cap (Remotive, Adzuna).
- Real company slugs in committed fixtures or tests. Use `acme`, `globex`, `initech`, `umbrella`.
