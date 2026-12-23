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
| 2026-12-23 | Himalayas | ok | 274 (247 new) | none |
| 2026-12-23 | Jobicy | ok | 87 | none |
| 2026-12-23 | ProBlogger | ok | 7 | none |
| 2026-12-23 | Remote OK | ok | 100 | none |
| 2026-12-23 | Remotive | ok | 36 (12 new) | none |
| 2026-12-23 | We Work Remotely | ok | 966 (948 new) | none |
| 2026-12-23 | Hacker News "Who is hiring?" | ok | 12 | none |
| 2026-12-23 | Superpath | ok | 158 | some employers are described instead of named (P-176, open) |
| 2026-12-23 | Ashby | ok | 2,338 on 47 boards | none |
| 2026-12-23 | Greenhouse | ok | 1,760 on 33 boards | none |
| 2026-12-23 | Lever | ok | 323 on 8 boards | none |
| 2026-12-23 | SmartRecruiters | ok | 301 on 4 boards | none |
| 2026-12-23 | Teamtailor | ok | 13 on 1 board | none |
| 2026-12-23 | Jobvite | ok after a fix | 0, then 18 on the same board | its `/jobs` page was a welcome page; `/search` is read then (P-175) |
| 2026-12-23 | Oracle | ok | 434 on 1 board | none |
| 2026-12-23 | Workable | ok | 7 on 1 board | none |
| 2026-12-23 | BambooHR | ok | 20 on 1 board | none |
| 2026-12-23 | Careers page (JSON-LD) | ok | 50 of 74 on 1 site (the cap per run) | none |
| 2026-12-23 | Workday | partly: rate limited on all 3 boards tried | 97 and, an hour later, 58 of 497; 0 of 219; 44 of 279 | the first 97 were lost, since then what arrives is kept (P-174); Workday refuses many requests with a bot check (P-177; since PR #50 the app stops at the first refusal) |
| 2026-12-23 | Adzuna | not checked: no key | | |
| 2026-12-23 | USAJOBS | not checked: no key | | |
| 2026-12-23 | LinkedIn, Indeed and other scraper sites | not checked: plugin off | | |

## Usefulness smoke test
| Date | Profile | Filters | Jobs | Distinct sources | % exact dates | Pass? | Notes |
|---|---|---|---|---|---|---|---|
| 2026-12-10 | Copywriting & Content | posted_within=7d, remote, remote US | 30 | 5 (Himalayas 26, Jobicy 2, Remotive 1, WWR 1, Remote OK 1) | 0% | jobs and sources: yes; exact dates: no | see below |
| 2026-12-10 | Security Engineering & Automation | posted_within=7d, remote, remote US | 48 | 4 (Himalayas 27, WWR 11, Jobicy 10, Remote OK 2) | 0% | jobs and sources: yes; exact dates: no | see below |
| 2026-12-23 | Copywriting & Content | posted_within=7d, remote, remote US | 31 | 5 (Himalayas 23, Jobicy 3, Superpath 3, Ashby 2, WWR 1) | 6% | jobs and sources: yes; exact dates: no | see below |
| 2026-12-23 | Security Engineering & Automation | posted_within=7d, remote, remote US | 41 | 6 (Himalayas 21, Jobicy 13, WWR 4, Ashby 2, Remote OK 1, SmartRecruiters 1) | 7% | jobs and sources: yes; exact dates: no | see below |

### 2026-12-23 run notes
- Setup: a fresh data folder, the two starter profiles above, every source that needs no key turned on (the defaults), scraper plugin off, board finder off, no contact email, no companies added by hand. One `employmentmaxxing refresh`: 111 checks, all `ok`, 6,107 jobs in 2.5 minutes. Nothing used an account or key.
- Discovery (FR-303) works live now: Superpath and the other feeds linked to the 94 employer boards in the table (Ashby, Greenhouse, Lever, SmartRecruiters, Teamtailor, Jobvite). No link led to Oracle, Workable, BambooHR, Workday or a careers page with JSON-LD, so each of those was checked with one real company in a folder of its own.
- **The 40% exact-date threshold was not met (6% and 7%).** Of all 6,107 jobs 77% have an exact date, since employer boards give one. But most remote US jobs that match these two profiles are on Himalayas and Jobicy, whose dates count as approximate. Companies the user adds would raise the share; which ones is the owners' choice.
- Finding a board from a careers page (`docs/eval/careers-pages.txt`, 71 real companies): 31 found, the same as on 2026-12-22.
- A fresh install was rehearsed twice from the repository's files with `start.ps1`. The first time Setup couldn't be saved (P-171 to P-173). With the fixes it saved at once, and 60 matching jobs appeared by themselves within a minute of the refresh starting. On another new copy, nothing was searched during four and a half minutes with Setup open.
- **Workday gives only part of a board.** It refused requests with 429 on three employers' boards in a row, sometimes the first one. A closer look the same day showed a bot check, not a speed limit: requests 12 seconds apart were refused too. Nothing was done to get round it. See P-177 and D-121; what the app does about it since PR #50 was tested with recorded answers only, not against Workday.

### 2026-12-10 run notes
- Setup: a fresh data folder, the two starter profiles above, every source that needs no key turned on (the defaults), scraper plugin off, no contact email, no watched companies. One `employmentmaxxing refresh`: 15 searches, all `ok`, 1,461 jobs from 1,713 postings. Nothing used an account or key.
- **The 40% exact-date threshold was not met (0 of 1,461).** Exact dates come only from employer systems (ATS boards, JSON-LD careers pages) and USAJOBS. None of the six aggregator feeds put a direct employer-board link in its data (their links point at their own listing pages), so discovery (FR-303) found no boards to read, and no job was confirmed on an employer's site. This is a property of the sources, not a defect, and the threshold wasn't tuned to pass. What changes it: adding the companies you care about on the Companies page (their boards give exact dates and "confirmed" badges), a USAJOBS key, or the opt-in scraper plugin (LinkedIn's direct links often point at employer boards, which discovery then reads).
- Not re-run with keys or watched companies: that needs the owner's choices (which companies, whether to get keys).
