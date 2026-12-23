# Roadmap: phase 2 (after v1)

v1 (milestones M0–M8) is built and merged; see `PROGRESS.md` for its gate reports and
`docs/DECISIONS.md` for every choice made along the way. This file is the plan for what comes
next, agreed with the owner on 2026-12-11. **Work top to bottom.** Tick an item (`- [x]`) and note
its PR when it merges.

Ground rules carried over from v1 (CLAUDE.md, SPEC): no auto-applying, no AI writing, nothing
leaves the computer except requests to job sources, real company slugs only from live detection,
strict CSP, every change through the milestone gate. Each item below is **one feature branch and
one pull request** (see "How to work" at the end).

Sizes: S = an afternoon, M = a day or two, L = several days.

---

## Priority 1: cleanups and the features the owner ranked first

### C1. Rename a company (S)
- [x] Companies page: edit a watched company's display name; search, tracker snapshots and the
  digest use it. (PR #2, D-080.)
- **Why:** boards that don't report a company name (Oracle, Workday) leave the board's short code as the name (e.g. `acme` instead of "Acme Inc").
- **Notes:** rename only `Company.name`/`company_key`; jobs keep their `company_name` unless the user
  chooses "also update existing jobs". Test with a watched Oracle company.

### C2. Update GitHub Actions versions (S)
- [x] Bump `actions/checkout`, `actions/upload-artifact` and `astral-sh/setup-uv` to releases that
  run on Node.js 24 (CI warns that Node.js 20 is deprecated). Check each action's release notes for
  the current major version; don't guess. (PR #3, D-081.)
- **Why:** removes the warnings before GitHub stops running Node 20 actions.
- **Tip:** docs-only or CI-only commits can include `[skip ci]` in the message to save time. (The
  repository has been public since 2026-12-17, so GitHub's runners no longer cost minutes, D-104.)

### 6. "Today" page (M)
- [x] A home page for the daily grind: new Strong/Good matches to triage (link into triage), follow-ups
  due today or overdue, upcoming interviews (from tracker next actions), and a daily goal
  ("3 of 5 applications") set in Settings, with a short streak. (PR #4, D-082.)
- **Why:** job hunting is tiring mostly because you have to decide what to do every day. One page that says
  what's next keeps momentum over weeks.
- **Notes:** reuse the follow-up banner, saved-search "new" counts and tracker queries; no new data
  needed except the goal setting. Add it to the nav and make `/` open it once setup is done.
  E2E + axe on the new page in all four themes.

### 2. More company job-board systems (L, one PR per system)
- [ ] Recruitee, BambooHR, Teamtailor, Jobvite: public JSON or feeds; the quicker wins.
  - [x] BambooHR (PR #5, D-083).
  - [x] Teamtailor (each company's public `jobs.rss`; PR #9, D-086).
  - [x] Jobvite (public careers pages; PR #10, D-087).
  - [ ] Recruitee last: from 10 February 2027 its Careers Site API needs a token from each company
    and its XML feed is for job-board partners (D-083). Revisit once that change is live.
- [ ] iCIMS, Oracle Taleo, SAP SuccessFactors: the big enterprise systems (hospitals, universities,
  contractors, insurers); harder, often HTML/JSON-LD rather than a clean API. The owner confirmed
  them on 2026-12-17, after Superpath and a click-through of what changed since patch round 3.
  **On hold (owner, 2026-12-21, D-106):** none of the 72 careers pages measured in `docs/eval/` use
  them (Comeet, twice, and Gem were the only unsupported systems). Build one when a "Not supported
  yet" row in the owners' own bulk adds names it.
- **Why:** many employers post only on their own system. Those jobs appear there first, with real
  dates, and many never get paid placement on LinkedIn. Applying in the first day or two is one of
  the few things that reliably helps.
- **Order:** let the owners' bulk-add results decide: every "Not supported yet" row names a system.
  Without that data, start with the quick wins.
- **How:** follow `.claude/skills/add-source-connector` (Oracle, D-076, is the most recent worked
  example: `connectors/ats/oracle.py`, `tests/integration/connectors/test_oracle.py`). Record fixtures
  with `.claude/skills/record-test-fixture` from a real public board the owner names or detection
  finds; anonymise to Acme/Globex/Initech/Umbrella. Remove the system from `UNSUPPORTED` in
  `match/ats_urls.py`. Check each system's terms and politeness before shipping (`docs/SOURCES.md`).

### C3. Faster relevance sorting (M)
- [x] `sort=relevance` searches are the slow tail of AT-PERF-01 (about 200 ms locally against 20–70 ms
  for other sorts; 1.2 s on the shared Linux CI runner). The API p95 has read 158–330 ms on the
  owner's laptop against a 300 ms budget (PROGRESS.md, 2026-12-10).
- **Why:** search must stay quick as the job list grows; the budget margin is thin today.
- **Notes:** the cost is the bm25 subqueries joined to every match (`search/service.py`,
  `filters.sort == "relevance"`). Try ranking inside the FTS query with `ORDER BY rank LIMIT` before
  joining, or a two-pass top-N. Measure with `tests/perf` and the probe idea in D-075 (time each of
  the 200 queries, list the slowest).
- **Done** (PR #15, D-091): the ranked query starts from the full-text index and ranks only jobs that
  pass the filters; relevance p95 on 50,000 jobs went from 194 ms to 99 ms.

### 3. Sources for the owners' fields (M per source)
- [x] Hacker News "Who is hiring?" (monthly thread, free public API): posts usually come straight from
  founders and hiring managers. Built 2026-12-21 (PR #35, D-108): the newest thread once a day, keeping
  only posts that name a role from a profile's titles (21 of December's 229 for the four starter
  profiles), one posting per post titled with that role, `approx` dates, and only kept posts' board
  links reach discovery. On for every profile unless its "Read Hacker News's…" box is unticked.
  The owner may prefer keeping every post instead; that's a small change in `fetch` (D-108).
- [x] Writing and content boards for the copywriter: shortlist with the owner, then add only those
  with a public feed or API and terms that allow it. Superpath added (PR #27, D-099).
  - Shortlist researched 2026-12-11: `docs/research/copywriting-sources.md`. Superpath's job-board
    RSS feed is the one strong candidate. The owner chose it on 2026-12-17: build Superpath only.
- [ ] USAJOBS and Adzuna are already built: the owners only need free keys (Setup page).
- **Why:** LinkedIn is where everyone applies; niche boards and direct posts have far fewer applicants
  per job.

### 8. Résumé and cover-letter versions in the tracker (M)
- [x] (PR #44, D-116) A small local library of the user's files (kept in the data folder, included in backups, never
  uploaded anywhere). Each application records which versions it used (`resume_version` was free
  text), opens them with one click, and Insights shows reply rates by résumé version.
- **Why:** the app already shows which sources get replies. Adding which résumé got replies tells you
  which one to send next.
- **Notes:** files are the user's own, so no sanitising of their content is needed, but never render them
  inline in the page; link to a download. Respect the secrets rules (no `.env` contents in backups
  already holds; keep it that way).

### 5. Hiring patterns per company (M)
- [x] (PR #43, D-115) From history the app already keeps: how often a company posts the same title (evergreen
  roles), how long its jobs stay open, and how often it reposts. Show it on the company row and the job
  page ("posts this role about monthly", "usually closes in ~3 weeks").
- **Why:** it saves time to aim effort at roles that are really being filled; the Real Job Score covers
  one job, this covers the company's habits.
- **Notes:** pure queries over `job`, `posting` and `job_event`; no new sources. Say how many jobs a
  pattern is based on, and stay quiet below a minimum (like Insights' "fewer than 5" rule).

### 11. Salary ranges by role and city (M)
- [x] (PR #11, D-088) From postings with salary data, show typical ranges for a title family and metro (with the count
  behind each), on Insights and as a hint on job pages ("this one pays below the usual range").
- **Why:** you know what to ask for, and can skip underpaying roles early. Many US states now require
  pay ranges in postings, so the data keeps growing.
- **Notes:** reuse `normalize/salary.py` and the metro list; exclude `predicted` salaries or label them;
  never show a range from fewer than 5 postings.

### C5. Keep data safe across new versions (S, added 2026-12-21)
- [x] (PR #36, D-109) The app backs up the database before an update changes it and puts it back if
  the update fails; one automatic backup a day while it's open; each kind of backup keeps its own
  newest few; an optional second folder (OneDrive, a USB drive) gets a copy of each. A test applies
  every migration to filled tables and fails if a row or value is lost. The owner chose to keep the
  app local, one copy per person, refreshing only while open.

### C4. Release v1.0.0 (owner-led, S)
In this order:
- [x] **Live source check** (2026-12-23, results in `docs/LIVE_CHECK.md`): every source that needs no key,
  against the real sites. Adzuna and USAJOBS weren't checked, since they need a key, and Workday
  gives only part of a board (P-177, D-121). It and a rehearsed install found P-171 to P-175, fixed in PR #49.
- [ ] **Clear out the testing copy** on the owner's computer: the old data folder, or a new install
  would carry on with it, and old copies of the code.
- [ ] **Fresh install on the owner's Windows machine** from GitHub's ZIP, using only the launcher
  (README "Quick start"), then the technical script of ACCEPTANCE §6. Turn on alerts or the daily email
  and check that one arrives: no email has gone through a real mail server yet.
- [ ] **A green macOS run** of the code to release, before the Mac install: Actions > CI > Run workflow >
  macos-latest, if no pull request since PR #47 had one (GitHub had no Mac free for it).
- [ ] **Fresh install on the copywriter's Mac**, the same way, then the non-technical script of
  ACCEPTANCE §6 (no terminal, 15 minutes at most).
- [ ] Fix what those two find.
- [ ] **Release:** version 1.0.0 in `pyproject.toml`, the CHANGELOG's "Unreleased" section under
  v1.0.0, then the `v1.0.0` tag and a GitHub release.

---

## Priority 2: after the items above

### 1. Add a company by its website (M)
- [x] (PR #45, D-117; 27 of 71 real companies found from the home page alone, 1 before.) Type `globex.com`: the app fetches the home page (SSRF-guarded), follows its "Careers"/"Jobs"
  link, and runs normal detection there. Works in bulk add too.
- **Why:** people know company names, not which job-board system they use; this is what makes a 50-company
  watch list realistic. It follows the company's own links and never guesses slugs.

### 12. Claude board finder (M, added 2026-12-16)
- [x] (PR #19, D-094; measured on 71 careers pages in PROGRESS.md.) When adding a company by its careers page finds no board, an optional "Ask Claude to look for
  the board" runs a small agent on the Anthropic Python SDK: it opens the company's own pages and
  checks candidate board links against the boards' APIs, within hard per-run and monthly spending
  caps. Off by default; needs the owner's own Anthropic API key. D-094, `docs/BOARD_FINDER.md`.
- **Why:** P-021 (most careers pages hide their board), and the owner's own SDK experience. The
  one exception to "nothing leaves the computer": careers pages go to Anthropic while it's on.

### 4. Faster alerts for top matches (S)
- [x] (PR #46, D-118) Optional email within a couple of hours of a refresh finding a Strong match (reuse the digest
  mailer, with its own on/off and a per-day cap).
- **Why:** the early-applicant advantage, without keeping the app open.

### 9. Contacts and referrals per company (M)
- [x] (PR #12, D-089) People you know at a company, recruiters you've talked to, and whether you've asked for a
  referral; shown on the company row and the application drawer. Local only.
- **Why:** a referral is widely considered the biggest single boost to getting an interview.
  Tracking contacts at watched companies makes asking a habit.

---

## Ideas for later (not scheduled)

Noted so they aren't lost; not agreed or sized yet. Talk them through with the owner before starting.

### Automated security scanning, with the fixes written up (idea, 2026-12-22)
- [ ] Scan the app's code and its dependencies automatically on GitHub, on every pull request and on a
  schedule, and publish a write-up of what was found and how it was fixed.
- **What exists already:** ruff's security rules (`S`) and `pip-audit` run in the quality gate, on this
  machine and in CI, so a change with a simple mistake or a known-vulnerable package fails. Nothing
  warns about a package between changes, and no tool follows data through the code.
- **To settle first:** which tools (they must be free for a public repository), what blocks a merge, and
  where the write-up lives. The code review's findings and fixes in `docs/PROBLEMS.md` are material for it.

### Find up-and-coming companies in the owners' fields (idea, 2026-12-11; brainstormed 2026-12-11)
- [ ] A rundown of companies that are hiring hard right now, or are newly successful and still hiring,
  in the owners' fields (security, engineering, ML/AI and data for one owner; copywriting, advertising
  and marketing for the other): for each, *why* it's listed and its open jobs that match the profiles.
  Not "they're growing" in general: the point is a short list worth watching or applying to this week.
- **Signals, cheapest and most trustworthy first:**
  1. *Hiring momentum from data the app already collects* (recommended first; no new source, no
     terms to check): new jobs per company in the last 3 weeks against its usual rate, how many match
     the profiles, and how a watched board's size changes between refreshes. Covers watched and
     discovered companies and every company that keyword sources (Adzuna, Remotive, USAJOBS…) turn up.
     Shares its history queries with item 5 (hiring patterns), so build them together or right after.
  2. *Companies the sources keep mentioning that you don't watch:* many recent matching jobs from
     one company across job boards, with its own board found by discovery; a "Watch" button away.
  3. *Funding news:* public funding filings (the SEC's EDGAR Form D list is free, official and
     dated) and funding-news RSS feeds. A company that just raised money usually hires over the next
     months. Needs name-to-website matching and item 1 (add a company by its website), since a filing
     names a company, not its job board; slugs are never guessed.
  4. *Hacker News "Who is hiring?"* (item 3): a company posting there month after month is hiring
     steadily; a first-time poster with several roles is often a young company that just raised.
  5. *A warning, not a reason:* public layoff notices (state WARN lists) mark companies that are
     cutting, so a "rising" label isn't shown for them.
- **How it could look:** a "Hiring now" tab on the Companies page (and a short "Companies hiring
  fast" card on Today) rather than a news page: each company with its reason in numbers ("14 new
  jobs in 3 weeks, usually 3; 5 match your profiles"), where each signal came from, its matching open
  jobs, and Watch / Ignore. A weekly digest section could repeat the top few.
- **Open questions:** thresholds that avoid noise from big companies that always post a lot (compare
  a company with its own history, not with others); whether funding sources' terms allow automatic
  reading; suggest only, or add automatically under a cap like `max_watched_companies`.
---

## Not planned

Auto-applying (never). AI writing (a v1 non-goal; revisit only if both owners ask, since it would
send résumés to an outside service). Browser pop-up notifications (the email covers it). Phone access
over the network (would open the local app to the network).

---

## How to work in phase 2

1. Start from an up-to-date `main`: `git switch main && git pull`.
2. One branch per item: `git switch -c phase2/<short-name>` (e.g. `phase2/today-page`).
3. Build it with tests (every behaviour tested; skills in `.claude/skills/`), update `docs/DECISIONS.md`,
   `CHANGELOG.md` (Unreleased) and the README where users would notice.
4. Run the full gate: `uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone 8`.
   Add the result to `PROGRESS.md` under "Gate reports".
5. Commit with the attribution trailer; **push and open the PR only when the owner says so**
   (the `ship-roadmap-item` skill walks through steps 3 to 7). The
   GitHub CLI isn't installed on the owner's machine: PRs are opened in the browser (the built-in
   browser pane is signed in to GitHub).
6. CI runs on the PR on Linux, Windows and macOS (`--ci`, so Q1–Q10; free, as the repository is
   public: D-104). GitHub's macOS runners are sometimes unavailable ("job was not acquired"): that's
   capacity, not code; re-run the job later. If CI can't run at all, run the Linux gate in WSL:
   `wsl -d Ubuntu -- bash <repo>/.claude/skills/milestone-gate/scripts/linux_gate.sh <branch>`.
7. Tick the item here, merge, and start the next branch from `main`.
