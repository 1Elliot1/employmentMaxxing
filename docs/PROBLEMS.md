# Known problems

Bugs and rough edges found while using the app, kept here so they can be fixed in batches ("patch
rounds") instead of interrupting roadmap work. Pick any open item, fix it on a branch with its test,
then move it to **Fixed** with the PR number. Number new items from P-178 (P-177 is the highest so far).

**Kind:** *bug* = something is wrong or untrue; *UX* = it works but is confusing or awkward.
**Size:** S = under an hour or so; M = a few hours.

## Open

Found 2026-12-17 in a fifth click-through, the first as the security engineer (P1): a fresh install
with both security profiles, New York and Remote (US), a 24-hour refresh; six careers pages through
"Add several companies at once"; Refresh now; Search; a Chainguard job's page; Mark applied; the
Tracker; Insights; Sources; People. P-046 and P-049, from the same run, are fixed (see Fixed).

### Bugs

- **P-177 · Bug · M · A company on Workday comes in only partly.** Found 2026-12-23 in the live source
  check: 97 and later 58 of 497 jobs, 0 of 219, 44 of 279 on three employers' boards. It looked like a
  speed limit, but the 429 carries `cf-mitigated: challenge`: a bot check that asks for a browser with
  JavaScript and cookies. It isn't about pace: after 38 minutes without a request the first one was
  refused, and three of five sent 12 seconds apart. `robots.txt` allows the public job pages and names a
  list of all jobs (`siteMap.xml`), but the one request for that list met the same check.
  The app must not try to get round it (SPEC section 13 rules out CAPTCHA solving). Today it doesn't
  recognize the check, tries again up to three times and reports "rate limited". **Idea:** treat it like a
  block page (SPEC section 11: stop, rest 24 hours), without retries, say so on Sources and Companies, and
  link to the employer's own page. Whether to keep Workday at all is the owner's call.
- **P-176 · Bug · S · A hidden employer's description becomes a real company's name.** Found 2026-12-23
  in the live source check. Superpath lists some jobs under a description instead of a name, such as
  "<City>-based Marketing Company (R-20325)". When such a job links to the employer's own board, the
  board joins the watch list under that description, because `is_placeholder` doesn't recognize it.
  "Rename" on the company's row works around it. **Idea:** treat "...-based ... Company" as a stand-in,
  and prefer the name the board itself gives.

Found 2026-12-22 in an independent code review of `ingest/` and its tests (area 1 of the review under
"Due eventually" in `PROGRESS.md`), by a session that didn't write the code. Each one was reproduced
with a throwaway script, mocked answers and a temporary data folder. The eight that blocked v1.0.0
(P-057 to P-061 and P-070 to P-072) are fixed (see Fixed); the rest can wait for a patch round.

- **P-064 · Bug · S · A refresh across midnight UTC at a month's end uses up the new month's calls.**
  `save_budget` (`ingest/budget.py:69-80`) writes the old month's count under the new month: with 195
  of Adzuna's 200 calls used on December 31, January started with 3 left. The daily count does the same
  each midnight. Fix: carry over only the calls made since the new period began.
- **P-066 · Bug · S · The "nothing changed" shortcut (ETag, FR-206) never helps, and fails if used.**
  Its memory lives in the HTTP client, and every refresh makes a new one
  (`ingest/refresh_manager.py:198`), so every board is downloaded in full each time. If a compressed
  answer were ever replayed (`ingest/http.py:186-188`), it would raise a decoding error, since the saved
  copy is already unpacked but still marked as compressed. Its test uses an uncompressed answer. Fix:
  drop the encoding and length headers from the saved copy, and keep the cache between refreshes, or
  remove it.
- **P-069 · Bug · S · One failed start of the E2E demo server fails 60 tests and hides why.** Probably
  what happened in the gate run of 2026-12-21 (60 of 72 failed). Exactly 60 of the 72 tests use the
  shared `demo_server` (`tests/e2e/conftest.py:110`). pytest tries it once and repeats the failure for
  every test that uses it: making only that start fail gave the same 60 errors and 12 passes. That run's
  output is gone, so this isn't proven. A full output pipe is ruled out, because the server's output is
  discarded (lines 80-81), and so is the reason it didn't start. Fix: send the output to a file in the
  data folder, put its last lines in the "did not start" error, and try once more on a new port. If it
  comes back, "errors" from the first test point to this; "failed" after some passes points to the
  server or the browser stopping midway.

- **P-074 · Bug · S · Rate limits can keep some searches from ever running.** Queries skipped because
  the source said "too many requests" count as done when the next starting point is saved
  (`ingest/orchestrator.py:499-505`). With six queries and a limit at the third, three refreshes in a
  row ran only the first two. Affects sources with a call budget. Fix: don't count those skips.

Found 2026-12-22 in area 2 of the same review: backups, restore, "Delete all data", start-up and
updates, the scheduler and `db/`. Reproduced the same way, on Windows. The ones that could lose
data are fixed (see Fixed); the rest can wait for a patch round.

- **P-086 · Bug · M · A restore or "Delete all data" doesn't stop the app's other work.** They only
  check whether a refresh is running at that moment (`web/routes/settings_page.py:248`, `:341`). With
  something writing in the background, 12 of 15 restores failed with a general error page (nothing was
  lost), and a scheduler tick during a restore started a refresh. The board finder and a bulk add aren't
  checked either. Fix: one lock that holds back new work and waits for what's running, or says why not.
- **P-091 · Bug · S · A restore resets the board finder's monthly spend.** It's kept only in the
  database (`agent_run`), so with $1.90 of $2.00 spent, restoring an older backup makes it 0 and the
  limit can be spent again. Fix: carry this month's rows over.
- **P-092 · Bug · S · A clock that was once ahead stops automatic refreshes.** `next_refresh_at`
  (`scheduler.py:61-64`) trusts a last refresh in the future: after one a year ahead, the next was due in
  December 2027. Refresh now corrects it. Fix: treat a time later than now as due.
- **P-095 · Bug · S · Local times are an hour off across a clock change.** With the time zone left on
  "local", today's offset is used for every date (`runtime.py:48`, `clock.py` `local_timezone`): 00:30 on
  October 20 in New York reads as 23:30 on October 19 in December. Choosing the zone by name in Settings
  avoids it. Fix: use the system's named zone.
- **P-096 · Bug · S · `config.toml` in another encoding gives a traceback.** Saved as UTF-16 (what
  Windows PowerShell's `>` writes) or an older Windows encoding, the app exits with `UnicodeDecodeError`
  (`config.py` `load_settings`). Fix: catch it and say to save the file as UTF-8.

Found 2026-12-22 in area 3 of the same review: `web/` (routes, templates, `app.js`, security checks) and
the Tracker, Search, Triage and People code behind it. Reproduced the same way, on Windows, with a
headless browser where the page itself matters; an entry says so where a part was only read. P-097 to
P-101, which lost or changed what the user entered, are fixed (see Fixed); the rest can wait for a patch
round.

- **P-114 · Bug · S · Imported applications without a date count as not sent.** Three rows imported as
  Applied, Interview and Rejected showed in Insights as "3 saved but not sent" and are left out of every
  rate (`tracker/csv_io.py:407`); the import report doesn't mention it. Fix: say how many rows lack a
  date and why it matters, and word the Insights line by status.
- **P-116 · Bug · S · A large tracker export can't be imported again.** Each row holds the description
  twice, as text and HTML: about 13 kB with a 6,400-character description, so some 800 applications pass
  the 10 MB import limit (`tracker/csv_io.py:41`) and the app refuses its own file. Fix: raise the limit
  well above what an export can reach, or leave the HTML copy out.
- **P-117 · Bug · S · The YAML editor crashes on a file not saved as UTF-8.** `load_profiles` copes with a
  file in an older Windows encoding, but the editor reads it again as strict UTF-8
  (`web/routes/profiles.py:93`) and answers 500, although other pages send the user there to fix it. Fix:
  fall back to the Windows encoding, or replacement characters, and show the reason.
- **P-119 · Bug · S · The date a referral was asked is tomorrow in the evening.** `contacts.py:97` and
  `:111` take the date in UTC, so 8:30 pm on December 9 in New York is recorded as December 10. Fix: use
  the date in the user's time zone.
- **P-120 · Bug · S · No test covers skipping Applied in the Tracker.** D-053 says that moving a saved job
  straight to Interviewing, or any later status, records the applied date and a fresh snapshot
  (`tracker/service.py:228`). It works, but with that rule cut down to Applied alone, the web, tracker,
  import, triage, Today and Insights tests all still passed. Fix: test each status in `SENT_STATUSES`,
  and that Withdrawn sets no date.

Found 2026-12-22 in area 4 of the same review: `agent/`, the Claude board finder, its limits and caps,
with its web page and the `find-board` command. Reproduced on Windows with a scripted stand-in for Claude
and mocked pages: no real search was run and nothing was spent. P-121 to P-123 break the promise that a
search never costs more than the limits. They no longer block v1.0.0 (owner, 2026-12-23: the spending
limit in the Anthropic Console is the hard stop). They and the rest can wait for a patch
round.

- **P-121 · Bug · M · The size estimate is too low for non-Latin pages, so a search can pass its limit.**
  The company check says a search costs "never more than" the limit per company. Before
  each call the app counts one token per three characters (`agent/board_finder.py:167`), meant to err
  high, but Japanese or Chinese text and percent-encoded links are much denser. Four Japanese pages with
  80 such links each: the last call was estimated at 41,652 tokens. At one token per character (assumed,
  not measured with the API) it is 124,956, and the run costs $0.66 with a $0.50 limit; at 1.5 characters
  per token it stays within. The monthly limit uses the same estimate. Fix: ask the API's free token
  counting endpoint before each call, or count from UTF-8 bytes and scale by the usage the last call
  reported.
- **P-122 · Bug · S · `find-board` goes on after calls that time out, and never counts them.**
  A call that times out may still be billed, but is recorded as $0.00, and only the monthly
  limit stops the list (`cli_agent.py:135`), so that limit never moves. Five pages with every call timing
  out made five calls and ended with "Claude cost $0.00 in all". `docs/BOARD_FINDER.md` accepts one such
  call, not one per page; in the web app it is one per click. Fix: record a timed-out call at its worst
  case, and stop the list after an API error.
- **P-123 · Bug · S · A busy database loses the cost of a paid call.** `record_usage`
  (`agent/spend.py:52`) tries once for 5 seconds, and a big refresh can hold the lock that long (P-070).
  With the database locked for 11.5 seconds, a call worth about $0.28 ended the search with "database is
  locked", and the month's spend still read 0. `finish_run` doesn't save the cost either. Fix: retry the
  write, keep the unsaved amount in memory, count it in `month_spent`, and let the search go on.
- **P-124 · Bug · S · Two searches at once can pass the monthly limit.** "One at a time" holds only
  inside the running app, so `find-board` in a terminal runs beside it, and `month_spent_micro_usd`
  (`agent/spend.py:20`) counts only calls that have finished. With a $0.10 monthly limit, two runs
  started together ended the month at $0.18. Fix: save each call's reservation in its `agent_run` row
  before sending it, in the same transaction as the check, then replace it with the real cost.
- **P-125 · Bug · S · A confirmed board is dropped when a search stops early.** When a limit, the
  eight-call maximum or an API error ends the run after `check_board_link` has confirmed a board
  (`agent/board_finder.py:229`), the result has no board and no Watch button, only a line in the folded
  steps ("Acme, 4 open jobs"). The user has paid for it. Fix: offer the boards in `toolbox.confirmed`,
  saying that Claude hadn't finished checking that it's the right company.
- **P-126 · Bug · S · An unexpected answer ends a paid search.** `ToolBox.run` says it never raises, but
  only the app's own errors are caught (`agent/tools.py:289`). A job board that answers with a web page,
  damaged compression, and links like `http://[acme]/jobs` each stopped the run with an error after money
  was spent; `acme..example` does the same through P-065. In `find-board` the whole list ends. The causes
  were P-057 and P-065, both fixed since. Fix: catch any other exception there, log it and give Claude a tool error.
- **P-128 · Bug · S · Leaving or reloading Companies loses a paid search's result.** The page always
  starts with an empty result area (`web/templates/pages/companies.html:19`) and never asks whether a
  search is running or has just finished, though the app still has the answer. The user would pay for the
  same search again. Fix: show the current or last search there when the page loads, and keep polling
  while it runs.
- **P-129 · Bug · S · A wrong API key or no credit reads as "didn't answer".** Every failure gets "The
  Anthropic API didn't answer." and a class name such as (AuthenticationError)
  (`agent/board_finder.py:128`), also when the API said "Your credit balance is too low". Fix: separate
  messages for a refused key, no credit or a spending limit at Anthropic, too many requests, and no
  connection.
- **P-130 · Bug · M · Tests miss five of the finder's spending rules.** Each was broken in memory and all
  89 board finder tests still passed: no automatic retries (two retries mean up to three requests for one
  recorded call), the 60,000-token limit in a real run, a run's own spend counting toward the month,
  spend saved between calls, and a failed search letting the next one start
  (`tests/integration/test_board_finder.py`). Fix: a test for each.
- **P-134 · Bug · S · Another company's board can come without a warning.** Any board link on any page
  that Claude opened counts as seen on the company's pages (`agent/tools.py:332`), and Claude may open
  partners' sites. Acme's page linked a partner whose page linked Globex's board: the result was "found",
  without the "guessed" note, and the name check from P-038 isn't applied here. Fix: count only boards
  seen on the company's own domain, and show the P-038 warning here too.
- **P-135 · Bug · S · A board reached by redirect is called a guess.** When the company's "Open
  positions" link redirects to its job board, the final address isn't added to the boards seen
  (`agent/tools.py:291`), so the page says Claude guessed the link from the company's name. Fix: add
  `page.url` when it is a board link.
- **P-136 · Bug · S · A front page is refused over a trailing slash.** `normalize_url`
  (`agent/tools.py:82`) treats `https://acme.example` and `https://acme.example/` as different, so Claude
  can be refused the start address itself, and each refusal costs a paid step. Fix: turn an empty path
  into `/`.
- **P-137 · Bug · S · Settings accepts a limit too low for any search.** The limit per company may be
  $0.05 and the monthly one $0.10 (`config.py:191`), but the first call with Claude Opus 5.5 alone
  reserves about $0.09. At $0.05 every search stops at once with a message that reads as if money had
  been spent. Fix: refuse a limit below the chosen model's first call, or say that it is too low for that
  model.
- **P-138 · Bug · S · Turning the finder off doesn't stop a running search.** The key and limits are read
  once, when the run starts (`agent/manager.py:131`), and the page has no Stop button. Turned off during
  the first call, the run made two more paid calls. Fix: check `finder_ready` and the current limits
  before each call, and add a Stop button.
- **P-139 · Bug · S · A brief overload at Anthropic ends a paid search.** Retries are off because a call
  that times out may be billed (`agent/manager.py:68`), but that also covers 429 and 529, where the
  request was turned away. Fix: retry those two once or twice after the wait the API asks for; keep
  timeouts without a retry.
- **P-141 · Bug · S · `find-board --file` crashes on a list not saved as UTF-8.** Only `OSError` is
  caught (`cli_agent.py:44`), and Windows PowerShell's `>` writes UTF-16. Fix: catch `UnicodeDecodeError`
  too and say to save the file as UTF-8.

Found 2026-12-22 in area 5, the last of the same review: `scoring/`, `match/` and `normalize/`.
Reproduced on Windows, most through a fake job board, scoring and Search. The four that blocked v1.0.0
(P-142 to P-145) are fixed (see Fixed); the rest can wait for a patch round. Titles, places, pay, type
and years are worked out only when a posting is new or changes, so a fix to any of those must also raise
`RULES` in `ingest/store.py`: every posting is then worked out again when its source is next read (D-112).

- **P-155 · Bug · S · Companies without Latin letters in their name are merged.** `company_key` drops
  everything outside ASCII (`normalize/company.py:46`), so all such names get the same empty key. Remote
  Copywriter jobs from two such companies became one, under the first one's name. The fix for P-072
  doesn't cover this. Fix: keep the letters of every script, and never match on an empty key.
- **P-156 · Bug · S · Descriptions the app never read count as very short.** Workday, BambooHR, Oracle,
  SmartRecruiters and Jobvite read the details only for matching titles, at most 50 per refresh, but Q1
  asks only whether the source has full descriptions in general (`scoring/service.py:49`). Such jobs lose
  5 points for "0 characters". Fix: leave Q1 out when the details weren't read.
- **P-157 · Bug · S · One listing with many places isn't a mass posting.** `_mass_locations` counts only
  each job's first place (`scoring/service.py:103`), so one listing with 16 Texas cities got no "Same job
  posted in many places". `docs/SCORING.md` says 15 or more places. Fix: count the distinct places of all
  open jobs with that title, or say there that one listing doesn't count.
- **P-158 · Bug · S · Workday links ending in `/apply` don't match their job.** The whole path goes into
  the key (`match/ats_urls.py:341`), so an Adzuna listing with such a link and the place "USA" became a
  second job; with the plain link it joined the first. Fix: drop `/apply` and what follows, as for Lever
  and Ashby.
- **P-159 · Bug · S · Some mistakes in `scoring.yaml` stop scoring.** An invalid file should only show a
  banner, but `.nan` and `.inf` pass as numbers (`scoring/weights.py:73`), and an impossible date raises
  an error that isn't caught. With `base: .nan` a refresh ended with ValueError and the new job had no
  score. Fix: refuse numbers that aren't finite, and catch `ValueError` too.
- **P-160 · Bug · S · Tests don't pin when titles match or when a job is in many places.** With the title
  threshold changed from 92 to 60 or to 99.5, or the 15 places to 5, all 439 scoring, matching,
  normalizing, ingest and liveness tests still passed. Fix: a table of title pairs that must and must not
  merge (`tests/unit/match/test_dedup.py`), and a test that 14 places don't count. The table is there
  since PR #40; the 14 places are still to do.

Found in the 2026-12-17 click-through above:

- **P-048 · Bug · S · Insights' source yield counts a new install's first refresh as a week's new
  jobs.** "New jobs a week" is the jobs first seen in the last 28 days divided by four
  (`insights.py`, `YieldRow.per_week`), however long the app has been collecting. An hour after
  setup it showed Himalayas 67.8 and Ashby 52.0 a week: all of it listings that were already up,
  read by the first refresh. Fix: divide by the time since the first refresh when that's under 28
  days, and leave the first refresh's backlog out of "new" (or say "since <date>"). **Owner,
  2026-12-21:** not important for now (D-106); left open.

### UX

- **P-047 · UX · S · Search's examples and Setup's source notes speak only to the copywriter.** The
  search box says `e.g. copywriter OR "content writer" -senior` and the tips end with `copywrit*`
  on every profile, the security ones included (`pages/search.html`). Setup describes Remotive as
  "writing and marketing categories" and Jobicy as "Content & Editorial and Marketing", so the
  security engineer can't tell which sources carry their jobs. Fix: examples from the profile on show (`"security engineer" OR
  "detection engineer" -manager`), and source notes that name both fields. **Owner, 2026-12-21:**
  not important for now (D-106); left open.
Also fine on 2026-12-17 (security engineer): Setup with two profiles, New York and Remote; the
scheduler's first refresh within a minute (23 s), shown in the header after a reload (it looks
once a minute); bulk add (3 watched; for Datadog, Cyera and Abnormal "No supported job board", since the board
can't be seen from their careers pages); 66 security jobs after Refresh now, Chainguard's 96 postings merged into 60 by
location; the job page (exact Greenhouse date, pay compared with the usual range, "On company
site", the referral prompt, the score's reasons); Mark applied to the Tracker with a follow-up a
week out; Insights' funnel and pay ranges; Sources; People with the referral date filled in.

*Corrected 2026-12-21:* this paragraph first said the board finder runs found no supported board
for Datadog, Cyera and Abnormal too. They didn't: the finder found Datadog on Greenhouse and
Abnormal on Ashby (`docs/eval/board-finder-2026-12-16*.md`); only Cyera uses a system the app
doesn't support (Comeet). The address check alone just can't see the other two boards.

### Checked and fine (2026-12-11)

Setup validation (the error is shown at the top and gets focus), Triage keyboard shortcuts, 404
pages, no browser-console or server errors, a real refresh of 7 sources (about 1,500 jobs in 45 s),
search relevance for the copywriting and security profiles, the Tracker board on a phone (it scrolls
sideways inside the board; the page doesn't), Insights, Settings and Backups. Duplicate jobs across
sources merge (FR-407): 10 real jobs were merged across aggregators (for example Vercel's Detection
& Response role from We Work Remotely, Jobicy and Himalayas), and no missed duplicates were found by
company name and title.

Also fine on 2026-12-16: Setup to Search with the profile applied, the saved search Setup made in
Today and Triage ("Job 1 of 54"), "Back to search" keeping the filters, the header after the
scheduler's refresh, and no browser-console errors under the strict CSP.

Also fine on 2026-12-17 (a fresh copywriter install with Superpath, PR #27): Setup lists Superpath
and ticks it; Search with the profile (70 of about 5,000 jobs); Today, Saved searches and Triage
agree (67, the saved search's score floor of 55 taking 3); the profile editor's Superpath box;
Sources' Superpath card (161 read); Add a company without a Claude key ("No supported job board was
found there", no finder offered); a Superpath job's page (its Location, Type and Salary lines, the
salary scored as structured, the approximate date). 89 of Superpath's 161 jobs merged with the
employer's posting, and where the board's date is newer the job says "Date refreshed".

## Fixed

Fixed in PR #49 (D-120, 2026-12-23), found by the live source check and by rehearsing a fresh install
with the Windows launcher for C4:

- **P-171 · Bug · S · A new install starts refreshing before Setup is done.** One minute after launch the
  scheduler searched for all starter profiles, whatever the user was about to pick.
  **Fixed:** the first refresh waits until Setup is saved.
- **P-172 · Bug · M · Saving fails while a big refresh is being scored.** Scoring all jobs was one
  transaction (54 seconds for 6,107 jobs), and other writes gave up after 5: "Save and start searching"
  answered with error 500, "database is locked".
  **Fixed:** scoring commits every 100 jobs and is about six times faster; a save waits up to 30 seconds.
- **P-173 · UX · S · An error message on a long page can't be seen.** It was at the top of the page, out
  of sight of the button that caused it, and the header's next update two seconds later wiped it.
  **Fixed:** it stays in view until the next action, and "isn't responding" goes away once the app answers.
- **P-174 · Bug · S · A source that stops halfway loses what it had sent.** A Workday board of 497 jobs
  said "too many requests" after 97, and all 97 were dropped.
  **Fixed:** they're kept, and nothing is closed on the strength of a partial read.
- **P-175 · Bug · S · A Jobvite company with a welcome page seems to have no jobs.** Its `/jobs` page is
  about the company, and the list is on `/search`. One of the boards the check discovered said 0 jobs and has 18.
  **Fixed:** when the first page lists no jobs, the search page is read too.

Fixed in PR #47 (patch round 8, D-119, 2026-12-23): 22 from the independent code review, and three found
while closing the ones about pages from outside (P-168 to P-170). File and line numbers are from before
the fix.

- **P-062 · Bug · S · A source that's off or paused is still asked for new boards.** Boards found
  through another source's links are fetched at once (`ingest/orchestrator.py:457-464`) without the
  checks a normal refresh makes. With Greenhouse turned off, and again while it had asked the app to
  wait five hours, the refresh still called it.
  **Fixed:** a board found that way is read only when its source is on and not waiting.
- **P-073 · Bug · S · A newly watched company's jobs get no score until the next refresh.** The fetch
  that follows watching (P-046) runs without scoring (`ingest/refresh_manager.py:202`), and any view
  with a minimum score leaves out jobs without one. So Search with no minimum shows them, but the saved
  searches Setup makes (score 55 and up) and Today don't, for up to 6 hours by default.
  **Fixed:** that fetch scores what it read, without the nightly pass.
- **P-078 · Bug · S · Watching a company whose source is off says its jobs are coming.**
  `fetch_companies` reports that it started (`ingest/refresh_manager.py:101-113`), but the refresh skips
  a source that's turned off: no request, no error.
  **Fixed:** both the single and the bulk add say the source is off, with a link to Sources.
- **P-079 · Bug · S · A queued company fetch wipes a refresh's error message.** If a refresh stops early
  while a newly watched company waits, the queued fetch replaces the state holding the error
  (`ingest/refresh_manager.py:189-195`), so it ends with no error to show.
  **Fixed:** the message stays until the next refresh starts.
- **P-089 · Bug · S · "Delete all data" can leave backups without saying so.** `rmtree` ignores errors
  (`data_admin.py:151`): with one backup open in another program, the page went on to Setup as if all
  was deleted, and the zip was still there. Copies in the copy folder also stay, which the page doesn't
  mention.
  **Fixed:** the page names each file that's still there, and says where the copies in the copy folder
  are.
- **P-090 · Bug (security) · S · A setup file can point the app at addresses on your own network.**
  `import_setup` keeps `ats_meta` as it comes (`data_admin.py:230`), and Oracle and Workday build their
  address from it without the check that guards other links (NFR-SEC-5). An Oracle company with host
  `127.0.0.1:9999` was requested on the next refresh. It takes a tampered file from someone else.
  **Fixed:** a source only contacts the hosts it declares, over https; anything else fails before a
  request is sent.
- **P-102 · Bug · S · Repeated edits or removals on People seem to do nothing.** The answer redirects to
  an address with a `#` part (`web/routes/people.py:49`); when it equals the one already open, the
  browser only scrolls. After removing Jo and then Kim, Kim stayed on the page, and pressing Remove
  again gave "error 404"; a second edit of one person left the old text. Renaming a company twice
  returns the same address too (`web/routes/companies.py:244`; not run in a browser).
  **Fixed:** when the target is the page that's open, the answer asks the browser to load it again
  (People, Companies, Resumes and cover letters); tested in a browser.
- **P-103 · Bug · S · Saved searches match every job once their profile is gone.** `matching_ids` treats
  a profile it can't find as no profile (`search/service.py:373`). After the profile was deleted, or the
  profiles file broken, a saved search went from 30 jobs to 98 and Triage queued 86, with no warning.
  The daily email uses the same lookup, and so do alerts (D-118): with the profile gone, an alert sent
  three jobs that had nothing to do with the search (tried 2026-12-23).
  **Fixed:** such a search matches nothing, on Search, in Triage, the daily email and alerts. Search and
  Saved searches say why, and deleting a profile first names the searches that use it.
- **P-104 · Bug · S · Cards and Triage open the closed listing after a repost.** `source_links` keeps
  the oldest posting per source and ignores `closed_at` (`web/cards.py:131`), so a job closed and posted
  again on the same site opens the dead listing; the job page and the Tracker open the new one.
  **Fixed:** an open listing comes before a closed one from the same kind of source, in the email too.
- **P-105 · Bug · S · Holding a Triage key acts on job after job.** The shortcut handler never checks
  `event.repeat` (`web/static/js/app.js:235`). Holding `d` for about a second dismissed all 19 jobs in a
  queue; `a` would mark each one applied.
  **Fixed:** a key held down acts once. `j` and `k` still skim through the queue.
- **P-106 · Bug · S · The YAML editor never shows what is wrong.** It answers 400
  (`web/routes/profiles.py:110`), which HTMX doesn't put on the page, so the user sees only "Something
  went wrong (error 400)". The board finder's start route does the same with its messages
  (`web/routes/board_finder.py:72`; read, not run). The test reads the 400 answer itself, so it can't
  notice.
  **Fixed:** both answer 200, so the message shows; tested in a browser.
- **P-107 · Bug · S · Clearing "Applied on" says "Saved." but keeps the date.** `_apply_fields` ignores
  an empty date (`tracker/service.py:375`), so after a mistaken Mark applied, set back to Saved, the job
  still counts in today's goal; only deleting the application undoes it. The JSON API ignores a null
  date too.
  **Fixed:** the date is cleared. While the status still says it was sent, saving is refused with the
  way to undo it: set the status back to Saved.
- **P-108 · Bug · S · Jobs in many cities refuse every edit in the Tracker.** The snapshot keeps all the
  locations at any length, and saving then applies the 300-character limit to that untouched text
  (`tracker/service.py:412`): with 22 cities, a note couldn't be saved. Over-long titles and links meet
  the same check.
  **Fixed:** only what the user changed is checked; the rest stays as it was.
- **P-109 · Bug · S · Setup turns sources back on after any mistake.** When the form comes back with an
  error, only the profiles, email and locations are kept (`web/routes/setup.py:170`). All 19 sources
  were ticked again after being unticked; the remote preference, refresh interval and scraper tick go
  back too, and typed keys are cleared.
  **Fixed:** everything comes back as it was sent, with a line about keys.
- **P-110 · Bug · S · "Nothing was saved" appears after settings were saved.** `config.toml` is written
  before the password is checked (`web/routes/settings_page.py:200`; Setup does the same with keys,
  `setup.py:151`). With a rejected password, the new daily goal was in the file and takes effect at the
  next start. `test_wizard_errors_change_nothing` never looks at `config.toml`.
  **Fixed:** both check the secrets first, and the tests compare `config.toml`.
- **P-115 · Bug · S · Setup resets a custom refresh interval to 3 hours.** Settings accepts 1 to 168
  hours, but Setup lists only 3, 6, 12 and 24 (`web/routes/setup.py:57`). With 48 set, no option is
  selected, so a browser sends the first, 3 (standard behaviour, not run).
  **Fixed:** an interval set in Settings is one of Setup's choices.
- **P-118 · Bug · S · Page 2 of a saved search marks old jobs as New.** The page links leave out `saved`
  and `new_since` (`web/templates/partials/results.html:16`), so the badge falls back to "not opened
  yet": page 1 said "0 new", and page 2 marked all 25 jobs New.
  **Fixed:** the page links carry `saved` and `new_since`.
- **P-127 · Bug · M · A small, badly formed page can keep the finder busy for minutes or hours
  (security).** Python's HTML parser gets very slow on unfinished tags, and `digest_page`
  (`agent/tools.py:183`) parses up to 5 MB with no time limit. With Python 3.12.5, 25 kB of repeated
  unfinished `<a` tags took 16.5 seconds, and 80 kB of repeated `<!--` took 5.1 seconds, four times as
  long for each doubling. Until it ends, every new search is told that Claude is already looking.
  `scan_page`, which reads every careers page without Claude, has it too (timed 2026-12-23): 10 kB took
  2 seconds, 20 kB 11, and 40 kB hadn't finished after 40. "Add a company" runs it inside the web
  server, so the whole app stands still meanwhile, and a watched company's own page is read again at
  each refresh.
  **Fixed:** the app has its own page reader (`ingest/html_parser.py`), whose time grows with the page's
  length and no faster: 5 MB of the worst input takes about 3 seconds. Results were the same as before
  on 196 saved careers pages. Looking for a board runs on its own thread, so other pages keep answering.
- **P-131 · Bug · S · One malformed link hides the rest of the page from Claude.** `urljoin` raises on
  `http://[site]/x` and `digest_page` stops reading there (`agent/tools.py:124`), so a Greenhouse link
  after it never reached Claude. `scan_page` had the same mistake (P-067, fixed).
  **Fixed:** that link is skipped.
- **P-132 · Bug · S · Pages without `</head>` reach Claude with no text.** HTML allows leaving that tag
  out, but `_Digest` skips everything up to it (`agent/tools.py:103`), so the text was empty and every
  link had an empty name.
  **Fixed:** text is read from pages without `</head>` too.
- **P-133 · Bug · S · The page's `<base href>` is ignored.** Relative links are joined to the page's own
  address (`agent/tools.py:124`), so on a page with that tag Claude is offered addresses that don't
  exist, and the right ones would be refused. `scan_page` doesn't read the tag either.
  **Fixed:** the first `<base href>` counts, for links, boards and what Claude sees.
- **P-140 · Bug · S · `ANTHROPIC_CUSTOM_HEADERS` can replace the saved key (security).** The SDK reads
  that environment variable even when the key and address are given (`agent/manager.py:65`), and an
  `Authorization` line in it was sent instead of the saved key, against AT-AGENT-08. It takes someone
  who already sets variables on this computer.
  **Fixed:** the client is built with that variable out of the way.
- **P-168 · Bug · S · Data nested absurdly deep ends in an error page.** A careers page whose JSON-LD,
  or a setup file, holds thousands of brackets inside each other raised `RecursionError`, which nothing
  caught.
  **Fixed:** such data on a page is left out, and a file or an answer like that gets the usual "not
  valid" message.
- **P-169 · Bug (security) · M · One listing with a very long title keeps the app busy.** Many of the
  patterns that read titles, places and pay take much longer with each extra space: 8,000 to 20,000
  spaces in one title or Hacker News post took seconds.
  **Fixed:** one-line fields are cut to 300 characters, descriptions to 300,000 and places to 1,000
  before anything reads them.
- **P-170 · Bug (security) · S · A listing's link can be something other than a web address.** A feed or
  careers page could store `javascript:` or `data:` as a job's link. The page's own rules (CSP) kept it
  from running, but it was shown as the listing.
  **Fixed:** only http and https links are kept. A relative link in a careers page's own data now works
  too.

Fixed in PR #46 (found while adding alerts, D-118, 2026-12-23).

- **P-167 · UX · S · "Email isn't set up yet" names settings nobody can find.** Saved searches listed what
  is missing as "smtp_host, smtp_from, digest_to", but the Settings page it links to calls them "Mail
  server", "From address" and "Send to". **Fixed:** it uses the labels on that page.

Fixed in PR #45 (adding a company by its website, D-117): seven from area 1 of the independent code
review, and three found while building it (P-164 to P-166), 2026-12-22. File and line numbers are from
before the fix.

- **P-063 · Bug · M · Two careers pages with the same job number overwrite each other's job.** The id
  of a job read from a company's own page is the page's bare identifier (`connectors/ats/jsonld.py:126`)
  and postings are matched by source and id alone (`ingest/store.py:204`). Acme's job 1001 and Globex's
  job 1001 became one job, titled for Globex and filed under Acme.
  **Fixed:** a job's id starts with its careers page's host (`acme.com:1001`), and migration 0007
  rewrites the ids already stored, so no job is added twice.
- **P-065 · Bug · S · Some bad addresses give "Something went wrong" in Add a company.** A host such as
  `acme..com`, a redirect to a malformed address, or a page with damaged compression raises an error
  that `safe_fetch` doesn't turn into a message (`ingest/ssrf.py:79`, `:124`, `:134-137`), though
  `detect` promises never to raise. The two page cases were seen as error 500 on `/companies/check`.
  **Fixed:** each of them is a `BlockedURL` or `SourceError` with a message.
- **P-067 · Bug · S · One malformed link hides every later link on a careers page.** `urljoin` raises on
  a link like `http://[oops`, and `scan_page` stops reading there (`ingest/html_scan.py:46`, `:91`), so
  a job board linked further down isn't found.
  **Fixed:** that link is skipped.
- **P-068 · Bug · S · Three limits on fetching web pages could be removed without a test failing.**
  Breaking each one in memory left the tests that touch it green: the 5 MB page limit and the
  five-redirect limit as actually used (`test_ssrf.py` passes its own smaller limits), and the wait
  between requests and call count when reading company careers pages (`polite_safe_fetch`).
  **Fixed:** tests use the default limits, and one reads a careers page with several job pages and
  checks the waits and the count.
- **P-075 · Bug · S · A slow name lookup freezes every page.** `check_url` looks the host up with a
  blocking call (`ingest/ssrf.py:33`, `:79`), and Add a company runs it on the web server's own loop.
  With a lookup that takes 2 s, a request to `/api/health` waited 2 s too.
  **Fixed:** the lookup runs on a thread.
- **P-076 · Bug · S · The 10-second limit on fetching a page is per read, not in total.** A page that
  sends a little at a time holds the check or the refresh open (`ingest/ssrf.py:119`): with the limit
  set to 0.5 s, a slow local server kept it busy for 4 s.
  **Fixed:** a page gets 20 s in all, on top of the 10 s for each read.
- **P-077 · Bug · S · Checking a company's own careers page can take most of a minute.** `confirm` asks
  for one page and no details (`ingest/detect.py:166-177`), but `connectors/ats/jsonld.py:71` opens up to
  50 linked job pages, a second apart, whatever it was asked: 51 requests and 50 s of waiting for a page
  with 60 links, and again on Add.
  **Fixed:** only the careers page is read, and its job links are counted.
- **P-164 · Bug · S · A company read from its own careers page is called "Https:".** The name was made
  from the board's short code, which is a whole address there. **Fixed:** the employer named in the
  page's job data, or else the site's name. Companies already saved as "Https:" need a Rename.
- **P-165 · Bug · S · An empty Workday or Teamtailor board gets a false "doesn't look like" warning.**
  Its code is "globex/External" or "globex.na" and with no jobs nothing else names the company, so it
  was compared as a whole with globex.com. **Fixed:** the company's part of the code counts too.
- **P-166 · Bug · S · Links that filter a list of jobs take the place of jobs.** At most 50 pages are
  opened on a company's own careers page, in the order they're linked. On ElevenLabs' page eight were
  the list itself and filters such as "?department=Finance", so 42 jobs came in instead of 50, and the
  notice said "Getting its 74 jobs". **Fixed:** single jobs are opened first, and the notice says how
  many are fetched.

Fixed in PR #44 (found while adding resume versions, 2026-12-22).

- **P-163 · UX · S · Email, link, password and time boxes look different from the rest.** The style
  sheet's rule for text boxes (`app.css:303`) names only text, search, number and date, so "Contact
  email" in the Tracker and the password boxes in Settings had the browser's own border and width.

Fixed in PR #42 (updates, damaged databases and backups, from area 2 of the independent code review,
D-114), found 2026-12-22. File and line numbers are from before the fix.

- **P-082 · Bug · M · An interrupted update leaves a database that never starts again.** Only a
  `MigrationError` puts the backup back (`backups.py:243`), so closing the program halfway, or any other
  error, leaves the database half-changed. Stopped after migration 0005's first statement, every later
  start failed with "table agent_run already exists" and "nothing was lost". Each start also backs up
  the half-changed file, and only five of those are kept, so the good one is soon deleted. **Fixed:** an
  update changes a copy of the database, which replaces it in one step once every migration worked;
  whatever goes wrong before that, the database is as it was. The app must be the only one using the
  file (D-114).
- **P-083 · Bug · M · A damaged database can't be recovered in the app.** `migration_status` lets
  SQLAlchemy's error out (`db/migrate.py:102`), so the app exits with a traceback, and Restore exists
  only on the Settings page of a running app. **Fixed:** the app says that the database is damaged and
  nothing was deleted, and names the newest good backup; started from a launcher, it offers to put that
  one back. `employmentmaxxing restore` does the same without the app. The damaged files are kept in a
  `damaged-…` folder (D-114).
- **P-084 · Bug · S · Daily backups copy a damaged database and push out the good ones.** Nothing checks
  the copy before old ones are deleted (`backups.py:141-163`). With two pages of the database damaged,
  Today, Search and Settings still loaded; seven days later every daily backup was damaged and the last
  good one was gone. **Fixed:** the copy is checked before anything is deleted; a damaged one isn't
  kept, the older backups stay, and the page says so.
- **P-085 · Bug · S · Two installs with one copy folder delete each other's backups.** Pruning there
  counts every backup, whoever made it (`backups.py:178`). A new, empty install pointed at the old
  OneDrive folder deleted all seven real daily copies in seven days. **Fixed:** copies go into a
  subfolder with an id of the data folder; copies from before move there when this data folder has the
  same backup, and others stay where they are.
- **P-087 · Bug · S · Failing daily backups are never shown.** The scheduler logs the error and tries
  again every minute (`scheduler.py:127-129`); Today, Settings and Status say nothing. **Fixed:** Today
  and Settings show the last failure until a backup works again, and it's tried every 15 minutes.
- **P-088 · Bug · S · An old backup in use can stop the app from starting.** If an old backup can't be
  deleted because another program has it open, `prune` raises (`backups.py:117`, called at `:163`). Back
  up now then shows an error although the backup was made, and the first start after an update exits
  with a traceback. **Fixed:** a backup that can't be deleted is logged and tried again after the next
  backup.
- **P-093 · Bug · S · A missed copy to the copy folder isn't tried again that day.** Only the data
  folder decides whether a daily backup is due (`data_admin.py:78`), so a USB drive plugged in after the
  day's backup never gets one. **Fixed:** the newest backup is copied as soon as the folder is back.
- **P-094 · Bug · S · Closing the app during a backup leaves large hidden files.** A 60 MB
  `.snapshot-….db` and a `.partial` file were still there three backups later (`backups.py:139-162`).
  **Fixed:** leftovers older than an hour are removed before each backup, and a failed step cleans up
  after itself.

Fixed in PR #41 (search results: places, pay, filters and talent-pool wording from areas 3 and 5 of the
independent code review, D-113), found 2026-12-22. File and line numbers are from before the fix.

- **P-111 · Bug · S · "Clear all filters" puts the role profile back.** The link goes to `/search`,
  which redirects to the last profile used (`web/routes/search.py:185`, D-093), so an empty result page
  can lead back to "No jobs match". **Fixed:** both links go to `/search?profile=`, which clears the
  profile too.
- **P-112 · Bug · S · A profile's "Minimum yearly salary" does nothing.** `min_salary` is only stored
  and shown (`web/templates/pages/profile_edit.html:58`): a $500,000 minimum still matched the same 12
  jobs. **Fixed:** applied wherever a profile filters jobs. Jobs that state no pay, or pay in another
  currency, stay (D-113).
- **P-113 · Bug · M · "Never these companies" is forgotten after one search.** SPEC FR-602 also keeps
  the list as a global blocklist in Settings, but nothing in the app writes that setting
  (`web/routes/search.py:75`), and the daily email wouldn't use it. Found by reading. **Fixed:** the
  list has its own place in Settings ("Companies to hide") and counts in every search, on Today, in
  Triage and in the daily email; it matches whole words of the company's name. The field on Search is
  for that search only, and says so (D-113).
- **P-146 · Bug · S · Jobs in OR, IN and OK lose their state.** "Or" splits places in any case
  (`normalize/locations.py:22`), and "in" and "ok" are removed as filler (line 25). "Portland, OR",
  "Indianapolis, IN" and "Tulsa, OK" were stored without a state, "Portland, OR, USA" became two places,
  and searching for "Portland, OR" found nothing. **Fixed:** in capitals after a comma, these are
  states; "or", "in" and "ok" as words still split or fill.
- **P-147 · Bug · M · Two-letter country codes are read as US states.** JSON-LD pages often give the
  country as a code, and the connectors join city, region and country into one line. "Berlin, BE, DE"
  became Berlin, Delaware, and "Toronto, ON, CA" became Toronto, California, both open to the US when
  remote (`normalize/locations.py:68`). "London, GB" lost its country, so it passes the US-only filter.
  **Fixed:** `join_place` in `normalize/countries.py` writes a country code out as its name before the
  line is read, and leaves out a region abroad. In free text a code that is also a state counts as the
  country only for large cities ("Berlin, DE"), and a search for such a place looks for both.
- **P-148 · Bug · S · Pay ranges with cents, a currency or a unit keep only the low end.** "$120,000.00
  - $150,000.00", "$60,000 USD - $75,000 USD", "$28.50/hr - $32.00/hr" and "between $60,000 and $75,000"
  were all read as their first figure (`normalize/salary.py:33`). A search for at least $130,000 hides
  the first one. **Fixed:** either figure can carry cents, a currency and a unit; "between … and …",
  "CA$80,000", "$120-150,000" and "€35.000,00" are read too.
- **P-149 · Bug · S · A signing bonus or a budget is taken for the salary.** The first plausible amount
  in the description wins (`normalize/salary.py:125`). "$20,000 signing bonus. Pay range: $130,000 -
  $150,000." was stored as $20,000 a year, and "We manage $250,000 budgets. Pay is $30/hr" as $250,000;
  both earn 8 points for disclosed pay. **Fixed:** amounts beside such words are skipped. Of the rest,
  one named as pay wins, then a range or one with a unit, then the first (D-113).
- **P-150 · Bug · S · Ordinary wording costs jobs 15 points as talent-pool wording.** Phrases match
  inside words and sentences (`scoring/engine.py:139`). "Join our talented team", "general application
  security knowledge" and "plan evergreen content" each took a fresh job from 85 (Strong) to 70 (Good).
  **Fixed:** phrases match as whole words, with or without a plural "s"; short ones became longer, and
  "General Application" counts as a title only (D-113).
- **P-151 · Bug · S · Jobs that are on the employer's board are called missing from it.** `contradicted`
  only means that matching didn't join two listings (`scoring/service.py:124`). Acme's board had "Senior
  Copywriter" in New York; the same title from Remotive with the place "USA" scored 30, "Likely
  stale/ghost", with "this job isn't on it". **Fixed:** no V2 when the company's own board has an open
  job with the same normalized title (`docs/SCORING.md` §4, D-113).
- **P-152 · Bug · S · A long run of digits in a posting can stall a refresh (security).**
  `_TRAILING_CODE` (`normalize/salary.py:46`) tries the rest of the run again from every digit, and
  descriptions have no length limit there. One posting took 0.75 s with 5,000 digits, 3 s with 10,000
  and 12.5 s with 20,000, while the refresh holds the database. Anyone who can post on a source the app
  reads can do it. **Fixed:** every part of the pattern has a small upper limit and at most 200,000
  characters are read; 20,000 digits take a few milliseconds.
- **P-153 · Bug · S · Boston searches include Cambridge, England.** The metro condition accepts a place
  with a matching city and no state, and never looks at the country (`search/service.py:95`); `metro_of`
  (`normalize/locations.py:179`) does the same for the pay ranges. A job in "Cambridge, UK" appeared
  under "Boston, MA" and in the starter security profile. **Fixed:** both refuse a place whose country
  is known and isn't the US.
- **P-154 · Bug · S · "California, United States" loses its state.** The rule that lets "Washington, DC"
  be a city takes any state name before a region as a city, also when the region is a country
  (`normalize/locations.py:85`). "California, United States" and "Texas, US" got a city of that name and
  no state, so a search for the state misses them. **Fixed:** a state name is a city only when another
  state follows.
- **P-162 · UX · S · Saving in Settings can look as if nothing happened.** The page is redrawn with
  "Saved" at the top, but nobody is taken there: from "Companies to hide" the message was a screen or
  more above the window, and a screen reader's focus was lost. Found while trying P-113 in the browser.
  **Fixed:** focus moves to the message, as it already did in Triage and the tracker (`app.js`).

Fixed in PR #40 (scoring and job details: the blockers in area 5 of the independent code review,
D-112), found 2026-12-22. File and line numbers are from before the fix.

- **P-142 · Bug · M · Different openings at one company are merged into one job.** `token_set_ratio`
  gives 100 whenever all words of one title appear in the other (`match/dedup.py:134`). "Security
  Engineer" and "Senior Security Engineer", both remote, on one Greenhouse board became one job with the
  second's title, marked "Reposted" and 8 points lower; so did "Marketing Manager" and "Product
  Marketing Manager" in New York. The other opening is never seen. **Fixed:** on an employer's own
  board, two ids that are up at the same time are one job only when title, places and description are
  the same (D-112); if a description wasn't read, the title decides. Elsewhere titles are compared with
  `token_sort_ratio`, and never across seniority or level ("Engineer II" and "III"). Openings that were
  merged come apart when their source is next read: the job that was shown keeps the user's work, and
  loses the false repost. Checked by letting the old version store 900 made-up postings: 543 were shown
  under another opening's title, and none after one read by this version.
- **P-143 · Bug · S · Specialisms are cut from titles as if they were places.** `looks_like_location` is
  true when a part of the title merely contains a word like "distributed", "global", "virtual" or
  "hybrid" (`normalize/titles.py:56`). "Software Engineer, Distributed Systems", "…, Global Payments"
  and "…, Virtual Reality" in New York became one job, "Reposted ×2" and 16 points lower, and a title
  search for "hybrid cloud" misses "Security Engineer, Hybrid Cloud". **Fixed:** a part goes only when
  every word in it is a place, a work style or filler such as "only" or "3 days a week"
  (`is_only_location` in `normalize/geo.py`). For the same reason, a company called "Global
  Payments" in a Hacker News post was stored as an unknown company; it keeps its name now.
- **P-144 · Bug · S · Mentioning interns or freelancers hides a full-time job.** Descriptions should
  count only when they speak about the role itself (D-017), but "internship", "freelance" and "1099"
  match anywhere (`normalize/employment.py:68`). "This is a full-time role. You will mentor interns in
  our internship program." was stored as an internship. With the starter profiles, a security job that
  mentions "freelance testers" and a copywriter job where "a previous internship is a plus" didn't
  appear. It happens where the board gives no type, as on Greenhouse. **Fixed:** each kind needs wording
  about this role ("this is a freelance role", "as a 1099 contractor", "Employment type: Internship"),
  and a full-time statement comes first unless it says "may become" or "not".
- **P-145 · Bug · S · "At least 18 years of age" is read as 18 years of experience.** Any number of
  years after "at least" or "minimum", or with a "+", counts (`normalize/seniority.py:90`). "You must be
  at least 18 years of age" gave 18 required years and "With 25+ years in business" gave 25, so both
  jobs were missing from the starter security profile (limit 6). **Fixed:** ages, "in business", "ago"
  and the like are skipped, and the rest of the line is still read; more than 15 years counts only with
  experience wording beside it.

Fixed in PR #39 (refreshes and matching: the last of the blockers in area 1 of the independent code
review, D-111), found 2026-12-22. File and line numbers are from before the fix.

- **P-057 · Bug · M · One unexpected answer stops the whole refresh, and it starts again every minute.**
  Only the app's own errors are caught when a source is read (`ingest/orchestrator.py:323-343`), and
  nothing is caught when its jobs are written (line 349), so anything else ends the refresh for every
  source (against FR-202): jobs already saved aren't scored, call budgets aren't saved, and the finish
  isn't recorded. The scheduler then finds the refresh still due and starts it again a minute later:
  five full refreshes in five minutes, for as long as the bad answer lasts. Seen with Workable and
  SmartRecruiters answering 200 with a web page (`connectors/ats/workable.py:66`,
  `smartrecruiters.py:90`; `workday.py:93` reads its answer the same way), a job title with half an
  emoji (`ingest/store.py:109`), a huge `Retry-After`, and a saved job's page with damaged compression
  in the nightly link check (`ingest/liveness.py:237`). The tests miss it because AT-SRC-03 only tries
  HTTP 500, and AT-SCHED-01's stand-in refresh always finishes. **Fixed:** whatever a source answers,
  only that board's or search's run fails, with the details in the log; one item in an odd shape is
  skipped; a batch that can't be stored is undone and recorded as failed; half an emoji is replaced; a
  pause asked for by a source is capped at 31 days; each nightly link check is guarded the same way; and
  the scheduler waits 15 minutes after a refresh that stopped early.
- **P-058 · Bug · S · The daily link check closes saved and applied jobs that are still open.** Two
  causes in `closure_reason` (`ingest/liveness.py:177-186`). It looks for phrases such as "job not
  found" in the whole page, scripts included, and many sites ship those texts in their code on every
  page. And any changed address ending in `/careers` or `/jobs` counts as "a general page", so
  `acme.com/careers?gh_jid=4567` moving to `www.acme.com/careers?gh_jid=4567` closes the job, as does
  http moving to https. The tests only have pages that should close, plus one simple live page.
  **Fixed:** only the text a visitor can read is searched, and a redirect that keeps the path and the
  query is the same page.
- **P-059 · Bug · S · A job closed by the link check or its closing date never reopens.** `_seen_again`
  (`ingest/store.py:347-354`) reopens a closed job only when its posting was closed too, and these two
  paths close only the job. A Remotive job stayed closed through three more refreshes that listed it; a
  USAJOBS job stayed closed after its closing date moved to a later day. **Fixed:** a job closed by its
  date opens again when the employer moves the date or takes it away; one closed by a link check is
  looked at once more if its source has listed it since, and opens again if the page works.
- **P-060 · Bug · M · Jobs from a board that's gone stay open and "✓ On company site" for good.**
  `sweep` skips every job with an open board posting (`ingest/liveness.py:146-148`), without asking
  whether the board is still read. When a company's board answers 404, the company is no longer watched,
  or its source is turned off, nothing closes its jobs: 90 days later one was still open and confirmed.
  **Fixed:** a board posting unseen for `stale_after_days` vouches for nothing: its job goes stale
  unless another source still lists it, loses "✓ On company site" and those points, and gets its link
  checked if it's saved or applied to. Reading the board again brings it all back (D-111).
- **P-061 · Bug · S · One role listed several times at once is called a repost.** Ids 2, 3 and 4 of a
  role in a board's very first read each count as a repost (`ingest/store.py:323-339`): "Security
  Engineer" listed four times, all remote, became one job marked "Reposted ×3", 16 points lower, though
  nothing was reposted. Large employers often list a role once per place. The count is stored, so a
  later fix won't correct jobs already read. **Decided 2026-12-22 (owner):** a second id that appears
  later, while the first is still up, counts only if the listing is exactly the same: same title, places
  and description. Anything else is another listing of the role, not a repost. **Fixed:** ids that turn
  up together are one role with several openings. A later id counts when the first has come down, or
  when it repeats the first word for word, as decided (D-111). Counts already stored stay as they are.
- **P-070 · Bug · M · Reading a big board for the first time locks the database for many seconds.** For
  every new posting, `_find_job` loads all of that company's jobs again (`ingest/store.py:276-301`),
  inside one transaction that holds SQLite's only write lock. 300 new jobs took 3 s and 900 took 16 s on
  this machine; meanwhile a write from elsewhere, as Save or Mark applied makes, failed after 5 s with
  "database is locked". **Fixed:** each posting is read and parsed before the first write, and the
  company's jobs are loaded once per batch, with only the columns matching needs. In the same
  measurement (900 made-up postings, this machine) the database is locked for 2.2 s instead of 13.4 s.
  The sweep after each refresh, which held it for about 8 s with 50,000 jobs, now takes under a second.
- **P-071 · Bug · S · Closing dates close jobs up to a day early.** A date without a time is read as
  midnight UTC at the start of that day, and USAJOBS times, which name no time zone, as UTC
  (`normalize/dates.py` `parse_iso`, used by `ingest/liveness.py:162`). A careers page's job valid
  through December 16 was closed at 8 pm Eastern on December 15; a USAJOBS job closing December 16 at
  23:59 was closed at 8 pm Eastern that day. P-059 then keeps it closed. **Fixed:** a closing date
  counts to the end of that day in Hawaii, the last US state to finish it, and so does a time with no
  zone; USAJOBS times are read as Washington's.
- **P-072 · Bug · S · Jobs from different employers that hide their names are merged into one.** Every
  nameless job of a source gets the same stand-in company, such as "Unknown (Superpath)", which matching
  takes for one employer (`ingest/store.py:257-303`). Two remote Copywriter jobs from two undisclosed
  companies became one, with the second's description and "Reposted ×1", so one opening is never seen.
  **Fixed:** jobs under a stand-in name are matched only by a link to the same job on an employer's
  board. A watched company's own board still counts as one employer, whatever its name. Jobs merged
  before this stay merged.

Also fixed in PR #39, found 2026-12-22 when its quality gate ran:

- **P-161 · Bug · S · The Companies page can say "getting its jobs…" long after they arrived.** The page
  read the refresh state twice, once for the list and once for the header. When the refresh ended in
  between, the list said it was running and the header didn't, so the header never checked again, and
  that check is what tells the list to reload. The note about the first refresh on Search had the same
  gap. Reloading the page put it right. **Fixed:** the state is read once per request
  (`web/deps.py`, `refresh_state`), so a page and its header always agree.

Fixed in PR #38 (the seven problems from the independent code review that could lose what the user
entered, D-110), found 2026-12-22 in areas 2 and 3 of that review. File and line numbers are from
before the fix.

- **P-080 · Bug · M · Restoring a damaged backup destroys the current database.** `put_back_database`
  empties the live file before it has read the backup (`backups.py:213`), and `restore_backup` undoes
  only a `MigrationError` (`data_admin.py:112`). With 40 damaged bytes in the zip, Restore answered 500
  with "Your data is safe", every company was gone, and Search and Settings answered 500 too, so the
  "Before a restore" backup couldn't be put back from the app. A zip whose database isn't one does the
  same. **Fixed:** a restore unpacks the backup next to the database, checks that it opens, passes
  SQLite's own check and belongs to EmploymentMaxxing, upgrades that copy, and only then puts it in
  place, in one step. Anything wrong before that changes nothing, and the page says what was wrong with
  the backup.
- **P-081 · Bug · S · Restored settings are ignored, then overwritten.** A restore replaces
  `config.toml`, but the running app keeps its old settings (`data_admin.py:97-117`; nothing reloads
  `ctx.settings`). Settings still shows the old values, and saving any preference writes them all over
  the restored file. This hits everyone who moves to another computer as the README says to. Restarting
  the app before saving anything avoids it. **Fixed:** the restored settings are loaded and used at
  once, and a backup whose `config.toml` can't be read is refused before anything changes.
- **P-097 · Bug · S · Setup erases a profiles file that has a mistake in it.** With a bracket left open
  in `role_profiles.yaml`, Setup shows only the starter profiles and says nothing; saving it replaces
  the file with the ticked starters, so every profile the user wrote is gone, with no copy.
  `_build_profiles` treats the unreadable file as an empty list (`web/routes/setup.py:183`), while the
  profile editor and its buttons refuse in the same state. **Fixed:** Setup shows what's wrong with the
  file, links to the YAML editor, and saves nothing until it's fixed. The editor also opens a file that
  isn't UTF-8.
- **P-098 · Bug · S · Marking a job applied discards details the user typed.** `_enter` replaces the
  whole snapshot with a fresh copy of the job (`tracker/service.py:232`) after the typed title, company,
  pay, link or description was put in, and the page says "Saved." It happens when an application is
  added with a link the app knows, when a saved job is corrected and set to Applied in one save, and
  when it is corrected first and marked applied later. Typing an applied date avoids it. **Fixed:** the
  copy of the job remembers which fields the user typed and puts them back after it is retaken. In
  copies made before this, every title, company, place, link and pay counts as the user's.
- **P-099 · Bug · S · "Mark … done" in the Tracker's details drops an unsaved note.** The button is a
  form of its own, and the answer redraws the whole drawer from the database
  (`web/routes/tracker.py:116`): a note typed but not saved is replaced by the old text under "Saved."
  **Fixed:** the button is now "Save and mark … done", inside the edit form. A new step typed in place
  of the old one stays as the next step.
- **P-100 · Bug · S · Unsaving or dismissing a job deletes its notes.** One click on "Saved ✓" or
  Dismiss removes the Tracker entry with its notes, contacts and next step, without asking
  (`tracker/service.py:313`); the Tracker's own Delete button does ask. Reproduced for unsave; Dismiss
  uses the same function. **Decided 2026-12-22 (the owner left it to the reviewer):** never delete what
  the user typed. **Fixed:** as decided; the job page, its card and Triage say when the entry stayed.
- **P-101 · Bug · S · Saving an open drawer moves the card back.** With an application's details open,
  moving its card redraws only the board (`web/routes/tracker.py:119`). The drawer still holds the old
  status and sends it with the next save, so adding a note put an Interviewing card back in Applied and
  wrote that into its history, which Insights reads. **Fixed:** the form sends along the status, applied
  date and next step it was opened with, and one the user didn't change keeps its current value.

Fixed in PR #35 (with the Hacker News source, D-108), found 2026-12-21 while checking that source on
a throwaway copy: its card on the Sources page, a live run (6 jobs for the copywriting and marketing
profiles), Search, a job page and the profile editor.

- **P-055 · Bug · S · "Next run" names a refresh that will skip the source.** A source that asks for
  a long gap between runs (Hacker News: a day; Himalayas, Jobicy, Remotive: 6 hours) said "With the
  next refresh, in 5 hours" right after it ran, but that refresh skips it as too soon ("ran 5 hours
  ago; … asks for at least 24 hours between runs"). **Fixed:** when the source's own gap ends after
  the next refresh, the card says "With the first refresh in 23 hours or later (Hacker News asks for
  24 hours between runs)".
- **P-056 · UX · S · "Apply on company site" for a link to another job board.** A Hacker News post
  whose role links to its Indeed posting got "Apply on company site", though the button opens
  Indeed. P-043 named only the posting's own board. **Fixed:** the button names any job board or
  aggregator EmploymentMaxxing knows that the link opens ("Open on Indeed"); the employers' own
  systems (Greenhouse, Lever…) and unknown sites stay "Apply on company site".

Fixed in PR #34 (patch round 7, D-107), found 2026-12-21 in a sixth click-through, as the
copywriter (P2), and a read of the code behind what it touched: a fresh install with Copywriting &
Content and Marketing & Advertising, Philadelphia, PA and Remote (US); the scheduler's first
refresh (about 3 minutes, 101 checks: 88 boards came from Superpath's links, D-101); Search; a job
page; Mark applied; the Tracker drawer (status, how applied, a Markdown note); Today; Triage with
the keyboard; Saved searches; Insights; Companies; Sources; Settings; Add an application with a
link to a job already here.

- **P-050 · Bug · S · Search doesn't show the jobs when the first refresh ends.** Right after
  Setup, Search says "No jobs yet… when the status at the top says it's done, reload this page".
  The header turned to "OK · Last refresh just now" after about three minutes, but the page still
  said 0 jobs and "Your first refresh is about to start" (it was rendered before the refresh began)
  until it was reloaded; 62 jobs were there. A new user who doesn't reload thinks the app found
  nothing. Fix: when a refresh ends, the header tells the page ("refresh-finished"); an empty
  Search reloads its results by itself, and a Search with results says how many new jobs came in,
  with a link to see them.
  **Fixed:** as proposed. Checked on the click-through copy: a Refresh now on a Search with 59
  jobs ended with "The refresh brought in 1 new job. Show the latest results", the list untouched.
- **P-051 · Bug · S · Today lists the automatic "Follow up" as an interview.** After Mark applied
  and then moving the application to Screening in the Tracker, Today's "Interviews coming up" read
  "Dec 28, 2026 (Mon): Follow up, Copywriter at Halo Collar · Screening". The "Follow up" is the
  reminder the app sets a week after applying (FR-904); `today.is_interview` counts every next
  step of an application in Screening or Interviewing (D-082). Fix: a next step that is just the
  automatic "Follow up" isn't an interview, whatever the status.
  **Fixed:** as proposed; the reminder itself stays, and a real next step in Screening ("Call with
  the hiring manager") is still listed.
- **P-052 · Bug · S · Screen readers find "Loading…" and "Checking…" on pages where nothing is
  loading.** The progress texts on Search ("Loading…"), Companies ("Checking…") and the Tracker's
  import ("Reading the file…", "Importing…") are `role="status"` paragraphs hidden only with
  `opacity: 0`, so they stay in the accessibility tree: reading the page aloud announces
  "Checking…" next to the empty Add a company box. Fix: `visibility: hidden` until a request runs
  (it still fades in), which takes them out of the tree.
  **Fixed:** as proposed, for all four.
- **P-053 · UX · S · Sources says "Next run: When you refresh" although refreshes run by
  themselves.** Every working source card says its next run is "When you refresh", but `serve`
  refreshes on a timer (every 6 hours unless Setup chose otherwise), so a user waits for a refresh
  that would come anyway, or thinks nothing runs unless they press the button. Fix: with the
  scheduler on, "With the next refresh, in 5 hours" (the time on hover); "When you refresh" only
  when nothing refreshes on a timer.
  **Fixed:** as proposed; "within a minute" when the refresh is due (never refreshed yet).
- **P-054 · UX · S · The Watched list buries the companies with matching jobs.** After the first
  refresh 88 companies were watched (Superpath's links, kept by D-101), listed A to Z; only 18 had a
  job matching the profiles ("Match your profiles" above 0), spread from Act to Wpromote among 70
  with none. Fix: list the companies with matching jobs first (most first), then the rest A to Z,
  and say so above the table.
  **Fixed:** as proposed, on every tab (Siege Media, 4 matches, now comes first).

Also fine on 2026-12-21 (copywriter): Setup to Search with the profile applied (62 jobs, the first
five all copywriting); the job page's pay comparison ("within the usual range… 41 jobs with pay")
and "Open on We Work Remotely"; Mark applied (Applied, follow-up a week out); the Tracker drawer
saving a status change, "How you applied" and a Markdown note, with the history line; Triage's
`s`, `j` and `d` keys; Saved searches' counts agreeing with D-098; Insights' funnel and response
tables for one application; Add an application with a Himalayas link linking the job and keeping
its description.

Fixed in PR #32 (patch round 6, D-105), found in the security engineer's click-through above:

- **P-046 · UX · M · Watching a company doesn't bring in its jobs, and nothing says when they'll
  come.** Adding Chainguard, Vanta and Ramp said "Watching · Chainguard on Greenhouse, 96 open jobs";
  the Watched list said "Last check: ok, 1 minute ago" and "Open jobs: 0 (96 on the board)"; Search
  found none of them. They arrived only with "Refresh now". The next scheduled refresh was 24 hours
  away (6 by default), so a new user's companies look empty. Fix: fetch the company's board right
  after it's watched (the check has just read it), or at least say "Its jobs come in with the next
  refresh" with a Refresh now button, and explain the "0 (96 on the board)" column.
  **Fixed:** watching a company (Watch, "Add several companies at once", or Watch on the Discovered
  tab) fetches its board at once, just that board, without an aggregator search, and without
  counting as the scheduled refresh. If a refresh is already running, which planned its boards
  before the company was watched, the board is fetched as soon as it ends. The page says which:
  "Watching Chainguard. Getting its 96 jobs now…" or "A refresh is running, so its 96 jobs will be
  fetched as soon as it finishes". While that runs the Open jobs column says "(getting 96 from the
  board…)", and a board whose jobs never came in says "(96 on the board, not fetched yet)".
- **P-049 · UX · S · Two status lines out of step.** After "Add several companies at once" says
  "Done: 3 now watched", the list right under it still says "Watched (0)" and "No watched companies
  yet" until the page is reloaded. And a refresh starts by showing "Refreshing: 0 of 0 checks done"
  for a moment before it has planned its checks. Fix: swap in the updated list when the bulk add
  finishes; say "Starting…" until there's something to count.
  **Fixed:** the tabs and table reload themselves when a bulk add finishes and when the new
  companies' jobs are in ("companies-changed"), except while a Rename is open or focus is in the
  list, so nothing typed is lost. The header says "Starting the refresh…" until there's a check to
  count.

Kept as is, by the owner's decision on 2026-12-17 (D-101):

- **P-045 · UX · S · Superpath's links auto-watch every employer they point to.**
  Discovery watches each company board an aggregator's job links to (FR-303, on by default, up to
  300 companies), and Superpath is the first source whose links mostly go to employer boards. On a
  fresh copywriter install (2026-12-17) the first refresh watched 91 companies and added their 4,136
  open jobs (Anthropic's 660, Snowflake's 339…); only 15 of the 91 have a job matching the profile.
  The gain is real: 89 of Superpath's 161 jobs were matched to the employer's own posting, and 86
  are confirmed live there. The cost is every refresh checking those boards (the first took about
  3 minutes instead of 25 s), and at about 40 new jobs a week the 300 cap is reached in a few months,
  after which new boards only go to the Discovered tab. The owner's own copy watches no companies
  yet, so its first refresh after Superpath does the same. Options: keep it; auto-watch only boards
  whose linked job matches a profile, and list the rest under Discovered; or keep the one check in
  the same refresh (FR-304) but list every board under Discovered. **Decided:** keep it. The extra
  boards are useful for now, and the copywriter will add their own keywords later; the owner may
  revisit it if refreshes feel slow.

Fixed in PR #28 (patch round 5, D-100):

Found 2026-12-17 in a fourth click-through, of what changed since the third (the board finder's
screens, Superpath, Today's new count): a fresh install set up as the copywriter, its first refresh
with Superpath on, Search, Today, Saved searches, Triage, Companies, Sources, a job page and the
profile editor.

- **P-042 · bug · S · The refresh status says every check is done while dozens still run.** Boards
  found mid-refresh (FR-304) were checked without being added to the planned count, so the header
  read "Refreshing: 39 of 39 checks done" for about two minutes while 40 more boards were checked.
  The setup notice also promised "a minute or two" for a first refresh that took about three.
  Fixed: the found boards are planned before they run, and the notices say "a few minutes".
- **P-043 · UX · S · "Apply on company site" opens a job board.** The job page's button had one
  label, so a job known only from a job board (Superpath's own page, Himalayas, ProBlogger…) promised
  the employer's site and opened the board. Fixed: a link on the board's own site says "Open on
  Superpath" (or Himalayas…); a company board system's link, or a board's link out to the employer,
  still says "Apply on company site".
- **P-044 · bug · S · Placeholder names name discovered companies.** A job from an undisclosed
  employer named the board it linked to: Companies listed "<UNKNOWN>" (a recruiter's Greenhouse
  board), "[Stealth Mode Startup]" (a recruiting firm's Ashby board with 166 open jobs) and
  "Unknown (Superpath)" (Superpath's own stand-in, given to another company's board). Fixed: a
  placeholder ("Unknown…", "Confidential", "Stealth Startup", "N/A", brackets included) doesn't name a
  board, which is then named from its address until a real name turns up; Superpath reads
  "<UNKNOWN>" as unknown and drops the brackets round "[Stealth Mode Startup]" on the job itself.

Fixed in PR #26 (D-098; the owner decided that "new" on Today means not opened yet):

Found 2026-12-16 in a third click-through, after patch round 3: a fresh install set up as the
copywriter, the scheduler's first refresh (23 s), Search, a job page, Triage, Saved searches, Today
and Sources at 561 px wide.

- **P-035 · UX · M · Starting Triage empties Today.** Opening a saved search's Triage counts as a visit,
  so after looking at 1 of 54 jobs Today said "Nothing new in your saved searches since you last
  looked" and the other 53 unopened jobs were gone from the home page (Triage still listed them).
  Fix idea: Today counts each saved search's jobs not yet opened, as Triage does, and keeps "new
  since your last visit" for the Saved searches page and the email. Needs a decision (FR-606 defines
  "new" as found since the last visit; P-013 lined up the two counts' wording).

Fixed in PR #25 (D-097):

- **P-041 · bug · S · SmartRecruiters "confirms" any company name.** Its postings API answers 200 with
  0 jobs for a name no company has (checked with a made-up one), where the other systems answer 404,
  so checking a SmartRecruiters link never fails. In the board finder's second run (2026-12-16), 6 of
  the 7 "no open jobs" boards were on SmartRecruiters: 3 don't exist (Dataminr, 72andSunny,
  Headspace), Etsy's name there belongs to another company ("Careers at desm"), and only VML's and
  Warby Parker's are real. A mistyped SmartRecruiters link in Add a company is accepted the same way,
  with 0 jobs. Fix idea: when the list is empty, open `careers.smartrecruiters.com/{company}`: a name
  no company has redirects to `jobs.smartrecruiters.com`, a real one shows "Careers at <Name>", which
  also gives the board's name (as P-040 did for Ashby).

Fixed in PR #23 (D-096):

- **P-021 · UX · M · Adding a well-known employer by its careers page usually fails.** Of 72 real
  careers pages, a board was found on 22. The rest build their job list with JavaScript (Anthropic,
  Datadog, ElevenLabs, Kraken, The Farmer's Dog…) or refuse the check (HTTP 403/429: VaynerMedia,
  Coinbase, Zocdoc…). The hint "paste the page's View all jobs link" doesn't help when that link is a
  button on the same page. Fix idea: when detection fails, try the company's name (from the domain or
  typed) on each supported system's public API and offer the boards that answer. They are confirmed
  live, never guessed into the database. **Measured 2026-12-16 with the Claude board finder on**
  (D-094; details in PROGRESS.md): on the same list (71 companies; Zenity was listed twice), detection
  alone found 23 boards and detection plus Claude found 46. Claude was offered on 31 pages and found a
  board on 23, every one the right company; one of them (Spotify) has no open jobs (P-039). **Still
  open:** the finder is offered only when a page loads and shows no board, so the 17 pages that refuse
  the check (13 × HTTP 403/429), are gone (2 × 404, 1 unknown host) or link a dead board (Grammarly)
  never get it. 19 of Claude's 23 boards were built from the company's name and needed nothing from the
  page, so offering the finder on those failures too would likely reach most of them. Without the
  finder, nothing changes.
  Found 2026-12-11 in the second click-through (72 real careers pages through the add-company check).
  Fix (with the finder on): it is also offered when the page answers with an HTTP error, can't be
  reached or links a board that doesn't exist, and Claude is told which, in the app's own words.
  Measuring it on the 17 pages it now reaches needs a second paid run (about $1.50, the owner's OK).
- **P-038 · bug · S · Peloton's careers page is matched to an unrelated BambooHR board.** Detection
  (without Claude) found `pelotonwellfocused.bamboohr.com` in peloton.com's careers page, a board with
  one internship in Katy, Texas; the earlier test matched another wrong one (`staticfe`). A BambooHR
  link in a page's code doesn't prove the board is the company's. Fix idea: when the board's own name
  doesn't resemble the company's (domain or page title), say so, as the finder does with "guessed".
  Found in the board finder's first real run. Fix: a board found in a page's code whose slug and name
  both look unlike the page's domain and title gets a warning on the check, in bulk add and in the
  CLI (`match/board_names.py`); it never blocks.
- **P-039 · UX · S · The finder counts a board with no open jobs as found.** For Spotify it confirmed
  `jobs.lever.co/spotify`, which is Spotify's but says "No job postings currently open" (its jobs
  are on its own site), and reported "found" with 0 jobs. For Etsy, Claude itself turned down two
  0-job boards. Fix idea: a confirmed board with no open jobs is reported as "found a board, but it
  lists no open jobs", not as found.
  Fix: the run ends as `empty_board`: "found a job board, but it lists no open jobs right now", with
  "Watch it anyway". `find-board` counts these apart, and the prompt tells Claude to keep looking.
- **P-040 · UX · S · Ashby boards show "no name given".** 9 of the finder's 23 boards were on Ashby
  and none showed the board's name, though each Ashby board page is titled "<Company> Jobs" (checked
  for Modal, Perplexity, NerdWallet and TENEX.AI). The name is what lets a person check a guessed board
  at a glance. Fix idea: find where Ashby's public API (or the board page) gives the name, record a
  fixture, and show it.
  Fix: Ashby's API has no company name, so checking a board reads it from the board page's
  `window.__appData` (`organization.name`), else the title without " Jobs". A synthetic fixture
  stands in for the page, which carries the company's account IDs.

Fixed in PR #22 (D-095):

- **P-018 · bug · M · `doctor` doesn't test that sources are reachable.** SPEC §6.12 asks `doctor` to
  check that each enabled source answers (skipped offline). It reports "not tested" and points to the
  Sources page, which shows each source's last run. A real check must not spend API budgets (Adzuna
  allows 15 calls a day), so it should only open a connection to each source's host. See D-085.
  Fix: `doctor` opens a TLS connection to each ready source's host and closes it, without sending a
  request; per-company systems are tested on one watched company's board. A source that doesn't
  answer is a warning. `--offline` and the Status page skip it.
- **P-026 · UX · S · Setup's sources step is long and technical.** Step 3 lists 19 sources with terms
  like "true first-published dates" and "schema.org JobPosting", and step 4 is about a plugin that
  isn't installed. The page is about three screens tall. Fix idea: one line for the 11 company-board systems
  ("Company job boards: used for companies you watch"), with the list in a closed `<details>`; hide
  step 4 when the plugin isn't installed.
  Fix: the company-board systems are one closed line with an "N of 11 on" count; the job sites stay
  listed. Step 4 stays (FR-101), but its notice is folded away while the plugin isn't installed.
- **P-034 · UX · S–M · Saved searches scrolls sideways on narrow screens.** Below about 700 px the table
  is wider than the page: "Email me" and the row actions are off to the right, and the "New since you
  last looked" heading wraps over four lines. Fix idea: below the two-column width, show each saved
  search as a stacked card (name and summary, new count, Email me, actions).
  Fix: below 48rem each saved search is a card; the summary wraps at every width.

Fixed in PR #18 (D-093):

- **P-028 · bug · S · Detection reads a BambooHR file host as a company board.** A careers page that
  loads scripts or images from BambooHR's static host got "Couldn't confirm the board: bamboohr: no
  careers site for 'staticfe'". Only `<company>.bamboohr.com/careers` links should count; skip
  BambooHR's asset hosts when looking for board links (`ingest/detect.py`).
  Fix: BambooHR's own hosts (static*, cdn, assets, images, img, media, resources, fonts, files) never count as a company.
- **P-029 · bug · S · "Run now" shows on a source that needs setup.** USAJOBS with a key but no
  contact email showed "Needs your contact email" and a Run now button next to it. Hide Run now
  until the source is ready, as P-015 did for company boards (`partials/source_card.html`).
  Fix: Run now shows only once a source has everything it needs.
- **P-019 · UX · S–M · The role profile picked in Setup isn't applied to Search.** After Setup, Search
  showed all 739 jobs, newest first; the first card was an insurance sales job in Canada. With the
  profile chosen under Filters, 52 jobs, all writing roles. A new user doesn't know to open Filters.
  Fix: send Setup to `/search?profile=<first profile picked>`, and remember the last profile used
  (or show "Showing: Copywriting & Content · change" above the results).
  Fix: Setup opens `/search?profile=<first picked profile>` and the welcome note names it; Search remembers the last profile picked (a cookie), so the nav link reopens it; "Any (no profile)" forgets it. "Load sample data" still opens on every sample job (`/search?sort=newest`, FR-102's 20+ results), and leaves the remembered profile alone.
- **P-020 · UX · M · Today, Triage and Saved searches are empty until you save a search.** Setup
  creates role profiles but no saved search, so Today says "Save a search on the Search page",
  Triage says "Save a search first" (with no button) and Today's daily goal shows seven days of zeros
  before any job has been seen. Fix: Setup saves one search per profile picked (Strong and Good jobs,
  posted in the last 14 days); Triage's empty state offers a one-click "Save a search for <profile>".
  Fix: Setup saves one search per picked profile (Strong and Good jobs, past two weeks; never twice, none for the blank profile); Triage's empty state saves one in one click; Today shows a line instead of a week of zeros.
- **P-022 · UX · S · "Back to search" forgets the search.** A job page's "← Back to search" links to
  `/search`, so the profile and filters are gone and you're back to all jobs. Fix: link to the search
  you came from (carry its query string).
  Fix: the link goes back to the same-site `/search?…` the job was opened from (the Referer; anything else is plain `/search`).
- **P-023 · UX · S · The header's "Working" reads as "still busy".** It is a health badge (green dot),
  but right after Setup it sat next to "Last refresh just now", which never changed while the page
  was open, so it looked like a refresh that wouldn't finish. Fix: "Up to date" or "All good", and
  refresh relative times in app.js (or show the clock time).
  Fix: the header badge says "OK" ("Some sources failed" for a partial refresh); its "Last refresh …" keeps counting in app.js, with `aria-live="off"` so it isn't read out each minute.
- **P-024 · UX · S · Sources repeats one notice eleven times on a fresh install.** With no watched
  companies, every company-board card (Greenhouse to the careers-page reader) has the same yellow
  "None of your watched companies use … yet" box. Fix: with no watched companies, one notice above
  "Company job boards" and compact cards.
  Fix: with no company watched, one notice above "Company job boards" and the 11 cards folded under "Show the 11 job-board systems it can check"; otherwise a muted one-line note per card.
- **P-025 · UX · S · Keyed sources start on, and USAJOBS's email is three steps from its key.** Adzuna
  and USAJOBS are ticked by default; skipping their keys leaves two "Needs setup" cards. The owner
  pasted a USAJOBS key in step 3, then had to come back for the contact email in step 6. Fix: tick a
  keyed source when its key is pasted, and put the email field (or a note pointing to it) under the
  USAJOBS key.
  Fix: on the first run a source still missing its key starts unticked; pasting every key it needs turns it on; USAJOBS's key says its email goes in step 6, with a link.
- **P-027 · UX · S · Placeholders look like filled-in values.** Setup's Locations box shows "Remote
  (US) / New York, NY" and Search shows `copywriter OR "co…` in a pink close to the text colour, so
  both look already filled in. Fix: start them with "e.g." and dim them further (keeping 4.5:1).
  Fix: every placeholder starts with "e.g."; the dark themes show them in italic grey (#9a9a9a, at least 6.9:1).
- **P-031 · UX · S · The README has no update steps for a downloaded copy.** Its update step was
  `git pull`, for developers. Found while helping a friend get the Mac fix (P-030): a ZIP copy has to be
  downloaded again, and nothing said so or that the data is kept.
  Fix: Quick start step 6: download the ZIP again and use the new folder; the data folder (jobs,
  tracker, settings and keys) is untouched; on a Mac the new copy needs Open Anyway once more.
- **P-032 · bug · S · The header misses refreshes the scheduler starts.** Found 2026-12-16: the first
  refresh ran by itself 60 s after Setup (23 s long), and the open Search page still said "Not
  refreshed yet", although the welcome note says "the status at the top shows how it's going". The
  idle widget only woke for the "refresh-started" event of a Refresh/Run now click.
  Fix: idle, the widget asks `/refresh/status?idle=1` once a minute (answered 200, so it keeps asking);
  if a refresh is running it switches to the 2 s poll and sends "refresh-started", which also wakes the
  Sources list.
- **P-033 · UX · S · The job page's Real Job Score comes after the whole description on narrow
  screens.** The score is in the side column, which drops below the description under the two-column
  width, so on a phone the app's main signal is a long scroll away.
  Fix: a "Score 63 · Good" chip first in the job's chips, linking to the reasons.
- **P-036 · UX · S · Empty Search contradicts the welcome note.** Right after Setup the note says the
  first refresh starts by itself, and the empty results below it said "press Refresh now".
  Fix: while the first refresh is under way or about to start, the empty results say so and to reload
  when the status at the top says it's done.
- **P-037 · UX · S · Setup shows Adzuna's "Get a free key" link twice** (once under each of its two
  fields). Fix: one link per source.

Fixed in PR #17 (D-092):

- **P-030 · bug · S · The Mac launcher doesn't open from the downloaded ZIP.** Reported 2026-12-16: the
  app "could not work" on a friend's Mac. `scripts/start.command` and `start.sh` were stored with mode
  100644 (not executable): the project is committed from Windows, where git doesn't track the bit,
  and GitHub's Download ZIP keeps the stored mode, so a double-click is refused ("could not be executed
  because you do not have appropriate access privileges"). The README's fix for that was a Terminal
  `chmod`, and its "right-click > Open" step no longer gets past Gatekeeper on macOS 15 and later.
  CI passed on macOS because the launcher test ran `bash start.command`, which needs neither.
  Fix: both launchers are stored as 100755; the macOS and Linux launcher test runs the file itself;
  a unit test checks the stored mode on every platform; the README gives the macOS 15 route (Privacy
  & Security > Open Anyway), the older one, and a Terminal fallback (`bash` + the file dragged in).
  Not testable in CI: Gatekeeper's check on downloaded files (a checkout isn't quarantined).

Fixed in PR #14 (D-090):

- **P-005 · UX · S–M · Search on a phone starts with four screens of filters.** At 375 px wide the
  filter panel is open by default, so the first result starts about 3,400 px down. Collapse the
  filters by default on narrow screens (or show results first).
  Fix: the panel starts closed below the two-column width (app.js), and its summary says how many filters are on, e.g. "Filters (2 on)".
- **P-006 · UX · S · Search's empty state repeats itself and points at the terminal.** Heading "No
  jobs yet" is followed by "No jobs yet. …", and the last line says "(or run employmentmaxxing
  refresh)" and "turn on job sources" right after Setup turned them on. Point to the Refresh button
  instead.
  Fix: one "No jobs yet"; the last line points to the Refresh now button and the Companies page.
- **P-007 · UX · S · The welcome message says to press "Refresh now", but the first refresh starts
  by itself** within a minute of finishing Setup (the scheduler treats "never refreshed" as due).
  Say that it's starting.
  Fix: the note says the first refresh starts by itself within a minute (or that it's running), and keeps the Refresh-now wording when there's no scheduler.
- **P-008 · UX · S · Saved searches sends people to the README for the daily email.** "To turn it
  on, follow 'Daily email' in the README", but Settings has the whole email form. Link to Settings
  (the README only for app passwords).
  Fix: links to the Daily email section of Settings; the README only for app passwords.
- **P-009 · UX · S · Role profiles aren't in the main navigation.** Profiles drive every search,
  but the page is reached only from Settings, the Sources page or Setup's "on the Profiles page".
  Add a link (nav, or next to Search's profile filter).
  Fix: an "Edit role profiles" link under Search's Role profile filter (the nav was already full).
- **P-010 · UX · S · Profiles list shows raw setting values,** e.g. "Remote: onsite ok" instead of
  Setup's wording "Remote, hybrid or on-site in my locations".
  Fix: the list and the edit form use Setup's wording ("Remote, hybrid or on-site in my locations").
- **P-011 · UX · S–M · The dismiss-reason dropdown is unlabelled on screen and breaks the action
  row.** "No reason" sits between Save and Dismiss with only a screen-reader label; in Triage the
  Dismiss button wraps under it. Group reason + Dismiss visibly, or ask for the reason after
  Dismiss.
  Fix: a visible "Reason" label (its full name stays for screen readers), "None given" instead of "No reason", and the reason and Dismiss are boxed together and never wrap apart.
- **P-012 · UX · S · Setup's six steps are styled two ways.** Steps 1, 3 and 4 (`fieldset.checks`)
  have no box; steps 2, 5 and 6 do.
  Fix: the checkbox steps get the same box as the others.
- **P-013 · UX · S–M · Today and Triage count different things.** Today showed "6 new" for the
  saved search; its Triage button opened "Job 1 of 27". Show both numbers ("27 to triage, 6 new") or
  start Triage at the new ones.
  Fix: Today adds "Triage starts with these, then N older jobs you haven't opened", and Triage starts with the new jobs.
- **P-014 · UX · S · Add-company error for a non-address is technical.** Typing "hello" gives
  "Couldn't open that address: couldn't look up hello." after a DNS lookup. Check it looks like a web
  address first and say "Paste the full link, like https://acme.com/careers".
  Fix: anything without a host name like acme.com gets "That doesn't look like a web address. Paste the full link, like https://acme.com/careers." before any lookup.
- **P-015 · UX · S · Company job boards say "Not run yet" with nothing to run.** On Sources, each
  company-board system shows "Not run yet" and a "Run now" button even with no watched companies.
  Say "No watched companies yet" and link to Companies.
  Fix: "No companies yet", a link to Companies and no Run now button when no watched company uses that system.
- **P-016 · UX · S · Remotive's daily limit isn't explained.** One refresh with two profiles used 3
  of Remotive's 4 calls a day ("Calls left 1 of 4 today"), so later refreshes that day can't run all
  its checks. Show on the card when a source was skipped for its limit, so it doesn't look broken.
  Fix: the card says how many checks the last run skipped for the daily (or monthly) limit, that nothing is wrong and when they run again.
- **P-017 · UX · S · Raw note for a bad sort value.** A hand-edited link like `?sort=match` shows
  "Ignored sort='match'." Low priority: normal use can't produce it.
  Fix: plain notes that name the filter as the page does, e.g. 'This link's "Sort by" value "match" isn't one the app knows, so it was ignored.'

Fixed in PR #8 (D-085):

- **P-001 · bug · S · Status page shows no version.** Removing the footer (PR #6) removed the only
  place the web pages showed the version, but D-084 and the Settings link ("Status: version, data
  folder and a health check") both say Status shows it. Fix: show `report.version` on
  `pages/status.html`.
- **P-002 · bug · S–M · Status and `doctor` report stale source checks.** "Job sources: no job
  sources installed yet" and "Sources reachable: no sources enabled yet" are M0 placeholders in
  `doctor.py` (`check_sources`, `check_reachability`) that were never updated; 17 sources are
  installed. The web page also shows the CLI flag text "skipped (--offline)". Fix: report how many
  sources are on and which need setup; drop or implement the reachability row; plain wording on the page.
- **P-003 · bug · S · Repeated words in the posted-date line.** The job page (and the date tooltip
  on cards) reads "at least this old (first seen here), via First seen here." when no source gave a
  date. Fix in `web/cards.py`: leave out "via …" when the date is the first-seen date.
- **P-004 · bug · S · Companies help text leaves out BambooHR.** "Works with Greenhouse, Lever,
  Ashby, SmartRecruiters, Workable, Workday and Oracle boards" (`pages/companies.html`) was missed in
  PR #5.
