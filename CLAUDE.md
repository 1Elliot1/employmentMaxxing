# CLAUDE.md: Working agreement for building EmploymentMaxxing

You are building **EmploymentMaxxing**, a local job-search platform that pulls postings from company career sites and job feeds, ranks them by how likely they are to be real and recent, and tracks applications. Two people will use it: a technical security engineer, and a non-technical copywriter who will only ever double-click a launcher.

## Current phase
v1 (M0–M8) is complete and merged. **Start with "Where to pick up" at the top of `PROGRESS.md`**: it
lists what to do next, in order, then the state of things and working notes. Phase 2 is planned in
`docs/ROADMAP.md`; known bugs and rough edges wait in `docs/PROBLEMS.md` for patch rounds. The optional
Claude board finder (D-094) is described in `docs/BOARD_FINDER.md`, and its measurements live in
`docs/eval/`. The rules below still apply; "build milestone by milestone" now means "one roadmap item
per branch and pull request, gate before each PR".

The repository is **public** (since 2026-12-17): keep names, emails and other personal details out of
commits, docs, fixtures and PRs. The owner has given a standing go-ahead to push, open PRs and merge
once the full gate passes and CI is green on Linux, Windows and macOS (`ship-roadmap-item`). Ask first
before spending the owner's money (board finder runs), for the owner's own decisions, and for new scope.

## Read first (in this order)
1. `SPEC.md`: what to build (requirement IDs `FR-`/`NFR-`, MoSCoW priorities, milestones M0–M8).
2. `docs/ACCEPTANCE.md`: **what "done" and "tests pass" mean.** This is binding.
3. `docs/SOURCES.md`: connector endpoints, fields, limits, terms.
4. `docs/SCORING.md`: Real Job Score. The worked examples are normative.
5. `config/role_profiles.example.yaml`, `config/metros.yaml`.

## Project skills (in `.claude/skills/`; use them, they exist so you don't reinvent these)
| Skill | Use it when |
|---|---|
| `milestone-gate` | Before you claim any milestone, fix or feature is done. It runs every quality gate and writes the gate report. |
| `add-source-connector` | Adding or changing any job source (ATS, API, RSS, scraper). |
| `record-test-fixture` | Capturing or refreshing a real API response for tests, or when a live source stops matching its fixture. |
| `htmx-ui-patterns` | Any page, partial, form, template or E2E test. The CSP forbids inline JS/CSS, and this skill shows how to work within that. |
| `ship-roadmap-item` | After a phase-2 item passes the gate: docs, commit, push, the PR in the browser pane, CI, merge and syncing `main`. |
| `local-app-security` | Anything touching user-supplied URLs, HTML rendering, request handling, secrets, logging or the server bind address, and the M8 security review. |

## How to work
- **Build milestone by milestone** (SPEC §12). Don't start M(n+1) until `milestone-gate` passes for M(n) and the report is in `PROGRESS.md`. If you're blocked on a gate item that needs the human (e.g. API keys for a live check), record it and continue. Don't fake it.
- **Tests come with the code**, in the same change. Every `AT-` ID in ACCEPTANCE.md needs a test whose name or docstring contains that ID.
- **When the spec is silent or wrong**, choose the simplest consistent option, write a 3–5 line entry in `docs/DECISIONS.md` (context → decision → consequence), and keep going. Ask the human only for things only they can provide: API keys, SMTP credentials, a judgment call that changes scope.
- **Keep `PROGRESS.md` current:** check off items, paste gate summaries, and list deviations.
- **Small, focused modules.** A connector is one file. Keep files under ~500 lines.

## Commands
```bash
uv sync                                   # install (add --extra scrapers for the JobSpy plugin)
uv run employmentmaxxing serve --open               # run the app on http://127.0.0.1:8765
uv run employmentmaxxing demo                       # load offline demo data
uv run employmentmaxxing doctor                     # environment self-check
uv run pytest                             # default suite (no network)
uv run pytest -m e2e                      # Playwright (run `uv run playwright install chromium` once)
uv run pytest -m perf                     # performance budgets
uv run pytest -m live                     # REAL network; manual only, never in CI gate
uv run ruff check . && uv run ruff format --check . && uv run mypy --strict src/
uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone <N>
wsl -d Ubuntu -- bash <repo>/.claude/skills/milestone-gate/scripts/linux_gate.sh <branch>   # Linux, if CI can't run (D-102)
```

## M0 wiring the gate depends on
- `pyproject.toml`: `[tool.ruff] extend-exclude = [".claude"]` (skill tooling isn't app code). Pytest `addopts = "--disable-socket --allow-unix-socket"` and `markers = ["e2e", "live", "perf"]`. Dev group includes ruff, mypy, pytest, pytest-cov, pytest-socket, pip-audit, pytest-playwright, respx (or the httpx MockTransport), and time-machine.
- Alembic `env.py` honors the env var `EMPLOYMENTMAXXING_DB_URL` (the gate migrates a temp DB with it), and the app honors `EMPLOYMENTMAXXING_DATA_DIR`.
- Skipped tests must say which **later** milestone will un-skip them (`reason="M5: scoring not built"`). Otherwise the gate fails.

## Non-negotiables (each one maps to a spec requirement and a test)
- **No real network in unit/integration tests.** Use recorded fixtures and mocked transports (`pytest-socket` enforces this).
- **Never invent ATS company slugs.** Use fictional companies (`acme`, `globex`, `initech`, `umbrella`) in tests. Real slugs come only from `employmentmaxxing detect` against a live API.
- **Scraper plugin:** never add LinkedIn/Indeed login, cookies, session tokens, proxy settings or CAPTCHA handling. Keep it opt-in, off by default, and rate-capped (SPEC §11).
- **EmploymentMaxxing never submits applications** or fills forms. No AI writing features in v1.
- **Security:** bind 127.0.0.1; sanitize all third-party HTML with `nh3`; strict CSP (no inline scripts, styles or `on*=` handlers); CSRF + Origin + Host checks; SSRF guard on user URLs; secrets only in `.env`/keyring, never in logs, the DB, fixtures or exports; `yaml.safe_load` only.
- **Time:** use the injected clock. Never call `datetime.now()` outside the clock module, because the tests freeze time.
- **No Node build step.** HTMX, SortableJS and CSS are vendored static files.
- **Attribution:** every posting shows its source name and a link back to it.
- **Don't game acceptance thresholds.** If a live usefulness threshold isn't met, record the real numbers and the reason.

## Style
Python 3.12, type hints everywhere, `mypy --strict` clean, `ruff` formatting. Docstrings on public functions. Raise domain errors (`SourceError`, `RateLimited`, `BudgetExhausted`, `NotFound`), never bare `Exception`. Structured logging via the project logger. Never `print` in `src/`.
