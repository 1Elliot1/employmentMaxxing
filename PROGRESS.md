# EmploymentMaxxing: Build Progress

Update this file as you work. A milestone is checked only after `milestone-gate` passes, and its gate report is pasted below it.

| M | Scope (SPEC §12) | Status | Gate date |
|---|---|---|---|
| M0 | Skeleton, tooling, CI, DB, serve, doctor, launchers (basic) | ☑ Windows (local gate); Linux/macOS CI pending push | 2026-12-09 |
| M1 | Connector framework + Greenhouse/Lever/Ashby + normalization + dedupe v1 | ☑ Windows (local gate); Linux/macOS CI pending push | 2026-12-09 |
| M2 | Search UI + API + FTS + filters + job detail + demo mode | ☑ Windows (local gate); Linux/macOS CI pending push | 2026-12-09 |
| M3 | SmartRecruiters/Workable/Workday/JSON-LD + detection + discovery | ☑ Windows (local gate); Linux/macOS CI pending push | 2026-12-09 |
| M4 | API & feed sources + query generation + budgets + profile editor/wizard | ☑ Windows (local gate); Linux/macOS CI pending push | 2026-12-10 |
| M5 | Liveness, reposts, date refresh, disclosure, Real Job Score | ☑ Windows (local gate); Linux/macOS CI pending push | 2026-12-10 |
| M6 | Tracker + Insights | ☑ Windows (local gate); Linux/macOS CI pending push | 2026-12-10 |
| M7 | Scraper plugin, saved searches, triage, scheduler, digest | ☐ | |
| M8 | Hardening, a11y, perf, packaging, README, live check, DoD | ☐ | |

## Gate reports
### M6: 2026-12-10
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 899 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 97.1% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) | PASS |  |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 75 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5, Chromium (Playwright) - local run.
- ATs covered: AT-TRACK-01 (Save then Mark applied through the real routes: snapshot with every field, `applied_at` = frozen now, history "added as saved, saved to applied", "Follow up" due in 7 days in the user's time zone); AT-TRACK-02 (job closed, retitled and its description rewritten: the application page, board and table still show the original description plus "Posting closed", status unchanged; also survives the job row being deleted); AT-TRACK-03 (all 72 ordered status pairs write exactly one event each, same-status moves write none, HTTP moves too); AT-TRACK-04 (no suggestion at 20 days 23 hours, suggestion at 21 days with the status unchanged, accepting sets ghosted; "Not yet" and new events restart the wait); AT-TRACK-05 (manual link matching a posting URL, an ATS URL variant or `gh_jid` links to the job; unknown link stands alone); AT-TRACK-06 (export then import into an empty database is identical for every field and every history entry, including notes with commas, quotes, CR/LF, accents, CJK and emoji, and formula-like cells; custom column mapping with a semicolon, Windows-1252 file; bad date, unknown status and empty rows reported by row number; re-import skips duplicates); AT-TRACK-07 (E2E: drag from Saved to Screening persists; keyboard only: Tab to "Move to", type-ahead, Tab, Enter, card moves and keeps focus); AT-INS-01 (14 sent + 2 saved applications: rates by source, method, score band and posting age equal the hand-worked values, n shown, n < 5 greyed with words; funnel, 12-week counts and median days to first reply also checked); E2E-03 (save 2, dismiss 1 as too senior, mark 1 applied: the Tracker shows exactly 1 Saved and 1 Applied with its follow-up date). Also the applications JSON API, `export applications` / `import applications` commands, notes Markdown sanitizing (AT-SEC-06 for notes) and the CSP header on the new pages.
- Deviations: [D-051](docs/DECISIONS.md) creation event · [D-052](docs/DECISIONS.md) Save puts a job in the tracker · [D-053](docs/DECISIONS.md) when `applied_at` is set · [D-054](docs/DECISIONS.md) follow-up widget on Search and in the nav · [D-055](docs/DECISIONS.md) "Not yet" for ghost suggestions · [D-056](docs/DECISIONS.md) CSV format · [D-057](docs/DECISIONS.md) Insights definitions · [D-058](docs/DECISIONS.md) native drag and drop instead of SortableJS
- Blocked on human: CI matrix (repo not on GitHub yet).

### M5: 2026-12-10
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 856 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 97.0% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) | PASS |  |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 66 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5, Chromium (Playwright) - local run.
- ATs covered: AT-SCORE-01 (all ten worked examples built as real jobs: exact score, exact fired signal set and bucket, plus evidence text); AT-SCORE-02 (11 positive and 10 negative disclosure texts: case, line breaks, ISO, US numeric and "Month D, YYYY" dates, by-date beats no-sooner-than); AT-SCORE-03 (`scoring.yaml` override -> `employmentmaxxing rescore` changes scores; invalid file -> defaults, CLI warning and page banner); AT-SCORE-04 (nightly pass with the clock moved 3 days: F2->F3 without an event, F4->F5 with exactly one `score_changed`); AT-SCORE-05 (card tooltip = top 3 signals by size; job page lists every signal with evidence); AT-DATE-02 (first seen 23 days ago + LinkedIn "1 day ago" -> 23 days ago, `date_refreshed`, card shows both); AT-REPOST-01; AT-LIVE-01 (one miss open, failed fetch ignored, second miss closes at that time); AT-LIVE-02 (stale after 10 days and back; past ApplicationCloseDate closes); AT-LIVE-03 (404, 410, redirect to home, closure phrases; daily limit; LinkedIn never fetched; board-backed and unsaved jobs skipped); E2E-02 in full (3 days + Remote + min score 55, breakdown on the job page). Also FR-503 contradiction through a real refresh, and partial board reads never counting misses.
- Deviations: [D-046](docs/DECISIONS.md) closing dates and link checks · [D-047](docs/DECISIONS.md) reposts · [D-048](docs/DECISIONS.md) board completeness · [D-049](docs/DECISIONS.md) nightly before the scheduler · [D-050](docs/DECISIONS.md) scoring details
- Blocked on human: CI matrix (repo not on GitHub yet).

### M4: 2026-12-10
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 796 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 96.7% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) | PASS |  |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 56 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5, Chromium (Playwright) - local run.
- ATs covered: AT-SRC-01..05 for adzuna, usajobs, remotive, himalayas, jobicy, remoteok, wwr and problogger (AT-SRC-05 paging for Himalayas, AT-SRC-07 sanitizing for feeds); AT-SRC-08 (budget of 3 -> 4th call skipped, rotation, Sources page "0 of 3 today"); AT-SRC-09 (USAJOBS headers, canary key absent from log records, log files and stored raw data); AT-SRC-10 (WWR title split table + recorded no-colon feed); AT-SRC-11; AT-SRC-12 (card + detail page for Remotive, Himalayas, Remote OK, WWR); AT-SRC-13 (5th Remotive call refused, settings can't raise the cap); AT-SEARCH-08 with live profiles (an edit saved in the profile editor changes `profile=` results); AT-PRIV-01 (full refresh with every source mocked: only enabled sources' declared hosts contacted); E2E-05 (failing source -> red badge + expandable error -> Run now -> Working, real Chromium); E2E-01 now goes through the setup wizard.
- Live checks while building: Remotive categories, Jobicy industries and Himalayas search parameters were confirmed against the live APIs (one read-only call each); six fixtures recorded and anonymized.
- Deviations: [D-032](docs/DECISIONS.md) locations · [D-033](docs/DECISIONS.md) fixtures · [D-034](docs/DECISIONS.md) profile editor · [D-035](docs/DECISIONS.md) wizard/secrets · [D-036](docs/DECISIONS.md) background refresh · [D-037](docs/DECISIONS.md) Himalayas paging · [D-038](docs/DECISIONS.md) intervals/keys · [D-039](docs/DECISIONS.md) budgets · [D-040](docs/DECISIONS.md) query generation · [D-041](docs/DECISIONS.md) board dates · [D-042](docs/DECISIONS.md) The Muse not built
- Blocked on human: CI matrix (repo not on GitHub yet); Adzuna and USAJOBS keys to check those two connectors against the real APIs (their fixtures are synthetic).

### M3: 2026-12-09
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 674 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 96.4% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) | PASS |  |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 48 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5, Chromium (Playwright) - local run.
- ATs covered: AT-SRC-01..05 for smartrecruiters, workable, workday and jsonld; AT-DATE-03 (unit + through ingest); AT-DET-01 (27-row URL table), AT-DET-02 (careers-page fixtures), AT-DET-03; AT-DISC-01..03 and AT-DEDUP-01 (both directions) through the orchestrator; AT-SEC-04 (every listed address, DNS to private, redirect to private); E2E-04 (in-process server, mocked Greenhouse API, real Chromium).
- Live checks while building: `employmentmaxxing detect` confirmed a public Greenhouse board (183 jobs) and a SmartRecruiters board.
- Deviations: [D-025](docs/DECISIONS.md) staffing · [D-026](docs/DECISIONS.md) fixtures · [D-027](docs/DECISIONS.md) SSRF scope · [D-028](docs/DECISIONS.md) ats_ref + ids · [D-029](docs/DECISIONS.md) discovery · [D-030](docs/DECISIONS.md) details/search terms · [D-031](docs/DECISIONS.md) test seams
- Blocked on human: CI matrix (repo not on GitHub yet).

### M2: 2026-12-09
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 546 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 97.2% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) | PASS |  |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 37 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5, Chromium 1255 (Playwright) - local run.
- ATs covered: AT-SEARCH-01..11 (deterministic 140-job seed + an independent Python oracle, `tests/integration/test_search.py`, plus UI round trip in `tests/integration/web/test_search_pages.py`); AT-SEC-01..03 (headers, template lint, real state routes, Host guard); E2E-01 (sample-data part) and E2E-02 (without scores) in Chromium with CSP-violation checking. Early: AT-SEC-06 (descriptions).
- Visual check: search and job pages viewed in the browser pane (dark mode); Save worked through HTMX with no console errors.
- Deviations: [D-019](docs/DECISIONS.md) CSS/HTMX · [D-020](docs/DECISIONS.md) render-time sanitizing · [D-021](docs/DECISIONS.md) search semantics · [D-022](docs/DECISIONS.md) HTMX-only state changes · [D-023](docs/DECISIONS.md) generated demo data · [D-024](docs/DECISIONS.md) in-project browsers, default test selection
- Blocked on human: CI matrix (repo not on GitHub yet).

### M1: 2026-12-09
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 442 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 97.6% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) (optional) | SKIP | required from M2 |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 21 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5 (local run).
- ATs covered: AT-SRC-01..04 and 07 for greenhouse, lever, ashby (`tests/integration/connectors/`); AT-SRC-06 (Lever EU fallback); AT-NORM-01..06 (table tests, 15+ cases each, `tests/unit/normalize/`); AT-DEDUP-02..03 (rules and through ingest); AT-DATE-01, 04. Early: AT-DEDUP-01 (ATS URL match), AT-DATE-02, AT-DATE-03 (Workday text parsing).
- Fixtures: `board_basic` recorded live for each ATS on 2026-12-09 (anonymized to Acme, 4 jobs each); edge cases synthetic and derived ([D-014](docs/DECISIONS.md)).
- Deviations: [D-011](docs/DECISIONS.md) gh_jid URLs · [D-012](docs/DECISIONS.md) retry policy, no tenacity · [D-013](docs/DECISIONS.md) budget charged by the HTTP client (skill + template updated) · [D-014](docs/DECISIONS.md) live fixtures · [D-015](docs/DECISIONS.md) dedupe details · [D-016](docs/DECISIONS.md) date credibility · [D-017](docs/DECISIONS.md) normalization calls · [D-018](docs/DECISIONS.md) bundled config
- Blocked on human: same as M0 (CI matrix needs the repo on GitHub).

### M0: 2026-12-09
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 137 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds (optional) | SKIP | required from M1 |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan (optional) | SKIP | no fixtures yet |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) (optional) | SKIP | required from M2 |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 5 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5, uv 0.13.13 (local run). CI workflow `.github/workflows/ci.yml` runs this gate on ubuntu/windows/macos.
- ATs covered: AT-PLAT-01 (doctor on clean + initialised data dir), AT-PLAT-02 (default bind 127.0.0.1:8765; `/api/health` via TestClient and a real server process), AT-PLAT-03 (non-local host refused without the flag; warning + UI banner with it), AT-PLAT-04 (`--data-dir` isolation; two real servers on different ports and data dirs), AT-PLAT-05 partial (all launchers exist; `bash -n` and PowerShell parse; "uv missing, no TTY" path defaults to No for start.sh and start.ps1). Early coverage of later-milestone items: AT-SEC-01..03 middleware (Host/CSRF/Origin/CSP) and AT-SEC-07 grep guards.
- Deviations: [D-001](docs/DECISIONS.md) mypy · [D-002](docs/DECISIONS.md) FTS denormalized columns · [D-003](docs/DECISIONS.md) ruff excludes Markdown · [D-004](docs/DECISIONS.md) Windows socketpair shim · [D-005](docs/DECISIONS.md) contact-email env var · [D-006](docs/DECISIONS.md) doctor warns on missing DB · [D-007](docs/DECISIONS.md) Host allowlist with port · [D-008](docs/DECISIONS.md) idempotent serve, `/` → `/status` · [D-009](docs/DECISIONS.md) hand-written CSS, HTMX at M2 · [D-010](docs/DECISIONS.md) per-milestone dependencies
- Blocked on human: the "green on all 3 OSes" part of the M0 gate needs this folder pushed to a GitHub repository so `.github/workflows/ci.yml` can run on ubuntu-latest and macos-latest. Only Windows has been verified so far.

<!-- Paste the run_gate.py summary for each milestone here, newest first.
Format:
### M<n>: <date>
- run_gate.py exit: 0
- Summary table: (paste)
- ATs covered: AT-…, AT-…
- Deviations: (link docs/DECISIONS.md entries) or "none"
- Blocked on human: (e.g. "USAJOBS key for live check") or "none"
-->

## Blocked on human
- **M0 CI matrix:** push the repo to GitHub so the gate runs on Linux and macOS (`.github/workflows/ci.yml`, now at `GATE_MILESTONE: "5"`). Verified locally on Windows only.
- **M4 live check (optional):** free Adzuna (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`) and USAJOBS (`USAJOBS_API_KEY` + contact email) keys, entered in Setup, to confirm those connectors against the real APIs.
