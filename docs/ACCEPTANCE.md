# EmploymentMaxxing: Acceptance Criteria, Test Plan, Definition of Done

This document defines **when EmploymentMaxxing is done** and **what "tests pass" means**. It is binding on the coding agent. A milestone or the product counts as complete only when every gate item below is green **and** evidence is recorded in `PROGRESS.md`. Saying "it should work" or "tests were written" is not evidence.

---

## 1. Quality gates (apply to every milestone from M0 on)

The single command `uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone <N>` (see the `milestone-gate` skill) must exit **0**. It runs:

| # | Check | Pass condition |
|---|---|---|
| Q1 | `uv run ruff check .` | 0 errors |
| Q2 | `uv run ruff format --check .` | no files would change |
| Q3 | `uv run mypy --strict src/` (or pyright strict, per DECISIONS) | 0 errors |
| Q4 | `uv run pytest -m "not e2e and not live and not perf" --cov=employmentmaxxing --cov-report=json` | 0 failures, 0 errors, **no unexpected skips** (every skip carries a reason that names a later milestone) |
| Q5 | Coverage | ≥ 85% overall (from M1 on), counting lines and branches (D-103). ≥ 95% for `normalize/`, `match/`, `scoring/`, `search/query_parser.py` and `ingest/liveness.py` once those exist |
| Q6 | Network isolation | unit and integration tests run with `pytest-socket` (`--disable-socket --allow-unix-socket`); any real network call fails the test |
| Q7 | Fixture hygiene | `scrub_check.py` finds no secrets or PII patterns in `tests/fixtures/` |
| Q8 | Dependency audit | `pip-audit` (or equivalent): no known high or critical vulnerabilities |
| Q9 | Migrations | `alembic upgrade head` on an empty DB succeeds; `alembic check` reports no model/migration drift |
| Q10 | E2E (from M2 on) | `uv run pytest -m e2e` (Playwright, headless Chromium) all pass |
| Q11 | Perf (from M8, or earlier if cheap) | `uv run pytest -m perf` meets NFR-PRF-1/2 |

CI runs Q1–Q10 with Python 3.12 on **ubuntu-latest, windows-latest and macos-latest** for every pull request, and on Linux and Windows for each push to `main` (D-104; the repository is public, so the standard runners are free). Before each merge the full gate (Q1–Q11) also runs on the reference Windows machine; when CI can't run, Q1–Q9 run on Linux there through WSL (D-102). The final gate needs all three green.

## 2. Test layers and conventions

| Layer | Location | What it covers | Network |
|---|---|---|---|
| Unit | `tests/unit/` | pure functions: normalizers, parsers, scoring, query parser, dedupe, date logic, salary, detectors | none |
| Contract | `tests/integration/connectors/` | each connector against **recorded fixtures**: parse, normalize, pagination, error paths | none (respx/httpx MockTransport) |
| Integration | `tests/integration/` | orchestrator + DB + scoring + liveness across multiple refreshes using a **frozen clock** | none |
| Web | `tests/integration/web/` | FastAPI TestClient: routes, filters, HTMX partials, CSRF/Host/CSP headers | none |
| E2E | `tests/e2e/` | Playwright: real browser against `employmentmaxxing serve` on a temp data dir loaded with demo data | localhost only |
| Perf | `tests/perf/` | synthetic 50k DB; refresh concurrency with mocked latency | none |
| Live | `tests/live/` | opt-in (`-m live`): one real call per enabled connector | real; **never in CI gate** |

Conventions:
- **Frozen time everywhere.** Inject a clock (`time-machine` or a custom `Clock`); never call `datetime.now()` directly in `src/` outside the clock module.
- **Fixtures** are recorded with the `record-test-fixture` skill and stored as `tests/fixtures/<source>/<case>.json` with a `_meta` block (URL template, recorded_at, scrubbed=true). Synthetic fixtures use the fictional companies `acme`, `globex`, `initech`, `umbrella`.
- **Test IDs.** Each acceptance test below maps to at least one test function whose name or docstring includes the ID (e.g. `def test_AT_DATE_03_workday_30_plus(...)`). The gate script fails if any `AT-` ID in this file has no matching test (checked by grep).

## 3. Acceptance tests (Given / When / Then)

### 3.1 Platform and setup (M0, M8)
- **AT-PLAT-01** Given a clean checkout, when `uv sync && uv run employmentmaxxing doctor` runs, then it exits 0 and reports Python, data dir, DB migration state, FTS5 availability and source config status.
- **AT-PLAT-02** `employmentmaxxing serve` binds `127.0.0.1:8765` by default. `GET /api/health` → 200 `{"status":"ok"}`.
- **AT-PLAT-03** `--host 0.0.0.0` without `--i-understand-this-exposes-my-data` → the process exits non-zero with an explanatory message.
- **AT-PLAT-04** `--data-dir <tmp>` isolates all state. Two instances with different data dirs and ports don't interfere.
- **AT-PLAT-05** Each launcher script (`start.sh`, `start.command`, `start.ps1`/`start.bat`) is syntax-checked in CI (`bash -n`, PowerShell parse) and, on its native OS runner, starts the server and gets a 200 from `/api/health` within 120 s (with `uv` preinstalled). The "uv missing" path prompts and defaults to **No** (simulated with no TTY → exits with instructions).

### 3.2 Connectors (M1, M3, M4, M7)
For **each** connector (`greenhouse, lever, ashby, smartrecruiters, workable, workday, jsonld, adzuna, usajobs, remotive, himalayas, jobicy, remoteok*, wwr, problogger, superpath, hackernews, jobspy`), using recorded fixtures (*COULD sources only if built):
- **AT-SRC-01** Parsing a fixture yields the expected count of `NormalizedPosting`s with title, company, URL, location list, employment type, salary fields (or null) and `posted_claim`/`best_posted_at` + `posted_confidence` per SOURCES.md.
- **AT-SRC-02** Re-ingesting the same fixture produces 0 new jobs, 0 updated jobs and an unchanged `content_hash` (FR-203).
- **AT-SRC-03** HTTP 500 → retried up to 3 times with backoff (mocked sleep). Then the run is `failed` for that target, and the other targets/sources still complete (FR-202). The same goes for any answer nobody planned for, such as HTTP 200 with a web page or damaged compression (P-057).
- **AT-SRC-04** HTTP 429 with `Retry-After: 30` → waits 30 s (mocked) and retries. `Retry-After: 3600` → no wait; the source is marked `rate_limited` with a cooldown, and the next refresh within the cooldown skips it.
- **AT-SRC-05** Pagination: Workday (offset), SmartRecruiters (offset/totalFound) and Himalayas (offset) fetch every page in the fixture set and stop correctly. Date-sorted sources stop early once a page is entirely older than the window (FR-206).
- **AT-SRC-06** Lever: the global host returns 404 and the EU host returns a list → succeeds and stores `region=eu`.
- **AT-SRC-07** Greenhouse `content` entity-escaped HTML → description is unescaped and sanitized (no `<script>`, no `on*` attributes, no `javascript:` URLs).
- **AT-SRC-08** Budgets: an Adzuna budget of 3 calls/day → the 4th call is not made; the run is `skipped: budget`; the Sources page shows 0 remaining.
- **AT-SRC-09** USAJOBS requests include the `Host`, `User-Agent` (email) and `Authorization-Key` headers. The key never appears in logs (log capture asserted).
- **AT-SRC-10** WWR title `"Acme Inc: Senior Copywriter"` → company `Acme Inc`, title `Senior Copywriter`. A title with no colon → company `Unknown (We Work Remotely)`.
- **AT-SRC-11** RemoteOK (if built): element 0 (the legal notice) is skipped.
- **AT-SRC-12** Attribution: every posting from Remotive, Himalayas, RemoteOK and WWR renders its source name and a link back on the card and the detail page (web test).
- **AT-SRC-13** Remotive call cap: a 5th call in one day is refused by policy.

### 3.3 Detection, discovery, companies (M3)
- **AT-DET-01** URL table test: at least 3 URL variants for each of Greenhouse, Lever (global + EU), Ashby, SmartRecruiters, Workable and Workday (`wdN` host with and without locale, and the `myworkdaysite` form) resolve to the right `ats_type` and slug/tenant/site.
- **AT-DET-02** A careers page fixture with an embedded Greenhouse iframe → greenhouse/`acme`. A page with only JSON-LD `JobPosting` → `jsonld`. A page with `*.icims.com` → `unsupported:icims`. A plain page → `unknown`.
- **AT-DET-03** `add-company` confirms with one API call and stores the job count. A 404 slug → a friendly error and nothing saved.
- **AT-DET-04** (phase 2, D-117) A company's home page without a board → its own careers links are followed, a page or two deep, to the board; the result says which page it was found on. At most four careers pages and one job page are opened, never another company's site or a private address.
- **AT-DISC-01** A JobSpy/Adzuna posting whose direct URL is `https://boards.greenhouse.io/globex/jobs/42` creates company `globex` (`discovered_via=jobspy`, `watched=true`), triggers a board fetch in the same refresh, and, when job 42 is in that board fixture, ends up as **one** job with 2 postings and `verified=true`.
- **AT-DISC-02** `max_watched_companies=2` → a 3rd discovered company is created with `watched=false` and is listed under Discovered.
- **AT-DISC-03** An ignored company is never auto-watched again.

### 3.4 Normalization (M1)
Table-driven unit tests with **≥ 15 cases each**:
- **AT-NORM-01 Titles:** e.g. `"Sr. Copywriter - Remote (US)"` → `senior copywriter`; `"Content Writer II [REQ-1234]"` → `content writer ii`; `"Security Engineer, Detection & Response"` → `security engineer detection and response`; `"Software Engineer, Distributed Systems"` keeps every word (D-112).
- **AT-NORM-02 Seniority:** "Associate Copywriter" → entry; "Copywriter" → mid; "Senior Copywriter" → senior; "Head of Content" → lead_plus; "Marketing Intern" → intern. **Years required:** "3+ years of experience" → 3; "two to four years" → 2; "minimum of five years" → 5; no mention → null; "at least 18 years of age" and "25+ years in business" → null.
- **AT-NORM-03 Locations:** "Remote - US" → remote/us; "New York, NY or Remote" → [NYC onsite, remote/unknown-scope]; "Hybrid - Boston, MA" → hybrid Boston/MA; "Anywhere" → remote/worldwide; "Brooklyn, NY" matches metro NYC; "Portland, OR" → Portland/OR; a source's "Berlin, BE, DE" → Berlin/Germany, not Delaware (D-113).
- **AT-NORM-04 Salary:** "$60,000 – $75,000" → 60000/75000/year/parsed; "$28-$32/hr" → annualized 58240/66560; "$90k" → 90000/90000; Adzuna predicted → `predicted` (not disclosed); "competitive salary" → null; "$20,000 signing bonus. Pay range: $130,000 - $150,000." → 130000/150000; "$250,000 budgets" → null (D-113).
- **AT-NORM-05 Employment type:** structured and keyword mappings, including "Freelance" and "1099 contract"; a description that only mentions interns or freelancers → unknown.
- **AT-NORM-06 HTML sanitize:** an XSS payload corpus (script, img onerror, svg onload, `javascript:` href, style tag, iframe) is fully neutralized. Allowed tags survive.

### 3.5 Dedupe, dates, reposts, liveness (M1, M5)
- **AT-DEDUP-01** ATS URL match merges a scraper posting into the ATS job (see AT-DISC-01).
- **AT-DEDUP-02** Fuzzy: "Sr. Copywriter" vs "Senior Copywriter" (same company, both remote) → merged. "Copywriter" vs "Copy Editor" → **not** merged. Same title, different companies → **not** merged. Same company and title, NYC vs Chicago onsite → **not** merged. "Security Engineer" vs "Senior Security Engineer", and two ids on one board whose text differs → **not** merged (D-112).
- **AT-DEDUP-03** Canonical fields come from the highest tier (ATS beats scraper) regardless of ingest order.
- **AT-DATE-01** Priority: when an ATS `first_published` and a scraper `date_posted` both exist, `best_posted_at` = the ATS date with `exact` confidence.
- **AT-DATE-02** Earliest-credible rule: LinkedIn claims 1 day ago, but the job was first seen 23 days ago → `best_posted_at` = 23 days ago and `date_refreshed=true`. The card shows both.
- **AT-DATE-03** Workday: "Posted Today" → today/approx; "Posted Yesterday" → −1 d; "Posted 5 Days Ago" → −5 d; "Posted 30+ Days Ago" → −31 d/lower_bound.
- **AT-DATE-04** Unknown date → `first_seen_at` with `lower_bound`.
- **AT-REPOST-01** Job A (ATS id 100) closes. 10 days later, id 200 appears with the same company, title and location → attached to job A, `repost_count=1`, status `open`, a `reposted` event is written, and `best_posted_at` stays A's original date. Several ids in one read, or a later id with other text beside the first (its own job since D-112), aren't reposts (D-111).
- **AT-LIVE-01** An ATS job missing from **one** successful fetch → still `open` (`missing_count=1`). Missing from two → `closed`. A failed fetch in between does **not** count as a miss.
- **AT-LIVE-02** Non-ATS postings not seen for 10 days → `stale`; `validThrough` in the past → `closed`; a bare date counts to the end of that day, and a later date opens the job again (D-111).
- **AT-LIVE-03** The saved-job URL check marks a job `closed` on 404, on 410, on a redirect to the site root, and on the phrase "no longer accepting applications" where a visitor can read it. It skips linkedin.com. It never checks more than once per day per job.

### 3.6 Scoring (M5)
- **AT-SCORE-01** All 10 worked examples in `docs/SCORING.md` §5 reproduce the exact score **and** the exact set of fired signal IDs.
- **AT-SCORE-02** Disclosure detector: ≥ 8 positive and ≥ 8 negative text cases. Includes upper/lower case, line breaks inside the phrase, and fill-by dates in 3 date formats.
- **AT-SCORE-03** A weight override in `<data_dir>/scoring.yaml` changes the score after `employmentmaxxing rescore`. An invalid override → defaults are used and the settings banner shows.
- **AT-SCORE-04** The nightly rescore moves a job from F2 to F3 as it ages (frozen clock advanced 3 days) and writes a `score_changed` event only when Δ ≥ 10.
- **AT-SCORE-05** Breakdown rendering: the card tooltip shows the top 3 signals by |points|, and the detail page shows all of them with evidence.

### 3.7 Search and filters (M2)
Use a **deterministic seed dataset** (`tests/fixtures/seed/search_seed.json`, ≥ 120 jobs) with known expected result IDs:
- **AT-SEARCH-01** `posted_within=7d` returns exactly the seed jobs with `best_posted_at ≥ now−7d`. With `include_estimated_dates=false`, it returns only the `exact` ones.
- **AT-SEARCH-02** `posted_from`/`posted_to` are inclusive on both ends, interpreted in the user's time zone.
- **AT-SEARCH-03** Query language: `copywriter OR "content writer" -senior`, `title:copywriter company:acme`, `copywrit*` and `desc:"brand voice"` each return the expected ID sets. Malformed input (`"unclosed`, `OR OR`, `-`, `title:`) never errors and returns plain-term results plus a hint.
- **AT-SEARCH-04** `title_exclude=senior,lead` is whole-word: it excludes "Senior Copywriter" and "Lead Writer" but not "Seniority Analyst" (seeded) or "Misleading Title Writer".
- **AT-SEARCH-05** Remote/hybrid/onsite and `remote_scope=us` filters behave correctly on multi-location jobs (a job matches if **any** of its locations matches).
- **AT-SEARCH-06** `salary_min=60000` with `include_unknown_salary=false` excludes nulls and predicted salaries below the threshold. With `true`, nulls are included.
- **AT-SEARCH-07** `verified_only`, `min_score`, `sources`, `employment_type`, `seniority`, `max_years_required`, `hide_staffing`, `status` and `hide` each work in isolation and in a 4-filter combination.
- **AT-SEARCH-08** `profile=copywriting-content` applies the profile semantics (SPEC §10) and returns the expected IDs.
- **AT-SEARCH-09** Sorts: `newest` (best_posted_at desc, then score desc), `score`, `relevance` (bm25; the job with the term in its title ranks above one with it only in the description), `salary` (annual max desc, nulls last).
- **AT-SEARCH-10** The URL round-trips: loading a results URL reproduces the identical filter UI state and results.
- **AT-SEARCH-11** Dismissed jobs are hidden by default and visible with `hide=` (empty).

### 3.8 Tracker and insights (M6)
- **AT-TRACK-01** Save → Applied: an application is created with a snapshot. `applied_at` = now (frozen). Events are `saved→applied`. A "Follow up" is due in 7 days.
- **AT-TRACK-02** The snapshot survives: after the posting closes and its job row's description changes, the application still shows the original description and a "Posting closed" badge. The status is unchanged.
- **AT-TRACK-03** Every status transition writes exactly one event. Any-to-any transitions are allowed.
- **AT-TRACK-04** After 21 days in `applied` with no events, a ghost **suggestion** appears and the status is unchanged. Accepting the suggestion sets `ghosted`.
- **AT-TRACK-05** A manual application with a URL that matches an existing job links to it. With an unknown URL, the application stands alone.
- **AT-TRACK-06** CSV export → import into an empty DB is identical for all fields (including notes with commas, quotes, newlines and unicode). Import with a custom column mapping works, and invalid rows are reported (not silently dropped).
- **AT-TRACK-07** Kanban: dragging a card changes its status (E2E). The keyboard/menu alternative changes it too (E2E, keyboard only).
- **AT-INS-01** On a seeded tracker dataset, response rates by source, method, score bucket and posting-age bucket match hand-computed expected values. Cells with n<5 are greyed out.

### 3.9 Saved searches, triage, notifications, scheduler (M7)
- **AT-SAVED-01** A saved search shows the correct "new since last viewed" count. Viewing it resets the count.
- **AT-TRIAGE-01** Keyboard `j/k/s/d/o/a` act as specified, and the state persists (E2E).
- **AT-SCHED-01** The scheduler fires on interval (frozen clock), skips if a run is in progress, and computes the next run from the last finished run after a restart. After a refresh that stopped early it waits 15 minutes (P-057).
- **AT-DIGEST-01** The digest renders the expected new jobs (≥ min score) and due follow-ups. Nothing is sent when empty. SMTP is mocked; the password never appears in logs.
- **AT-ALERT-01** (phase 2, D-118) An alert holds the Strong matches (75+) of notify-enabled searches that were first seen in the last day and not opened, saved, dismissed or sent before. Each job is sent once.
- **AT-ALERT-02** At most `alerts_per_day` alerts per local day; jobs that miss out go with the next one. One attempt per finished refresh, also after a failure.

### 3.10 Scraper plugin policy (M7)
- **AT-JSPY-01** Without the `scrapers` extra installed, the app starts, the plugin card says "not installed", and every other test passes.
- **AT-JSPY-02** The plugin is disabled until the user acknowledges the notice. The acknowledgment is stored with a timestamp.
- **AT-JSPY-03** The adapter call never includes credential, cookie or proxy parameters (asserted on the mocked `scrape_jobs` kwargs), and the codebase has no config keys for them (grep test).
- **AT-JSPY-04** `results_wanted` is clamped to ≤ 50. A second run on the same site within 6 h is skipped. The minimum interval setting can't go below 1 h.
- **AT-JSPY-05** A mocked 429/block → the site cools down for 24 h, and other sites/sources continue.
- **AT-JSPY-06** Indeed/LinkedIn parameter conflicts: the adapter never sends an invalid combination (property test over random filter combos).

### 3.11 Security and privacy (all milestones; verified at M8)
- **AT-SEC-01** CSP header present on all HTML responses, exactly as in NFR-SEC-2. **No inline `<script>` and no `on*=` handler attributes** in any rendered template (template lint test + E2E console has no CSP violations).
- **AT-SEC-02** A POST without `HX-Request`/CSRF token, or with a foreign `Origin`, → 403. A same-origin HTMX POST → 2xx.
- **AT-SEC-03** A request with `Host: evil.example` → 400/421 (DNS-rebinding guard).
- **AT-SEC-04** SSRF guard blocks: `http://127.0.0.1`, `http://localhost`, `http://[::1]`, `http://10.0.0.5`, `http://172.16.0.1`, `http://192.168.1.1`, `http://169.254.169.254`, `http://0.0.0.0`, `file:///etc/passwd`, `gopher://`, a DNS name resolving to a private IP (mocked resolver), and a public URL that **redirects** to a private IP. It allows a public IP. The address is checked again when the connection is made, so a name that answers differently the second time gets nowhere, and a source only ever contacts its own hosts (D-119).
- **AT-SEC-05** Secrets (API keys, SMTP password) never appear in logs, the DB, exports, error pages or fixtures (seeded canary secret + scan).
- **AT-SEC-06** Notes and descriptions render sanitized (XSS corpus from AT-NORM-06 via the UI).
- **AT-SEC-07** YAML is loaded only via `safe_load` (grep test). No `pickle`/`eval`/`exec` in `src/` (grep test).
- **AT-PRIV-01** With the network fully mocked, a full refresh contacts **only** hosts of enabled sources (an allowlist assertion on the mock transport).
- **AT-PRIV-02** "Delete all data" removes the DB, logs, backups and `.env` after typed confirmation.

### 3.12 Accessibility and UX (M8)
- **AT-A11Y-01** axe-core (via Playwright) on Search, Job detail, Tracker (kanban + table), Companies and Settings: **0 serious/critical** violations.
- **AT-A11Y-02** A keyboard-only E2E covers: run a search, open a job, save it, move it to Applied and set a reminder, without using a mouse.
- **AT-UX-01** Empty states appear for: no sources enabled, no results, no applications, no companies.

### 3.13 Performance (M8)
- **AT-PERF-01** NFR-PRF-1 on a 50k synthetic DB: API p95 ≤ 300 ms (200 randomized queries); Search page render p95 ≤ 600 ms.
- **AT-PERF-02** NFR-PRF-2: 200 mocked boards with 300 ms latency, per-host ≤ 2 → finishes in ≤ 60 s, and per-host concurrency is never exceeded (instrumented transport).

### 3.14 End-to-end journeys (Playwright, M2 onward as features land)
- **E2E-01 First run (non-technical persona):** open app → wizard → pick "Copywriting & Content" → set location "Remote (US)" → leave the scraper off → "Load sample data" → Search shows ≥ 20 results with posted badges and score chips.
- **E2E-02 Date-first search:** set Posted within 3 days + Remote + min score 55 → every visible card shows age ≤ 3 d and score ≥ 55. Opening one shows the breakdown.
- **E2E-03 Triage to tracker:** save 2 jobs, dismiss 1 (reason "too senior"), mark 1 applied → Tracker shows 1 Saved and 1 Applied, with a follow-up due date.
- **E2E-04 Add company:** paste a Greenhouse URL (mocked API) → detect → confirm → watched list shows it with its job count.
- **E2E-05 Sources health:** a mocked failing source shows red status and an expandable error. "Run now" retries.

### 3.15 Claude board finder (phase 2, D-094; design in `docs/BOARD_FINDER.md`)
All with a scripted model client and mocked transports: no test calls the Anthropic API.
- **AT-AGENT-01** Off by default: with the finder off, or on without a saved key, the add-company result offers no button, the start endpoint refuses, and no request reaches the Anthropic API.
- **AT-AGENT-02** `open_page` opens only the start address or a link that appeared on a page opened in the same run (exact match, fragment ignored); any other address, including one written only in page text, is refused without a request. At most 4 pages per run.
- **AT-AGENT-03** Every page fetch goes through the SSRF guard: a private or local address, a redirect to one, and a non-http scheme are refused (AT-SEC-04's cases through the tool).
- **AT-AGENT-04** `check_board_link` accepts only a link the board parser recognises as a supported job board, never requests the address itself (only the connector's API host), refuses repeats, and allows at most 6 checks per run.
- **AT-AGENT-05** The run reports a board only when `check_board_link` confirmed it in that run; a board the model only names is ignored and the run says so. Nothing is saved until the user clicks Watch; a confirmed board whose link never appeared on the company's pages is labelled as guessed.
- **AT-AGENT-06** Prompt injection: a page that tells the model to open another site, check another company's board or report a result can't widen what the tools allow (a scripted model that obeys it gets refusals, makes no extra requests and produces no unverified result).
- **AT-AGENT-07** Spending: each call is priced from its reported usage (input, output, cache writes and reads, and each fallback attempt at its own model's rate; an unknown model at the highest rate). A run stops before a call whose worst case would cross the per-run or monthly cap, after 8 model calls at most, and records spend after every call, so a run that fails midway still counts.
- **AT-AGENT-08** The API key is stored only in `.env`, sent only in the `Authorization` header of requests to `https://api.anthropic.com` (an `ANTHROPIC_BASE_URL` or another `ANTHROPIC_API_KEY` in the environment changes neither), and never appears in logs, the database, page responses or error pages (seeded canary key).
- **AT-AGENT-09** Model output is untrusted: the evidence text is length-limited and rendered escaped; a refusal, a cut-off answer, malformed JSON and API errors each end the run with a plain message and no board.
- **AT-AGENT-10** One run at a time; runs start only from a user's POST (which needs the CSRF and Origin checks), never from the scheduler or bulk add.

## 4. Milestone gates

A milestone is complete when **(a)** §1 quality gates pass, **(b)** its acceptance tests below pass, **(c)** `PROGRESS.md` has the gate report (the date, the `run_gate.py` summary output, and a list of deviations with DECISIONS links), and **(d)** nothing from earlier milestones has regressed.

| M | Required ATs |
|---|---|
| M0 | AT-PLAT-01..04, Q1–Q4, Q6, Q9 green on all 3 OSes; launchers exist (AT-PLAT-05 may be partial) |
| M1 | AT-SRC-01..04, 07 for greenhouse/lever/ashby; AT-SRC-06; AT-NORM-01..06; AT-DEDUP-02..03; AT-DATE-01, 04 |
| M2 | AT-SEARCH-01..11; AT-SEC-01..03 (web layer exists now); E2E-01 (demo data part), E2E-02 (minus scores) |
| M3 | AT-SRC-01..05 for smartrecruiters/workable/workday/jsonld; AT-DATE-03; AT-DET-01..03; AT-DISC-01..03; AT-DEDUP-01; AT-SEC-04; E2E-04 |
| M4 | AT-SRC-01..05, 08..13 for API/feed sources; AT-SEARCH-08 with live profiles; AT-PRIV-01; E2E-05 |
| M5 | AT-DATE-02; AT-REPOST-01; AT-LIVE-01..03; AT-SCORE-01..05; E2E-02 (full) |
| M6 | AT-TRACK-01..07; AT-INS-01; E2E-03 |
| M7 | AT-SAVED-01; AT-TRIAGE-01; AT-SCHED-01; AT-DIGEST-01; AT-JSPY-01..06 |
| M8 | Everything above, plus AT-PLAT-05 (full), AT-SEC-05..07, AT-PRIV-02, AT-A11Y-01..02, AT-UX-01, AT-PERF-01..02, and §5 below |

## 5. Definition of Done (v1 release)

All of the following must be true, with evidence in `PROGRESS.md`:

1. **Every MUST requirement** in SPEC.md is implemented. Every SHOULD is implemented **or** explicitly deferred in `docs/DECISIONS.md` with a reason.
2. **Every AT in §3 passes**, and the final `run_gate.py --milestone 8` exits 0 on all 3 OS runners in CI.
3. **Live source check** (`uv run pytest -m live`, run manually once by the agent with real network and the user's keys if they've provided them): each enabled connector fetches ≥ 1 real posting, and the results are logged in `docs/LIVE_CHECK.md` (date, source, count, any deviations from SOURCES.md, and how they were fixed). Sources needing keys that weren't provided are marked "not checked: no key".
4. **Usefulness smoke test** (live, recorded in `docs/LIVE_CHECK.md`). With all free no-key sources plus ATS discovery enabled (scraper off):
   - The **Copywriting & Content** profile with `posted_within=7d`, remote US, returns **≥ 15 jobs from ≥ 3 distinct sources**.
   - The **Security Engineering & Automation** profile returns **≥ 15 jobs from ≥ 3 distinct sources**.
   - ≥ 40% of all returned jobs have `exact` posting dates.
   - If a threshold isn't met, document why (e.g. a holiday-week lull) together with the actual numbers. Don't game the thresholds.
5. **Fresh-install test:** on a clean VM or CI runner for each OS, follow README "Quick start" verbatim. The app opens in the browser and demo data loads in ≤ 10 minutes total, including the `uv` install.
6. **README** has: a plain-language Quick start for non-technical users (with "what is a terminal? you don't need one" wording, and launcher double-click steps per OS), how to get the free Adzuna/USAJOBS keys, what the Real Job Score means, the scraper notice, backup/restore, troubleshooting (port in use, antivirus/Gatekeeper prompts for `.command`/`.ps1`), and "Adding a connector".
7. `CHANGELOG.md` has a v1.0.0 entry. `docs/DECISIONS.md` is complete. `PROGRESS.md` shows all milestones checked with gate reports.
8. **No TODO/FIXME** in `src/` without a linked DECISIONS or issue entry (grep check in the gate).
9. **Known limitations** are listed in README (e.g. "LinkedIn results limited", "Workday uses an undocumented endpoint that may change").

## 6. Human acceptance (owner sign-off, after §5)
- **Persona P2 script** (non-technical): double-click the launcher → finish the wizard with the Copywriting profile → find 3 jobs posted in the last 3 days on company sites → save them → mark one applied → find the follow-up reminder. Target: no terminal use, and ≤ 15 minutes for a first-time user.
- **Persona P1 script** (technical): add 5 companies by URL, enable the scraper plugin, run a refresh, find a LinkedIn listing marked "Not on company site" (contradicted), and review Insights.
