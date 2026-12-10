# EmploymentMaxxing

A free, private job-search app that runs on your own computer. It pulls openings from company career sites (Greenhouse, Lever, Ashby, Workday and others), free job APIs and job-board feeds (and, if you switch it on, LinkedIn and Indeed). It sorts them by **when they were really posted** and **how likely they are to be real and still open**, and it tracks your applications.

> **Status: in development. Milestones M0 to M6 are done; see `PROGRESS.md`.** It searches company job boards (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Workday, careers pages), job APIs (Adzuna, USAJOBS, Remotive, Himalayas, Jobicy, Remote OK) and feeds (We Work Remotely, ProBlogger), with a setup wizard, role-profile editor and Sources page. Every job gets a Real Job Score with a plain-language breakdown. An application tracker (board and table, reminders, CSV import/export) and an Insights page show what gets replies. Saved searches, triage and the scheduler come in M7. To keep building, open this folder in Claude Code and ask it to continue with the next milestone.
>
> When v1 is finished, this README will be replaced with the end-user Quick start (see `docs/ACCEPTANCE.md` §5.6).

## For developers (until the v1 Quick start replaces this)
```bash
uv sync                                    # install
uv run employmentmaxxing doctor            # environment self-check
uv run employmentmaxxing serve --open      # http://127.0.0.1:8765
uv run pytest                              # tests (no network)
uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone 0
```
Or double-click a launcher in `scripts/` (`start.bat` on Windows, `start.command` on macOS, `start.sh` on Linux).

## What's here
| File | Purpose |
|---|---|
| `CLAUDE.md` | Working rules for the coding agent |
| `SPEC.md` | Product and technical specification |
| `docs/ACCEPTANCE.md` | Definition of done, acceptance tests, milestone gates |
| `docs/SOURCES.md` | Where jobs come from and how each source works |
| `docs/SCORING.md` | How the Real Job Score works |
| `config/role_profiles.example.yaml` | Starter search profiles (copywriting, marketing, security, security data/ML) |
| `.claude/skills/` | Project skills the agent uses while building |
| `PROGRESS.md`, `docs/DECISIONS.md`, `docs/LIVE_CHECK.md` | Logs the agent keeps up to date |
