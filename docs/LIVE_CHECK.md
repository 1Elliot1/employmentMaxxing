# Live source check log (ACCEPTANCE §5 items 3–4)

Run manually with real network: `uv run pytest -m live -v`, then the usefulness smoke test. Never part of the CI gate.

## Per-source results
| Date | Source | Result (ok / failed / not checked: no key) | Postings fetched | Deviations from docs/SOURCES.md → fix |
|---|---|---|---|---|
| 2026-12-10 | Himalayas | ok | 302 (271 new) | none |
| 2026-12-10 | Jobicy | ok | 90 | none |
| 2026-12-10 | ProBlogger | ok | 5 | none |
| 2026-12-10 | Remote OK | ok | 100 | none |
| 2026-12-10 | Remotive | ok | 42 (14 new; the rest repeat across its 3 category calls) | none |
| 2026-12-10 | We Work Remotely | ok | 1,252 | none |
| 2026-12-10 | Adzuna | not checked: no key | | |
| 2026-12-10 | USAJOBS | not checked: no key | | |
| 2026-12-10 | Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Workday, careers pages (JSON-LD) | not checked in this run: no watched companies, and none of the feeds above linked to an employer board, so discovery had nothing to fetch | 0 | Each is covered by recorded-fixture contract tests; a live check needs at least one company added through `employmentmaxxing add-company <careers URL>` (detect confirms the board against the live API first). |
| 2026-12-10 | LinkedIn, Indeed and other scraper sites | not checked: plugin off (as the smoke test requires) | | |

## Usefulness smoke test
| Date | Profile | Filters | Jobs | Distinct sources | % exact dates | Pass? | Notes |
|---|---|---|---|---|---|---|---|
| 2026-12-10 | Copywriting & Content | posted_within=7d, remote, remote US | 30 | 5 (Himalayas 26, Jobicy 2, Remotive 1, WWR 1, Remote OK 1) | 0% | jobs and sources: yes; exact dates: no | see below |
| 2026-12-10 | Security Engineering & Automation | posted_within=7d, remote, remote US | 48 | 4 (Himalayas 27, WWR 11, Jobicy 10, Remote OK 2) | 0% | jobs and sources: yes; exact dates: no | see below |

### 2026-12-10 run notes
- Setup: a fresh data folder, the two starter profiles above, every source that needs no key turned on (the defaults), scraper plugin off, no contact email, no watched companies. One `employmentmaxxing refresh`: 15 searches, all `ok`, 1,461 jobs from 1,713 postings. Nothing used an account or key.
- **The 40% exact-date threshold was not met (0 of 1,461).** Exact dates come only from employer systems (ATS boards, JSON-LD careers pages) and USAJOBS. None of the six aggregator feeds put a direct employer-board link in its data (their links point at their own listing pages), so discovery (FR-303) found no boards to read, and no job was confirmed on an employer's site. This is a property of the sources, not a defect, and the threshold wasn't tuned to pass. What changes it: adding the companies you care about on the Companies page (their boards give exact dates and "confirmed" badges), a USAJOBS key, or the opt-in scraper plugin (LinkedIn's direct links often point at employer boards, which discovery then reads).
- Not re-run with keys or watched companies: that needs the owner's choices (which companies, whether to get keys).
