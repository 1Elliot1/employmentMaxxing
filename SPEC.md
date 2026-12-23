# EmploymentMaxxing: Product & Technical Specification

**Version:** 1.0  **Date:** 2026-12-09  **Status:** Ready to build
**Companion docs:** `CLAUDE.md` (agent working rules) · `docs/ACCEPTANCE.md` (definition of done and tests) · `docs/SOURCES.md` (connector reference) · `docs/SCORING.md` (Real Job Score) · `config/role_profiles.example.yaml`

---

## 0. How to read this spec

- **Audience:** Claude Code (the coding agent) first, humans second.
- **Requirement IDs:** `FR-xxx` (functional) and `NFR-xxx` (non-functional). Tests in `docs/ACCEPTANCE.md` reference these IDs.
- **Priority (MoSCoW):**
  - **MUST**: required for v1 "Done".
  - **SHOULD**: expected in v1. It may be cut only if it is listed in `docs/DECISIONS.md` with a reason.
  - **COULD**: nice to have. Build it only after every MUST and SHOULD passes.
- **When the spec is silent:** pick the simplest option that agrees with the rest of the spec, then record it in `docs/DECISIONS.md` (one short entry: context → decision → consequence).
- **When the spec looks wrong** (for example, a source's API changed): don't guess. Record what you observed in `docs/DECISIONS.md`, apply the most conservative fix, and flag it in `PROGRESS.md`.

---

## 1. Problem and goals

### 1.1 Problem
Applying through LinkedIn and Indeed, even when clicking through to the employer's site, gets very few responses. Three things drive that:

1. **Stale and ghost postings.** Many listings are old, reposted, already filled, or never tied to a real opening. Boards often "refresh" the date shown, so a posting looks new when it isn't.
2. **Scattered inventory.** Real openings live on company applicant-tracking-system (ATS) boards (Greenhouse, Lever, Ashby, Workday, and others), on niche boards, and on the big aggregators. Nothing combines them.
3. **No feedback loop.** Job seekers can't see which sources or kinds of posting actually lead to replies.

### 1.2 Goals
| ID | Goal |
|---|---|
| G1 | One local app that pulls postings from company ATS boards, free job APIs and feeds, and, as an opt-in, LinkedIn/Indeed. |
| G2 | Rank and filter by how likely a job is to be **real, open, and recent**, using a transparent **Real Job Score**. |
| G3 | Strong filters, above all the **true posting date**, plus role/title, keywords, location/remote, type, seniority, salary, source and score. |
| G4 | A built-in **application tracker** that also measures which sources and score bands actually get responses. |
| G5 | **Works for any field.** Starter **Role Profiles** cover copywriting/content, marketing/advertising and security/data, and new ones are plain YAML. |
| G6 | **Free, local, private,** and installable by a non-technical person. |

### 1.3 Non-goals (v1)
No AI-written resumes or cover letters. No form autofill. No automatic application submission. No hosted or multi-user deployment. No mobile app. No LinkedIn login, cookies, proxy rotation or CAPTCHA solving. Section 13 lists more.

---

## 2. Users, decisions, defaults

### 2.1 Personas
- **P1: Technical user.** Security automation / security data / ML. Comfortable with a terminal. Prefers urban metros or remote. Wants fewer, higher-quality applications and plans to lean on referrals.
- **P2: Non-technical user.** Copywriting / content / marketing / advertising, entry-to-mid level. Will not use a terminal beyond double-clicking a launcher. Uses Windows or macOS. Open to full-time, part-time, contract and freelance work.

### 2.2 Decisions confirmed by the owner (2026-12-09)
| ID | Decision |
|---|---|
| D1 | **Local app.** Each person runs their own copy. No accounts, no hosting, no shared server. |
| D2 | **LinkedIn/Indeed come only through an optional, logged-out scraper plugin**, which is **off by default**. |
| D3 | **On the applying side, v1 is an application tracker only.** No AI writing, no autofill, no auto-submit. |
| D4 | **Python backend with a simple server-rendered web UI.** |

### 2.3 Defaults chosen by the spec author (each can be changed via `DECISIONS.md`)
| Topic | Default |
|---|---|
| Name | **EmploymentMaxxing** (package `employmentmaxxing`) |
| Python | 3.12 |
| Env / packaging | `uv` (with `pyproject.toml` and `uv.lock`) |
| Web | FastAPI + Jinja2 templates + **HTMX** (vendored). **No Node build step.** |
| CSS | One small classless/utility stylesheet (for example, Pico.css), vendored |
| Drag & drop | SortableJS, vendored, with a keyboard-accessible fallback |
| DB | SQLite (WAL mode) + **FTS5**, SQLAlchemy 2.x, Alembic migrations |
| HTTP | `httpx` (async), `tenacity` for retries |
| Scheduling | APScheduler, in-process while the app runs; a CLI `refresh` command for OS schedulers |
| CLI | Typer |
| HTML sanitizing | `nh3` |
| Fuzzy matching | `rapidfuzz` |
| Feeds | `feedparser` |
| Data dir | `platformdirs` user data dir, e.g. `~/.local/share/employmentmaxxing` / `%LOCALAPPDATA%\employmentmaxxing`; `--data-dir` overrides it |
| Refresh cadence | Every 6 h while the app is running, plus a manual "Refresh now" |
| Country | US by default; configurable |
| Location matching | Text, state and metro-alias matching. **No geocoding or radius search in v1.** |

---

## 3. Glossary
- **Source / Connector:** a module that fetches postings from one origin (an ATS API, a job API, an RSS feed, or the scraper plugin).
- **Posting:** one listing as a single source reports it. Stored raw plus normalized.
- **Job:** the **canonical, deduplicated** opening. It can have many postings across sources.
- **ATS board:** a company's job board hosted by an ATS (for example, `boards.greenhouse.io/acme`).
- **Watched company:** a company whose ATS board EmploymentMaxxing fetches on every refresh.
- **Verified on company site:** the job is live on the company's own ATS board (or an official system of record such as USAJOBS).
- **best_posted_at:** the best estimate of when the job was **first** published, with a **confidence** of `exact`, `approx`, or `lower_bound`.
- **Repost:** a job that disappears and reappears under a new ID or with a reset date, matched to an earlier job.
- **Role Profile:** a reusable definition of what a user is looking for: titles, exclusions, keywords, locations, types, and per-source query settings.
- **Saved Search:** a role profile plus filters, with "new since last viewed" tracking and optional notifications.
- **Real Job Score (RJS):** a 0–100 score with a human-readable breakdown (see `docs/SCORING.md`).

---

## 4. System overview

```
           ┌──────────── APScheduler (every 6h) ── CLI: employmentmaxxing refresh ─────────────┐
           ▼                                                                         │
 ┌──────────────────┐   ┌────────────────────────── Connectors ────────────────────┐ │
 │ Ingest           │──▶│ ATS: Greenhouse · Lever · Ashby · SmartRecruiters ·      │ │
 │ orchestrator     │   │      Workable · Workday(CXS) · JSON-LD careers pages     │ │
 │ (per-source      │   │ API: Adzuna · USAJOBS · Remotive · Himalayas · Jobicy ·  │ │
 │  isolation,      │   │      RemoteOK                                            │ │
 │  rate limits,    │   │ Feed: We Work Remotely RSS · ProBlogger RSS              │ │
 │  budgets)        │   │ Plugin (opt-in): JobSpy → LinkedIn/Indeed/ZipRecruiter/  │ │
 └────────┬─────────┘   │      Glassdoor/Google                                    │ │
          ▼             └──────────────────────────────────────────────────────────┘ │
   Normalize (titles, locations, dates, salary, type, seniority, HTML→text)           │
          ▼                                                                          │
   Match & dedupe (ATS URL match → exact key → fuzzy)  ──▶ ATS discovery ────────────┘
          ▼
   Liveness (open/closed/stale) + Repost detection
          ▼
   Real Job Score (signals → score + breakdown)
          ▼
   SQLite (+FTS5)  ◀──▶  FastAPI (HTML via Jinja/HTMX + JSON API)  ◀──▶  Browser @ 127.0.0.1
```

### 4.1 Repository layout (target)
```
employmentmaxxing/
  CLAUDE.md  SPEC.md  PROGRESS.md  README.md  CHANGELOG.md
  pyproject.toml  uv.lock  alembic.ini
  config/role_profiles.example.yaml  config/metros.yaml
  scripts/start.command  scripts/start.sh  scripts/start.ps1  scripts/start.bat
  scripts/gen_synthetic.py
  .claude/skills/            # project skills (gate, fixtures, connector scaffold, UI, security); see CLAUDE.md
  src/employmentmaxxing/
    cli.py  config.py  logging.py
    db/models.py  db/session.py  db/migrations/
    ingest/orchestrator.py  ingest/http.py  ingest/detect.py  ingest/discovery.py  ingest/liveness.py
    connectors/base.py  connectors/registry.py
    connectors/ats/{greenhouse,lever,ashby,smartrecruiters,workable,workday,jsonld}.py
    connectors/apis/{adzuna,usajobs,remotive,himalayas,jobicy,remoteok}.py
    connectors/feeds/{wwr,problogger}.py
    connectors/plugins/jobspy_adapter.py
    normalize/{titles,locations,dates,salary,employment,seniority,text}.py
    match/dedup.py
    scoring/{signals,engine}.py  scoring/default_weights.yaml
    search/{query_parser,filters,fts}.py
    tracker/{service,reminders,csv_io}.py
    notify/digest.py
    web/app.py  web/security.py  web/routes/*.py  web/templates/  web/static/
  tests/unit/  tests/integration/  tests/e2e/  tests/perf/  tests/live/  tests/fixtures/<source>/
  docs/ACCEPTANCE.md  docs/SOURCES.md  docs/SCORING.md  docs/DECISIONS.md  docs/LIVE_CHECK.md
```

### 4.2 Connector contract (MUST)
```python
class Connector(Protocol):
    id: str                                   # "greenhouse", "adzuna", "wwr", ...
    kind: Literal["ats", "api", "feed", "scraper"]
    tier: int                                 # 1=ATS/official, 2=API, 3=feed, 4=scraper (used for canonical priority)
    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]: ...
    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting: ...
```
- `FetchTarget` is either a **company board** (ATS kinds) or a **query** (API, feed and scraper kinds), built from role profiles and filters.
- `FetchContext` carries the shared HTTP client, the rate limiter, the per-source budget, a logger and a clock. **Inject the clock** so tests can freeze time.
- Each connector declares its **policy**: `min_interval`, `max_calls_per_day`, `per_host_concurrency`, `attribution` (name + URL), and `provides_full_description` (bool).
- To add a new connector you need **one module, one fixture set, and one registry entry**. Nothing else changes (NFR-MNT-3).

---

## 5. Data sources (summary)

`docs/SOURCES.md` holds the full detail: endpoints, field mappings, date fields, pagination, limits, terms and detection patterns.

| Source | Kind | Auth | True "first posted" field | Default | Pri |
|---|---|---|---|---|---|
| Greenhouse Job Board API | ATS | none | `first_published` (fall back to `updated_at` as approx) | on | MUST |
| Lever Postings API (global + EU host) | ATS | none | `createdAt` (epoch ms) | on | MUST |
| Ashby Posting API | ATS | none | `publishedAt` | on | MUST |
| SmartRecruiters Posting API | ATS | none | `releasedDate` | on | MUST |
| Workable public widget API | ATS | none | `published_on` / `created_at` | on | SHOULD |
| Workday CXS (undocumented) | ATS | none | `postedOn` relative text ("Posted 5 Days Ago", "30+") → approx / lower bound | on | MUST |
| Generic careers page via schema.org `JobPosting` JSON-LD | ATS-ish | none | `datePosted` (+ `validThrough`) | on | SHOULD |
| Adzuna | API | free key | `created` (board date → approx) | on if key | MUST |
| USAJOBS | API (official) | free key + email | `PublicationStartDate` (exact); `ApplicationCloseDate` | on if key | SHOULD |
| Remotive | API | none | `publication_date` (feed delayed 24 h) | on | SHOULD |
| Himalayas | API | none | publish date field (see SOURCES) | on | SHOULD |
| Jobicy | API | none | `pubDate` | on | SHOULD |
| RemoteOK | API | none | `date` / `epoch` | on | COULD |
| We Work Remotely RSS (category feeds) | feed | none | `pubDate` | on | MUST |
| ProBlogger job board RSS | feed | none | `pubDate` | on | MUST |
| JobSpy plugin: LinkedIn, Indeed, ZipRecruiter, Glassdoor, Google | scraper | none (**never** credentials) | `date_posted` (board-claimed → approx) | **off** | MUST (as opt-in) |
| The Muse | API | — | — | off | COULD (status unclear; verify first) |

**Copywriting/marketing note.** ProBlogger, WWR "Sales and Marketing" and "All Other", Jobicy (`industry=copywriting` / `marketing`), Remotive (writing and marketing categories), Himalayas, Adzuna and USAJOBS (Writer-Editor 1082, Public Affairs 1035, Technical Writing 1083) give non-tech roles real coverage without the scraper. ATS boards of agencies, brands, publishers and SaaS companies come next, through discovery (FR-303).

---

## 6. Functional requirements

### 6.1 Onboarding and configuration (FR-100s)
- **FR-101 (MUST)** On first run, a **setup wizard** in the browser asks for: (1) role profiles to start from (pick one or more starter profiles or a blank one); (2) locations plus remote preference; (3) which sources to enable, with a key field for Adzuna and USAJOBS and a link to the free signup page; (4) the **scraper plugin toggle**, with a plain-language notice (see §11) and default **off**; (5) refresh cadence; (6) optional contact email, used as the User-Agent contact for APIs that ask for one.
- **FR-102 (MUST)** **Demo mode:** a "Load sample data" button and a `employmentmaxxing demo` command load bundled fixture data (≥ 300 synthetic jobs across ≥ 6 sources, with every score bucket and every tracker status represented). This works fully offline.
- **FR-103 (MUST)** Role profiles live in `role_profiles.yaml` in the data dir. They can be edited in the UI (form editor) and in the file. Bad YAML produces a clear error and never crashes the app. The schema is in `config/role_profiles.example.yaml`.
- **FR-104 (MUST)** Secrets (API keys, SMTP password) live in `<data_dir>/.env`, or in the OS keyring when one is available (SHOULD). Everything else lives in `<data_dir>/config.toml`. The UI masks secrets, with show/hide.
- **FR-105 (SHOULD)** Settings → "Export my setup" / "Import setup" covers role profiles, watched companies and saved searches, **never secrets**. This lets two users share watchlists.

### 6.2 Ingestion and refresh (FR-200s)
- **FR-201 (MUST)** A refresh runs every enabled connector against its targets: watched companies for ATS connectors, profile-derived queries for API, feed and scraper connectors.
- **FR-202 (MUST)** **Failure isolation.** One connector or target failing never stops the others. Each run writes a `source_run` row (status `ok` | `partial` | `failed` | `rate_limited` | `refused` | `skipped`, counts, duration, error summary).
- **FR-203 (MUST)** **Idempotent ingest.** Re-ingesting identical data creates no duplicates and doesn't update `updated_at` or `content_hash`.
- **FR-204 (MUST)** **Budgets.** Each API connector has a configurable call budget (per day and per month where relevant, e.g. Adzuna). The orchestrator stops issuing calls once the budget is spent, marks the run `skipped: budget`, and the Sources page shows the remaining budget.
- **FR-205 (MUST)** Query generation for keyword APIs: for each enabled role profile, take `sources.api_queries` (or else the first 5 of `title_any`) × the profile's locations (or a single nationwide/remote query), then dedupe queries. Request **newest first** and **posted within N days** (default 14) when the API supports it.
- **FR-206 (MUST)** **Incremental fetch.** Use ETag/Last-Modified when the source supports them. Stop paginating once a whole page is older than the profile window (sources sorted by date only).
- **FR-207 (MUST)** "Refresh now" in the UI and `employmentmaxxing refresh [--source X] [--company Y] [--profile Z]` on the CLI. The UI shows live progress (HTMX polling every 2 s) per source.
- **FR-208 (SHOULD)** The scheduler skips a run if the previous one is still going. Refresh state survives restarts: the next run is computed from the last finished run.

### 6.3 Companies, ATS detection, discovery (FR-300s)
- **FR-301 (MUST)** **Add company by URL.** Paste a careers URL, ATS URL or company homepage, and `detect` returns `{ats_type, slug/tenant/site, board_url, confidence, sample_job_count}`. It does this by (a) matching URL patterns, then (b) fetching the page (SSRF-guarded, NFR-SEC-5) and looking for embedded ATS markers, then (c) looking for JSON-LD `JobPosting`, then (d) following the page's own careers links and looking there (D-117). Before saving, it confirms by calling the ATS API and showing the job count.
- **FR-302 (MUST)** **Company watchlist page:** name, ATS, board link, watched toggle, last check status and time, open job count, matching job count (against enabled profiles), and a "remove" action.
- **FR-303 (MUST)** **Discovery.** When any non-ATS posting (API, feed or scraper) has an apply or direct URL matching a known ATS pattern, create a company row with `discovered_via=<source>` and **auto-watch** it (setting `auto_watch_discovered`, default on, capped by `max_watched_companies`, default 300). Discovered companies show up in a "Discovered" tab where they can be approved or ignored. Ignoring one stops it being auto-watched again.
- **FR-304 (MUST)** **Targeted verification fetch.** When discovery creates or updates a company, fetch that board within the same refresh, so the triggering posting can be verified right away (FR-503).
- **FR-305 (SHOULD)** Staffing agencies: keep a bundled, editable list (`config/staffing_agencies.txt`) plus heuristics ("our client", "on behalf of our client", "staffing", "recruiting agency" in the company name or description). Set `job.is_staffing=true`. This is filterable and is **not** part of the score by default.
- **FR-306 (MUST)** **Never invent ATS slugs.** Starter watchlists may only contain slugs verified by `employmentmaxxing detect` against the live API. Tests use fictional slugs (`acme`, `globex`, `initech`) with recorded or synthetic fixtures.

### 6.4 Normalization, dedupe, dates (FR-400s)
- **FR-401 (MUST) Titles.** Lowercase; expand abbreviations (`sr`/`sr.`→senior, `jr`→junior, `mgr`→manager, `&`→and); strip requisition IDs, bracketed codes and trailing location or remote suffixes (e.g. `- Remote`, `(NYC)`); collapse whitespace. Keep the original title for display.
- **FR-402 (MUST) Seniority** inferred from the title: `intern`, `entry` (junior, associate, assistant, coordinator, "I", entry-level), `mid` (default when nothing else fires), `senior` (senior, "II"/"III" when paired with senior wording), `lead_plus` (lead, principal, staff, head, director, VP, chief). **Years required** parsed from the description (patterns like `3+ years`, `2-4 years of experience`, `minimum of five years`, with number words one through fifteen) → `min_years_required` (int or null).
- **FR-403 (MUST) Locations.** Parse into a list of `{city, state, country, remote_type, remote_scope}`. `remote_type` ∈ {remote, hybrid, onsite, unknown}; `remote_scope` ∈ {us, country:<CC>, worldwide, unknown}. Handle multi-location strings, "Remote - US", "Anywhere", "United States", state names and abbreviations. Metro aliases come from `config/metros.yaml` (e.g. NYC ⇒ New York, Brooklyn, Manhattan, Queens, Bronx, Staten Island, Jersey City, Hoboken).
- **FR-404 (MUST) Employment type** ∈ {full_time, part_time, contract, temporary, internship, freelance, unknown}, mapped from structured fields first and keywords second.
- **FR-405 (MUST) Salary.** Use structured fields first (`salary_origin=structured`). Otherwise parse ranges from the description (`$60,000–$75,000`, `$60k-75k`, `$28/hr`, `USD 90,000`) → `salary_origin=parsed`. Adzuna `salary_is_predicted=1` → `salary_origin=predicted`. Store min, max, currency and period, plus annualized min and max (hourly × 2080, monthly × 12, weekly × 52). **Only `structured` and `parsed` count as "salary disclosed".**
- **FR-406 (MUST) HTML → text.** Sanitize every HTML description with `nh3` (allowlist: p, br, ul, ol, li, strong, em, b, i, a[href], h1–h4, blockquote) before storing `description_html`. Store `description_text` for FTS. Unescape Greenhouse's entity-escaped `content` before sanitizing.
- **FR-407 (MUST) Dedupe / matching**, in this order:
  1. **ATS URL match.** A posting's apply/direct URL resolves to an ATS job that is already ingested (same ATS + slug + job ID) → same job.
  2. **Exact key.** `(company_key, normalized_title, primary_location_key)`, where `company_key` is the normalized company name with suffixes removed (inc, llc, ltd, corp, co, the) and `primary_location_key` is `remote:<scope>` or `city|state`.
  3. **Fuzzy.** Same `company_key`, `rapidfuzz.token_sort_ratio(normalized_title) ≥ 92` and the same seniority (D-112; `token_set_ratio` before), overlapping location (or both remote), and `best_posted_at` within 45 days of each other.
  - Never merge two ids that an employer's own board lists at the same time, unless title, places and description are the same (D-112).
  - Never merge across different companies. Never merge when the titles differ in **role noun** (e.g. *copywriter* vs *copy editor*, *engineer* vs *analyst*); use a small role-noun lexicon.
  - **Canonical field priority:** tier 1 (ATS/USAJOBS) > tier 2 (API) > tier 3 (feed) > tier 4 (scraper). Within a tier, the most recent fetch wins.
- **FR-408 (MUST) best_posted_at**, in priority order:
  1. ATS true first-published field → `exact`.
  2. JSON-LD `datePosted` → `exact`.
  3. USAJOBS `PublicationStartDate` → `exact`.
  4. API or feed date → `approx`.
  5. Workday relative text: "Posted Today" → today; "Posted Yesterday" → −1 d; "Posted N Days Ago" → −N d (all `approx`); "Posted 30+ Days Ago" → −31 d, `lower_bound`.
  6. Scraper board date → `approx`.
  7. Otherwise `first_seen_at` → `lower_bound`.
  - **Always** take the **earliest** credible date across a job's postings and its repost chain, and keep the date each source claims in `posted_claims` (JSON) for display.
  - If a board-claimed date is **newer** than the job's earliest known date by more than 3 days, set the `date_refreshed` flag. The UI shows "Board shows: 1 day ago · First seen: 23 days ago".
- **FR-409 (MUST) Reposts.** When a new posting (new source ID) matches a job that is **closed** or was last seen in the past 120 days (same exact or fuzzy key), attach it to the **existing** job (reopen it) and increment `repost_count`. Don't create a new job. Record a `job_event(kind=reposted)`.

### 6.5 Liveness and Real Job Score (FR-500s)
- **FR-501 (MUST) ATS liveness.** A job sourced from an ATS is `open` while present in the latest successful board fetch. It becomes `closed` after being **absent from 2 consecutive successful fetches** of that board. A failed fetch never changes status. `closed_at` = the time of the second miss.
- **FR-502 (MUST) Non-ATS liveness.** API, feed and scraper postings not seen for `stale_after_days` (default 10) → `stale`. Hidden by default, but filterable. JSON-LD or USAJOBS `validThrough`/`ApplicationCloseDate` in the past → `closed`.
- **FR-503 (MUST) Verification.** `verified=true` when the job has a live tier-1 posting. `contradicted=true` when the job has no tier-1 posting **but** the company's ATS board was fetched successfully within the last 48 h (the posting isn't there). Both feed the score.
- **FR-504 (MUST) Saved/applied liveness check.** For jobs that are saved or have an application and are **not** ATS-backed, a daily URL check runs: GET, follow ≤ 5 redirects, SSRF-guarded. It marks the job `closed` on HTTP 404/410, a redirect to a generic listing/home page, or closure phrases ("no longer accepting applications", "position has been filled", "job not found", "this job has expired"). **Skip linkedin.com URLs.** At most 1 check per job per day.
- **FR-505 (MUST) Real Job Score.** Computed exactly as `docs/SCORING.md` defines it. Weights live in `scoring/default_weights.yaml` and can be overridden from the data dir. Stored on the job as `score` (int) and `score_breakdown` (list of `{signal_id, label, points, evidence}`). Recomputed whenever any input changes, plus nightly to account for aging.
- **FR-506 (MUST)** The disclosure detector flags postings that state they are **not for a current vacancy** (wording modeled on New York's pending S8877 bill and similar proposals), and extracts "intends to fill this position by/no sooner than <DATE>". These are inputs to the score (see SCORING).

### 6.6 Search and filters (FR-600s)
- **FR-601 (MUST) Query language** for the main search box (compiled to FTS5):
  - Bare terms are ANDed: `content writer`.
  - `OR` (uppercase): `copywriter OR "content writer"`.
  - Phrases: `"brand voice"`.
  - Exclusion: `-senior`, `-"sales development"`.
  - Field prefixes: `title:copywriter`, `company:acme`, `desc:"b2b saas"`.
  - Prefix match: `copywrit*`.
  - Grouping `( … )` is COULD.
  - Invalid syntax never errors. Fall back to treating the input as plain terms and show a small hint.
  - FTS5 special characters are escaped safely.
- **FR-602 (MUST) Filters** (query-string parameter names are normative; the tests use them):

| Param | Values | Notes |
|---|---|---|
| `posted_within` | `1d,3d,7d,14d,30d,any` (default `14d`) | uses `best_posted_at` |
| `posted_from`, `posted_to` | ISO dates | custom range; overrides `posted_within` |
| `include_estimated_dates` | bool, default `true` | when false, only `exact` dates qualify |
| `profile` | profile id | applies the profile's title/keyword/location/type rules |
| `q` | query string | FR-601 |
| `title_include`, `title_exclude` | comma lists | whole-word, case-insensitive, matched on the normalized title |
| `company_include`, `company_exclude` | comma lists | for this search only; companies to hide everywhere are a separate list in Settings (D-113) |
| `location` | multi | metro, state or city text |
| `remote` | `any,remote,hybrid,onsite` (multi) | |
| `remote_scope` | `any,us,worldwide` | |
| `employment_type` | multi | FR-404 values |
| `seniority` | multi | FR-402 values |
| `max_years_required` | int | jobs with unknown years pass |
| `salary_min` | int (annualized USD) | |
| `include_unknown_salary` | bool, default `true` | |
| `sources` | multi | connector ids |
| `verified_only` | bool | |
| `min_score` | 0–100 (default 0) | |
| `status` | `open,stale,closed` (default `open`) | |
| `hide` | multi: `dismissed,applied,saved,seen` (default `dismissed,applied`) | |
| `hide_staffing` | bool, default `false` | |
| `sort` | `newest,score,relevance,salary` (default `newest`) | `relevance` = FTS bm25 |
| `page`, `page_size` | ints (default 1 / 25, max 100) | |

- **FR-603 (MUST) Result cards** show: title, company, location chips, remote badge, **posted badge** ("3 days ago", with an ✓ for `exact` or "~" for `approx` / "≥" for `lower_bound`, and a tooltip naming the date source), salary (marked "est." if predicted), **score chip** colored by bucket (the tooltip lists the top 3 breakdown lines), "✓ On company site" badge, source chips ("also on: LinkedIn, Indeed"), flags (Reposted ×N, Date refreshed, Staffing agency, Not a current vacancy), "Early" badge when posted ≤ 3 d with an exact date, and actions: Save, Dismiss (optional reason: not relevant / too senior / location / pay / company / looks fake), Open, Mark applied.
- **FR-604 (MUST)** The URL fully reflects the filter state, so it can be bookmarked or shared. "Save this search" stores it as a Saved Search.
- **FR-605 (SHOULD) Triage mode.** A one-job-at-a-time queue of new, unseen jobs matching a saved search. Keyboard: `j`/`k` next/prev, `s` save, `d` dismiss, `o` open in new tab, `a` mark applied, `?` help.
- **FR-606 (MUST)** Opening a job or showing it in triage marks it `seen`. A "New" badge marks jobs first seen after the saved search's `last_viewed_at`.

### 6.7 Job detail (FR-700s)
- **FR-701 (MUST)** Detail page: sanitized description; every posting (source, link, claimed date, first and last seen); a **timeline** (first seen, reposts, date refreshes, closed/reopened); the full score breakdown with evidence; company card (ATS, board link, watched toggle, open job count); action buttons.
- **FR-702 (MUST)** "Apply on company site" links to the tier-1 URL when there is one, otherwise the best available URL. **EmploymentMaxxing never submits anything.**
- **FR-703 (SHOULD)** A "Report" menu lets the user record their judgment on a job (`looks_fake`, `already_filled`, `duplicate_of:<id>`). This is stored and used in Insights. It doesn't change the score in v1.

### 6.8 Saved searches and notifications (FR-800s)
- **FR-801 (MUST)** Saved searches page: name, profile, filters summary, new count since last viewed, last refresh, notify toggle, and actions (open, edit, delete, triage).
- **FR-802 (SHOULD) Daily email digest** via user-supplied SMTP (Gmail/Outlook app password instructions in the README). It contains, for notify-enabled searches, new jobs at or above `digest_min_score` (default 55) and follow-ups due today. It's sent at a configured local time when the app is running; `employmentmaxxing digest --send` is for OS schedulers. If there's nothing new, nothing is sent.
- **FR-804 (phase 2, D-118) Alerts.** Optional email after a refresh finds Strong matches in notify-enabled searches, once per job, up to `alerts_per_day` (default 3) emails a day. Same mail settings as the digest; off by default. `employmentmaxxing refresh --alert` is for OS schedulers.
- **FR-803 (COULD)** In-browser notification (Notification API) when a refresh finds new high-score jobs while the tab is open.

### 6.9 Application tracker (FR-900s)
- **FR-901 (MUST) Statuses:** `saved → applied → screening → interviewing → offer → accepted`, plus terminal `rejected`, `ghosted`, `withdrawn`. Any transition is allowed, and each one writes an `application_event` row (from, to, timestamp, note).
- **FR-902 (MUST)** Creating an application from a job **snapshots** the title, company, location, URL, salary, and the description text and HTML at that moment, so they survive the posting being deleted. Fields the user types or corrects are kept when the snapshot is retaken (D-110). Manual applications (URL plus fields) are allowed. If the URL matches an existing job, link them.
- **FR-903 (MUST) Fields:** applied_at, method (`company_site`, `linkedin`, `indeed`, `email`, `referral`, `recruiter`, `other`), source_job_id (nullable), resume_version (free text, suggested from the library), cover_letter (bool), cover_letter_version (same as resume_version; D-116), referral_contact, contact_name, contact_email, salary_expectation, next_action (text), next_action_due (date), notes (markdown, rendered sanitized), tags.
- **FR-904 (MUST) Reminders.** When status becomes `applied` and no `next_action_due` is set, create "Follow up" due in `followup_days` (default 7). A Dashboard widget and the tracker header show **due today / overdue**.
- **FR-905 (MUST) Ghosting suggestion.** Applications in `applied` with no event for `ghost_after_days` (default 21) get a **suggestion** ("Mark as ghosted?") but are **not** changed automatically.
- **FR-906 (MUST)** If a tracked job's posting closes, show a "Posting closed" badge on the application. The status doesn't change.
- **FR-907 (MUST) Views:** **Kanban** (columns: Saved, Applied, Screening, Interviewing, Offer, Closed, where Closed groups accepted/rejected/ghosted/withdrawn with sub-labels), **drag & drop plus a keyboard/menu alternative**, and a **table** view with sorting, filtering and search.
- **FR-908 (MUST) CSV export and import** of applications. Import has a column-mapping step so existing spreadsheets can be brought in. An export → import round trip is lossless for all fields.

### 6.10 Insights (FR-1000s)
- **FR-1001 (MUST)** Funnel counts by status; applications per week (last 12 weeks).
- **FR-1002 (MUST)** **Response rate**, where *response* = any transition out of `applied` to screening, interviewing, offer, accepted or rejected. Broken down **by discovery source**, **by apply method**, **by Real Job Score bucket at the time of applying**, and **by posting age at the time of applying** (≤3 d, 4–7 d, 8–14 d, 15–30 d, >30 d). Show `n` next to every rate, and grey out cells with n < 5.
- **FR-1003 (SHOULD)** Time-to-first-response median, by source.
- **FR-1004 (SHOULD)** Source yield: jobs per source per week that pass the user's saved searches; share verified; share with exact dates.

### 6.11 Sources page and settings (FR-1100s)
- **FR-1101 (MUST)** Sources page: per connector, show enabled toggle, attribution, last run (status, counts, duration), next run, remaining budget, rate-limit cooldown, last error (expandable), "Run now", and a short "what this source is good for" blurb.
- **FR-1102 (MUST)** The scraper plugin card shows the §11 notice, the per-site toggles, the enforced limits (read-only), and a "Disable all" button.
- **FR-1103 (MUST)** Settings: data dir path (read-only), backup now, restore from backup, export/import setup (FR-105), **delete all data** (typed confirmation), time zone, followup/ghost days, stale days, digest settings, theme (light/dark/system).

### 6.12 CLI (FR-1200s), MUST unless marked
`employmentmaxxing serve [--host 127.0.0.1] [--port 8765] [--open]` · `employmentmaxxing init` · `employmentmaxxing demo` · `employmentmaxxing refresh [...]` · `employmentmaxxing detect <url>` · `employmentmaxxing add-company <url>` · `employmentmaxxing export {jobs,applications,setup} <path>` · `employmentmaxxing import {applications,setup} <path>` · `employmentmaxxing backup` · `employmentmaxxing restore [NAME] [--list] [--yes]` (works when the app can't start, D-114) · `employmentmaxxing doctor` (Python version, data dir writable, DB migrations current, FTS5 available, each enabled source reachable (or skipped offline), keys present) · `employmentmaxxing digest --send` (SHOULD) · `employmentmaxxing rescore`.

### 6.13 JSON API (SHOULD), used by tests and future tools
`GET /api/jobs` (FR-602 params) · `GET /api/jobs/{id}` · `POST /api/jobs/{id}/state` (`seen|saved|dismissed`, reason) · `GET/POST/PATCH/DELETE /api/applications` · `POST /api/applications/{id}/status` · `GET /api/sources` · `POST /api/refresh` · `GET /api/health`. JSON in and out, with the same CSRF and Host protections as the UI (NFR-SEC-3/4).

---

## 7. Data model (SQLite)

Use integer PKs, UTC `TIMESTAMP` columns (render in local time), and JSON columns stored as TEXT. Indices are listed where they matter.

| Table | Key columns |
|---|---|
| `company` | id, name, company_key (idx), domain, ats_type, ats_slug, ats_meta (JSON: tenant, wd_host, site, region), board_url, watched (bool, idx), discovered_via, ignored (bool), is_staffing, last_checked_at, last_check_status, created_at |
| `job` | id, company_id (idx), title, normalized_title, seniority, min_years_required, employment_type, locations (JSON), primary_location_key, remote_type (idx), remote_scope, salary_min, salary_max, salary_currency, salary_period, salary_annual_min (idx), salary_annual_max, salary_origin, best_posted_at (idx), posted_confidence, posted_claims (JSON), date_refreshed (bool), status (open/stale/closed, idx), closed_at, verified (bool, idx), contradicted (bool), repost_count, is_staffing, disclosure (none/not_current_vacancy/fill_by), fill_by_date, score (idx), score_breakdown (JSON), description_html, description_text, canonical_posting_id, first_seen_at, last_seen_at, updated_at |
| `posting` | id, job_id (idx), source (idx), source_job_id, UNIQUE(source, source_job_id), company_id, url, apply_url, direct_url, title, location_raw, posted_claim_at, posted_claim_text, valid_through, raw (JSON, ≤ 256 KB, truncated beyond), content_hash, first_seen_at, last_seen_at, missing_count, closed_at |
| `job_fts` | FTS5 external-content table over job(title, company_name, description_text, location_text) with sync triggers; tokenizer `unicode61 remove_diacritics 2` |
| `job_event` | id, job_id, kind (created/reposted/date_refreshed/closed/reopened/verified/contradicted/score_changed), at, detail (JSON) |
| `user_job_state` | job_id (PK), state (new/seen/saved/dismissed), dismissed_reason, report, updated_at |
| `role_profile` | mirrors the YAML; YAML is the source of truth, loaded into the DB on change |
| `saved_search` | id, name, profile_id, filters (JSON), notify (bool), last_viewed_at, created_at |
| `application` | id, job_id (nullable, idx), status (idx), applied_at, method, resume_version, cover_letter, cover_letter_version, referral_contact, contact_name, contact_email, salary_expectation, next_action, next_action_due (idx), notes, tags (JSON), snapshot (JSON: title, company, location, url, salary, description_text, description_html, score_at_apply, best_posted_at_at_apply, discovery_source), created_at, updated_at |
| `document` | id, kind (resume/cover_letter), name, name_key, UNIQUE(kind, name_key), filename, size, content (the file, ≤ 5 MB), created_at; applications refer to it by name (D-116) |
| `application_event` | id, application_id (idx), from_status, to_status, at, note |
| `source_run` | id, source, target, started_at, finished_at, status, fetched, new, updated, closed, error, http_calls |
| `source_budget` | source, period (day/month), period_start, calls_used |
| `setting` | key, value (JSON) |

Migrations: Alembic. A fresh DB is created by `alembic upgrade head`, and every migration must be reversible or explicitly documented as irreversible.

---

## 8. UI specification (server-rendered, HTMX)

Navigation: **Search · Triage · Saved searches · Tracker · Companies · Insights · Sources · Settings**. There's a persistent "Refresh" button with a status dot (green ok / amber partial / red failed / spinner running).

- **Search:** collapsible filter sidebar (FR-602), sticky query bar, results list (FR-603), sort dropdown, pagination, empty state ("No jobs match. Try widening *Posted within*, or turn on more sources"). Above 1024 px: sidebar and results side by side. Below: filters go in a drawer.
- **Job detail:** FR-701. Opens as its own page or in a right-hand panel (HTMX swap) from Search.
- **Triage:** FR-605.
- **Tracker:** Kanban / Table toggle, "Due today" strip, filters (status, method, tag, date range), application drawer (fields, event history, snapshot viewer).
- **Companies:** Watched / Discovered / Ignored tabs, "Add company" (URL → detect → confirm).
- **Insights:** FR-1001–1004 as simple tables with inline SVG bar charts (no chart library is required).
- **Sources, Settings:** FR-1101–1103.
- **Visual language:** calm and readable. Score buckets use color **plus** a text label (never color alone). Dark mode follows the system.

---

## 9. Non-functional requirements

### Performance
- **NFR-PRF-1 (MUST)** On a synthetic DB of **50,000 jobs** (`scripts/gen_synthetic.py`), `GET /api/jobs` with a text query plus 4 filters has **p95 ≤ 300 ms** over 200 randomized queries on the CI runner. A Search page full render has p95 ≤ 600 ms.
- **NFR-PRF-2 (MUST)** Refresh concurrency: with a mocked transport adding 300 ms latency per request, refreshing **200 watched single-request ATS boards** finishes in **≤ 60 s** while honoring the per-host limits in NFR-POL-1.
- **NFR-PRF-3 (SHOULD)** App cold start ≤ 3 s; resident memory ≤ 400 MB with 50k jobs.

### Reliability
- **NFR-REL-1 (MUST)** Each source batch is written in a single transaction. A crash mid-refresh leaves the DB consistent.
- **NFR-REL-2 (MUST)** SQLite WAL mode; busy timeout 5 s; the scheduler and web requests share an engine safely.
- **NFR-REL-3 (MUST)** Migrations are tested from an empty DB and from the previous release's schema (once one exists).

### Politeness and compliance
- **NFR-POL-1 (MUST)** Per-host concurrency ≤ 2. Minimum spacing per host: 250 ms for documented public APIs, 1 s for undocumented endpoints (Workday CXS) and feeds/pages. Scraper plugin limits are in §11.
- **NFR-POL-2 (MUST)** Retries: up to 3 attempts with exponential backoff and jitter (1 s, 2 s, 4 s) on 429/5xx/timeouts. Honor `Retry-After` up to 10 min. Beyond that, set a cooldown (`rate_limited`) and move on. An answer that only lets web browsers in (a bot check) is never retried or got round: `refused`, 24 h of rest (D-121).
- **NFR-POL-3 (MUST)** User-Agent: `EmploymentMaxxing/<version> (personal job search; +contact:<email if set>)`. USAJOBS requires its own `User-Agent` email header (see SOURCES).
- **NFR-POL-4 (MUST)** Attribution: every posting shows its source name and links back to the original listing. This is required by Remotive, Himalayas, RemoteOK and WWR.
- **NFR-POL-5 (MUST)** Use is personal and local. EmploymentMaxxing never republishes or redistributes job data. There's no public endpoint and no export of other sites' listings to third-party services.

### Security (local app, still hardened)
- **NFR-SEC-1 (MUST)** Bind to `127.0.0.1` by default. Binding anything else requires `--host` plus an explicit `--i-understand-this-exposes-my-data` flag and shows a warning banner.
- **NFR-SEC-2 (MUST)** All third-party HTML is sanitized (FR-406). The Content-Security-Policy is `default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'`, with **no inline scripts**.
- **NFR-SEC-3 (MUST)** CSRF protection for every state-changing request. Require the `HX-Request` header or a per-session CSRF token, **and** an `Origin`/`Referer` matching the app origin. Cookies are `SameSite=Strict; HttpOnly`.
- **NFR-SEC-4 (MUST)** Defend against DNS rebinding: reject requests whose `Host` isn't `127.0.0.1:<port>` or `localhost:<port>`, unless configured otherwise.
- **NFR-SEC-5 (MUST)** SSRF guard on every user-supplied URL (company detect, liveness checks): `http`/`https` only, resolve DNS, block loopback, private, link-local, multicast and reserved ranges (IPv4 and IPv6), re-check after every redirect (max 5), 10 s timeout, 5 MB response cap.
- **NFR-SEC-6 (MUST)** Secrets never appear in logs, the DB, exports, error pages or fixtures. Tests assert this with a log-scrubbing check, and fixture recording strips query params and headers named like `key|token|secret|auth|app_id`.
- **NFR-SEC-7 (MUST)** Pinned dependencies (`uv.lock`). `pip-audit` (or `uv` equivalent) runs in CI with no known high or critical vulnerabilities. No `eval`/`exec`/`pickle` on fetched data. YAML is loaded with `safe_load` only.

### Privacy
- **NFR-PRV-1 (MUST)** No telemetry or analytics. The only outbound network calls are to enabled sources, SMTP if configured, and liveness checks.
- **NFR-PRV-2 (MUST)** "Delete all data" removes the DB, logs, backups (with confirmation) and secrets.

### Portability and install
- **NFR-PRT-1 (MUST)** Works on Windows 10/11, macOS 13+ and Ubuntu 22.04+. CI runs the test suite on all three.
- **NFR-PRT-2 (MUST)** **Launchers** in `scripts/`: `start.bat`/`start.ps1` (Windows), `start.command` (macOS, double-clickable), `start.sh` (Linux). Each launcher: checks for `uv`. If `uv` is missing, it **prints the official install command and asks y/N before running it** (it never pipes to a shell silently). Then it runs `uv run employmentmaxxing serve --open`, which opens the browser automatically. The launcher must be re-runnable (idempotent).
- **NFR-PRT-3 (SHOULD)** `Dockerfile` + `compose.yaml` that mount the data dir and publish only to 127.0.0.1.
- **NFR-PRT-4 (COULD)** PyInstaller one-file builds via a GitHub Actions release workflow.

### Accessibility and UX
- **NFR-A11Y-1 (MUST)** Every interactive control has a label. Focus is visible. Everything works by keyboard, including moving tracker cards between statuses. Color is never the only signal. An automated axe-core scan (Playwright) of Search, Job detail, Tracker and Settings reports **0 serious or critical** violations.
- **NFR-UX-1 (MUST)** All times render in the user's time zone, as relative text with the absolute time on hover.
- **NFR-UX-2 (MUST)** Every page has a useful empty state, and every error shows a plain-language message plus a "details" expander.

### Maintainability and observability
- **NFR-MNT-1 (MUST)** `ruff check` + `ruff format --check` clean; `mypy --strict src/` clean (or pyright strict, chosen once and recorded in DECISIONS).
- **NFR-MNT-2 (MUST)** Coverage ≥ **85%** lines overall, and ≥ **95%** for `normalize/`, `match/`, `scoring/`, `search/query_parser.py` and `ingest/liveness.py`.
- **NFR-MNT-3 (MUST)** A short "Adding a connector" section in README covers the module, fixture, registry, docs row and tests.
- **NFR-OBS-1 (MUST)** Structured logs (JSON lines) go to `<data_dir>/logs/`, rotating at 5 MB × 5. `source_run` history covers 90 days. `employmentmaxxing doctor` exists.

---

## 10. Role profiles

`config/role_profiles.example.yaml` holds the schema and four starter profiles: **Copywriting & Content**, **Marketing & Advertising**, **Security Engineering & Automation**, and **Security Data & ML**. The wizard copies the selected profiles into the data dir, where the user edits them.

Profile semantics (MUST):
- A job matches a profile when its normalized title contains at least one `title_any` term (whole-word/phrase) **and** no `title_exclude` term, **and** its location, remote type and employment type pass, **and** its seniority is not in `seniority_exclude`, **and** `min_years_required` ≤ `max_years_required` (unknown passes), **and** no `keywords_exclude` term is in the description.
- `keywords_any` **boosts** `relevance` sort (FTS bm25 weight) but never filters.
- `sources.*` fields only shape **what gets fetched** (FR-205). They don't filter results.

---

## 11. Scraper plugin (LinkedIn/Indeed) policy (MUST)

- Installed as an optional extra: `uv sync --extra scrapers` (pins `python-jobspy`). The app runs and passes every non-plugin test without it.
- It is **off by default**. Enabling it shows this notice, which the user must acknowledge:
  > *"This optional plugin reads public, logged-out job listings from LinkedIn, Indeed and similar sites. Those sites' terms prohibit automated access, and they may block your IP address temporarily. EmploymentMaxxing never uses your accounts or passwords. Use it sparingly, for personal job searching only. You can turn it off at any time."*
- **Hard rules** (enforced in code and covered by tests):
  1. **Never** pass credentials, cookies or session tokens, and offer no UI or config for them.
  2. **No proxy configuration** in v1.
  3. `results_wanted` ≤ **50** per site per query.
  4. Per site, at most **1 run per 6 h** (configurable, never below 1 h).
  5. On HTTP 429 or a block page, stop that site and **cool down 24 h**.
  6. A daily cap of **200 results** per site.
  7. `linkedin_fetch_description` is **off** by default (it multiplies requests).
- Prefer `hours_old` to restrict recency. Respect JobSpy's documented parameter conflicts (Indeed can't combine `hours_old` with `job_type`/`is_remote`/`easy_apply`; LinkedIn can't combine `hours_old` with `easy_apply`). The adapter picks a valid combination and filters the rest locally.
- Every scraped posting's direct or apply URL goes through ATS detection (FR-303), so **a LinkedIn listing gets verified (or contradicted) against the employer's own board.** This is the plugin's main value.
- The adapter isolates JobSpy behind `connectors/plugins/jobspy_adapter.py`. If a JobSpy version change breaks it, only that connector fails (FR-202), with a clear error on the Sources page.

---

## 12. Build plan (milestones)

Build in this order. Each milestone has a **gate** in `docs/ACCEPTANCE.md` §4 that must pass before starting the next one. Track progress in `PROGRESS.md`.

| M | Scope |
|---|---|
| **M0** | Repo skeleton, tooling, CI matrix, config/data dir, DB + migrations, `serve` with health page, `doctor`, launchers (basic) |
| **M1** | Connector framework, HTTP client (rate limit, retry, budgets), Greenhouse + Lever + Ashby, normalization (titles, locations, dates, salary, type, seniority, HTML), dedupe v1, idempotent ingest, fixtures |
| **M2** | Search UI + JSON API, FTS5, query language, all FR-602 filters, result cards, job detail, user job states, demo mode |
| **M3** | SmartRecruiters, Workable, Workday CXS, JSON-LD connector, ATS detection, add-company flow, watchlist, discovery, targeted verification fetch |
| **M4** | Adzuna, USAJOBS, Remotive, Himalayas, Jobicy, (RemoteOK), WWR RSS, ProBlogger RSS; query generation from profiles; budgets UI; role-profile editor and wizard |
| **M5** | Liveness (ATS / non-ATS / saved-URL checks), reposts, date-refresh detection, disclosure detector, Real Job Score + breakdown UI, nightly rescore |
| **M6** | Tracker (statuses, snapshots, kanban + table, keyboard moves, reminders, ghost suggestion, CSV import/export), Insights |
| **M7** | Scraper plugin with policy enforcement, saved searches + triage mode, scheduler, email digest |
| **M8** | Hardening: security NFRs verified, a11y scan, performance tests, packaging (launchers final, Docker), README for non-technical users, live source check, final DoD |

---

## 13. Out of scope for v1 / future ideas
**Out of scope:** AI resume or cover-letter generation · form autofill or browser extension · automatic applying · hosted or multi-user mode · mobile app · LinkedIn login, cookies, proxies, CAPTCHA solving · scraping any site beyond the opt-in plugin · predicted salaries · geocoded radius search · company reviews/ratings.

**Future ideas (not to build now):** a "Real job?" browser extension overlay for LinkedIn pages; layoff / WARN-notice signals as a hiring-freeze risk factor; résumé keyword-match scoring; more ATS connectors (iCIMS, Jobvite, BambooHR, Recruitee, Teamtailor, Rippling); shared company watchlists between friends via a small file exchange (FR-105 is the first step).

---

## Appendix A: Background research (as of 2026-12-09)
- In an Oct 2026 ResumeBuilder survey of 1,000+ recent US job seekers, 86% reported running into a suspected ghost job. About a third said they now check when a role was originally posted or confirm it on the employer's own careers site. Those two behaviors are what FR-408 and FR-503 automate. Source: <https://www.resumebuilder.com/ghost-jobs/>
- Clarify Capital's analysis of 175k+ US listings estimated about 1 in 7 postings are ghost jobs (reported Nov 2026): <https://gcn.com/?p=23472>
- Kickresume's study of 96,902 Indeed ads found about a third were more than 30 days old: <https://www.kickresume.com/en/press/ghost-jobs-study/>
- New York's S8877 ("ghost jobs" disclosure bill) passed both chambers in June 2026 and was still pending the governor's signature in late 2026 reporting. It would require postings to state whether they are for a current vacancy and when the employer intends to fill them: <https://www.polsinelli.com/labor-employment-health-care/polsinelli-at-work-blog/new-york-requires-hiring-notices-to-address-ghost-jobs> · <https://phillipslytle.com/new-york-states-post-election-employment-law-agenda/>
- Prior art: HiringCafe aggregates directly from company career pages and filters ghost listings, which validates the ATS-first approach: <https://simplify.jobs/c/HiringCafe>
- Connector references are in `docs/SOURCES.md`.
