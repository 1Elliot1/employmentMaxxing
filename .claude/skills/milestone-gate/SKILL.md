---
name: milestone-gate
description: Run EmploymentMaxxing's full quality gate (lint, format, strict typing, tests, coverage thresholds, network isolation, fixture secret scan, dependency audit, migrations, E2E, perf, and acceptance-test ID coverage), then write the gate report for PROGRESS.md. Use it before claiming any milestone (M0–M8) is complete, before saying a feature or fix is "done", before opening a PR or committing a milestone, and whenever the user asks whether tests pass or what's left. Use it even when you're fairly sure everything passes, because the gate output is the evidence docs/ACCEPTANCE.md requires.
---

# Milestone gate

EmploymentMaxxing's definition of done (`docs/ACCEPTANCE.md`) needs **evidence**, not confidence. This skill produces that evidence with one command, and it shows exactly what's missing when something isn't done.

## Run it

```bash
uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone <N>
```

Useful flags:
- `--quick`: only Q1–Q4 (lint, format, types, unit/integration tests). Use while iterating. **A quick run never counts as a gate pass.**
- `--skip-e2e`: only when Playwright browsers truly can't run in the current environment. The report marks it `SKIP (flag)`, so it isn't a pass for M2+.
- `--report-only`: rebuild the markdown report from the last run's JSON without rerunning.
- `--e2e-elsewhere`: Q10 is recorded as a SKIP that doesn't fail the gate, because the same commit's E2E runs on another machine. Only for the Linux check below (D-102); say in PROGRESS where E2E ran.

**On Linux, from the owner's Windows machine**, for when GitHub CI can't run (D-102; it couldn't in December 2026, while the repository was private and its free minutes ran out): commit first, then from PowerShell

```powershell
wsl -d Ubuntu -- bash /mnt/c/Users/dingo/Downloads/employmentmaxxing-spec/employmentmaxxing/.claude/skills/milestone-gate/scripts/linux_gate.sh <branch>
```

One-time setup in Ubuntu, without sudo: `uv` (`curl -LsSf https://astral.sh/uv/install.sh | sh`) and PowerShell for Linux (the release tarball unpacked under `~/.local/opt/powershell`, with `~/.local/bin/pwsh` linking to it), since two launcher tests need `pwsh` and skip without it, which fails Q4. Ask the owner before installing either.

It checks the branch's last commit out in a separate clone inside Ubuntu (`~/emx-check`, so the Windows `.venv` is untouched), runs `run_gate.py --ci --e2e-elsewhere` there with this checkout's runner, and copies the report to `.gate/report-M8-linux.md`. Call `wsl` from PowerShell: Git Bash rewrites the `/mnt/c/...` path. E2E stays on Windows because Chromium can't start in WSL without system packages that need the owner's password; `EMX_LINUX_E2E=1` runs it once they're installed.

Exit code `0` means every required check passed for that milestone. The script writes `.gate/report-M<N>.md` (markdown summary) and `.gate/result-M<N>.json`.

## What it checks (mirrors ACCEPTANCE §1)

| ID | Check | Required from |
|---|---|---|
| Q1 | `ruff check .` | M0 |
| Q2 | `ruff format --check .` | M0 |
| Q3 | `mypy --strict src/` (or pyright if `[tool.pyright]` is configured and `[tool.mypy]` isn't) | M0 |
| Q4 | pytest (not e2e/live/perf), every skip must name a later milestone (e.g. `reason="M5: scoring"`) | M0 |
| Q5 | coverage ≥ 85% overall; ≥ 95% for normalize/, match/, scoring/, search/query_parser.py, ingest/liveness.py when present | M1 |
| Q6 | `--disable-socket` is in pytest addopts (pytest-socket) | M0 |
| Q7 | fixture secret/PII scan (`record-test-fixture/scripts/scrub_check.py`) | M1 (skips if no fixtures) |
| Q8 | `pip-audit` finds no known vulnerabilities | M0 |
| Q9 | `alembic upgrade head` on a temp DB + `alembic check` | M0 |
| Q10 | `pytest -m e2e` | M2 |
| Q11 | `pytest -m perf` | M8 |
| AT | every `AT-…`/`E2E-…` ID required by ACCEPTANCE §4 for milestones ≤ N has a test that mentions it | M0 |
| TODO | no `TODO`/`FIXME` in `src/` without a `D-nnn` or issue reference | M8 (warning before) |

Q9 needs Alembic's `env.py` to honor the env var `EMPLOYMENTMAXXING_DB_URL` (the gate points it at a temporary SQLite file so your real data is never touched). Wire this up in M0.

## After it runs

1. **If anything failed,** fix the cause and rerun. Don't edit thresholds, delete tests, or add skips to get green. If a requirement is genuinely wrong, record a `docs/DECISIONS.md` entry and change the spec/acceptance doc openly. The gate reads the acceptance doc, so changes there are visible to the human.
2. **If it passed,** paste `.gate/report-M<N>.md` into `PROGRESS.md` under "Gate reports" (newest first), tick the milestone row, and list any deviations (with links to DECISIONS entries) and anything blocked on the human (missing API keys for live checks, for example).
3. **Before M8 sign-off,** also complete ACCEPTANCE §5 items that a script can't check: the live source check (`docs/LIVE_CHECK.md`), the fresh-install test, and the README content. The gate reminds you of these in its footer.

## Why the AT-ID check exists
The acceptance doc lists Given/When/Then tests by ID. Mapping each ID to a real test (put the ID in the test name, e.g. `test_AT_DATE_03_workday_relative_dates`, or in the docstring) means a reviewer can find the proof for any requirement in seconds. It also stops requirements from being quietly dropped. The script accepts `AT-SRC-01` or `AT_SRC_01` anywhere in `tests/`.
