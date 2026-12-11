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
- **Tip:** docs-only or CI-only commits can include `[skip ci]` in the message to save Actions
  minutes (macOS minutes count 10x on a private repo).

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
  contractors, insurers); harder, often HTML/JSON-LD rather than a clean API.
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
- [ ] `sort=relevance` searches are the slow tail of AT-PERF-01 (about 200 ms locally against 20–70 ms
  for other sorts; 1.2 s on the shared Linux CI runner). The API p95 has read 158–330 ms on the
  owner's laptop against a 300 ms budget (PROGRESS.md, 2026-12-10).
- **Why:** search must stay quick as the job list grows; the budget margin is thin today.
- **Notes:** the cost is the bm25 subqueries joined to every match (`search/service.py`,
  `filters.sort == "relevance"`). Try ranking inside the FTS query with `ORDER BY rank LIMIT` before
  joining, or a two-pass top-N. Measure with `tests/perf` and the probe idea in D-075 (time each of
  the 200 queries, list the slowest).

### 3. Sources for the owners' fields (M per source)
- [ ] Hacker News "Who is hiring?" (monthly thread, free public API): posts usually come straight from
  founders and hiring managers. Parse company, role, location, remote and links from each top-level
  comment; the comment time is the posted date.
- [ ] Writing and content boards for the copywriter: shortlist with the owner, then add only those
  with a public feed or API and terms that allow it.
- [ ] USAJOBS and Adzuna are already built: the owners only need free keys (Setup page).
- **Why:** LinkedIn is where everyone applies; niche boards and direct posts have far fewer applicants
  per job.

### 8. Résumé and cover-letter versions in the tracker (M)
- [ ] A small local library of the user's files (kept in the data folder, included in backups, never
  uploaded anywhere). Each application records which versions it used (today `resume_version` is free
  text), opens them with one click, and Insights shows reply rates by résumé version.
- **Why:** the app already shows which sources get replies. Adding which résumé got replies tells you
  which one to send next.
- **Notes:** files are the user's own, so no sanitising of their content is needed, but never render them
  inline in the page; link to a download. Respect the secrets rules (no `.env` contents in backups
  already holds; keep it that way).

### 5. Hiring patterns per company (M)
- [ ] From history the app already keeps: how often a company posts the same title (evergreen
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

### C4. Release v1.0.0 (owner-led, S)
- [ ] Fresh install on the owner's Windows machine and the copywriter's Mac using only the
  launchers (README "Quick start"), then tag `v1.0.0` and move the CHANGELOG "Unreleased" section
  under it (ACCEPTANCE §6).

---

## Priority 2: after the items above

### 1. Add a company by its website (M)
- [ ] Type `globex.com`: the app fetches the home page (SSRF-guarded), follows its "Careers"/"Jobs"
  link, and runs normal detection there. Works in bulk add too.
- **Why:** people know company names, not which job-board system they use; this is what makes a 50-company
  watch list realistic. It follows the company's own links and never guesses slugs.

### 4. Faster alerts for top matches (S)
- [ ] Optional email within a couple of hours of a refresh finding a Strong match (reuse the digest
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

### Find up-and-coming companies in the owners' fields (idea, 2026-12-11)
- [ ] On request (a "Find new companies" button; perhaps on a schedule later), look through public
  lists and news (funding announcements, "companies hiring now" roundups, tech and marketing trade
  press) for companies growing in the owners' fields: security, engineering, ML/AI and data science
  for one owner; copywriting, advertising and marketing for the other. Show them as suggestions with
  where each one came from; the user picks which to watch, and adding one runs normal detection.
- **Why:** the watch list only grows from companies the owners already know or that other sources
  link to, and fast-growing companies are often the ones hiring most.
- **Open questions:** which sources are free and allowed to be read automatically (terms, rate
  limits); suggest only, or add automatically under a cap like `max_watched_companies`; how to match
  a company to the role profiles. Builds on item 1 (add a company by its website), since news names a
  company and its website, not its job-board system, and slugs are never guessed.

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
6. CI runs on the PR (Linux, Windows, macOS; `--ci`, so Q1–Q10). GitHub's macOS runners have often been
   unavailable ("job was not acquired"): that's capacity, not code; re-run later or check that the
   Linux and Windows reports pass (they're printed in the log on failure).
7. Tick the item here, merge, and start the next branch from `main`.
