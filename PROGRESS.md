# EmploymentMaxxing: Build Progress

Update this file as you work. A milestone is checked only after `milestone-gate` passes, and its gate report is pasted below it.

## Where to pick up (read this first)
*Updated 2026-12-23. The next steps come first; the history of what merged follows.*

- **State on 2026-12-23:** `main` has everything through PR #50 (the app stops when Workday
  turns it away, D-121).
  Every PR since #31 passed CI on Linux, Windows and macOS, except that GitHub had no Mac free for
  PR #39 in three tries (the same code passed on macOS from `main` right after the merge, run 86), for
  PR #44 in two (PR #45, which contains that code, passed on macOS), and for PR #47 and PR #49 in two
  each and PR #48 (docs only) in its first. A green macOS run is therefore a step of ROADMAP C4.
- **The independent code review is done** (2026-12-22, PR #37): P-057 to P-160 in `docs/PROBLEMS.md`,
  22 of them marked "Blocks v1.0.0". The seven that could lose what the user entered (P-080, P-081,
  P-097 to P-101) are fixed in PR #38 (D-110), the eight in refreshes and matching (P-057 to
  P-061, P-070 to P-072) in PR #39 (D-111), and the four in scoring and job details (P-142 to P-145)
  in PR #40 (D-112). Twelve that didn't block, about search results (P-111 to P-113, P-146 to P-154),
  are fixed in PR #41 (D-113), and eight about updates, damaged databases and backups (P-082 to P-085,
  P-087, P-088, P-093, P-094) in PR #42 (D-114). **No blockers are left before C4:** the last three, the board finder's
  spending limits (P-121 to P-123), stopped being blockers on 2026-12-23 (next item).
- **The owner's call on 2026-12-23:** the board finder's spending limits aren't a priority, since a
  spending limit in the Anthropic Console is the hard stop. P-121 to P-123 stay open as ordinary problems.
- **Patch round 8** (PR #47, 2026-12-23) fixed 25 before the release, picked by what the two users would
  run into and by what a hostile page or file could do: P-062, P-073, P-078, P-079, P-089, P-090, P-102 to
  P-110, P-115, P-118, P-127, P-131 to P-133, P-140 and P-168 to P-170 (D-119).
- **The live source check of C4 is done** (PR #49, 2026-12-23): every source that needs no key works
  against the real sites, except that Workday gives only part of a board (P-177); the numbers are in
  `docs/LIVE_CHECK.md`. It and a rehearsal of the Windows install also found P-171 to P-175 (fixed, D-120)
  and P-176 (open).
- **The owner's call on Workday** (2026-12-23): "stop when refused". Workday often lets only web browsers in,
  so the app stops at the first refusal, keeps what it has, asks again a day later and says so (D-121).
- **The owner wants a fresh install for v1.0.0** (2026-12-23): what's in the current data folder is only
  testing, so it goes before the C4 install.
- **The owner's calls on 2026-12-21:** D-108 confirmed (Hacker News keeps only posts naming a
  profile's terms, on for every profile). The app stays local: one copy per person, refreshes only
  while it's open, no hosting (D-109).
- **Next, in order** (the owner's picks, D-106):
  1. **C4, the v1.0.0 release**, led by the owner. No blockers are left; the steps are in ROADMAP C4.
     Next is the owner's fresh install on Windows.
  2. **The rest of the ROADMAP** is on hold: item 2's enterprise systems (iCIMS, Taleo, SuccessFactors)
     until the owners' own bulk adds show a "Not supported yet" row for one (D-106). Item 3's Superpath
     feed is built (PR #27, D-099). 39 known problems wait in `docs/PROBLEMS.md`; none loses data or blocks v1.0.0.
  - **Checks before each merge (D-104):** the full gate on Windows (`run_gate.py --milestone 8`,
    about 10 minutes, Q11 best on mains power) and CI green on Linux, Windows and macOS. The
    repository is public, so GitHub's runners are free. `linux_gate.sh` in WSL Ubuntu
    (milestone-gate skill, "On Linux") stays the fallback if CI can't run (D-102).

- **v1 is done and merged into `main`** (PR #1, milestones M0–M8 plus the owner-requested work since:
  terminal/Neon Noir/Synthwave themes, the Oracle source, sample-data removal and bulk add; DECISIONS
  D-073 to D-079). The last local gate passed with 976 tests; CI passed on Linux, Windows and macOS (run 6) and
  on Linux and Windows for the final commit (macOS wasn't run that time because GitHub had no Mac available).
- **Phase 2 is under way.** The plan, its order and the reasons are in **`docs/ROADMAP.md`**: one
  feature branch and one pull request per item, following "How to work in phase 2" at the end of that file.
  - **C1, "Rename a company": merged** (PR #2, D-080). CI passed on Linux and Windows; macOS waited
    for a runner and didn't start before the merge.
  - **C2, "Update GitHub Actions versions": merged** (PR #3, D-081), with the `ship-roadmap-item`
    project skill (the docs, commit, PR, CI and merge checklist) and the ROADMAP's "Ideas for later" list.
  - **Item 6, the "Today" page: merged** (PR #4, D-082). CI passed on Linux, Windows and macOS.
  - **Item 2, more company job-board systems, one PR per system:** **BambooHR merged** (PR #5,
    D-083; gate report below). CI passed on Linux and Windows; macOS waited for a runner. Recruitee was skipped for now: its API needs a
    per-company token from February 2027 (D-083). **Teamtailor merged** (PR #9, D-086) and
    **Jobvite merged** (PR #10, D-087; gate reports below). CI passed on Linux, Windows and macOS for
    both. The quick wins are done except Recruitee; the enterprise systems (iCIMS, Taleo,
    SuccessFactors) are next for this item, best chosen from the owners' bulk-add "Not supported yet" rows.
  - **Item 11, salary ranges by role and city: merged** (PR #11, D-088; gate report below). Insights
    has "Pay by role and place"; job pages say how a job's pay compares.
  - **Item 5, hiring patterns per company: merged** (PR #43, D-115; gate report below). Job pages and
    Companies say how long a company's jobs stay open and how often it posts the same role.
  - **Item 8, resume and cover-letter versions: merged** (PR #44, D-116; gate report below). Tracker >
    "Resumes and cover letters" keeps the files; applications name them, Insights compares them.
  - **Item 1, add a company by its website: merged** (PR #45, D-117; gate report below). The app follows
    a site's own careers links to the board. On the 71 companies of `docs/eval/careers-pages.txt`, without
    Claude: 27 boards from the home page (1 before) and 31 from the careers page (23 before).
  - **Item 4, alerts for Strong matches: merged** (PR #46, D-118; gate report below). An email right after
    a refresh, for searches with "Email me" on, with its own switch and a limit per day.
  - **Item 9, contacts and referrals per company: merged** (PR #12, D-089; gate report below). The
    People page (`/people`), linked from every Companies row, job pages and the Tracker drawer.
  - **Ideas for later:** the owner's "up-and-coming companies" idea was brainstormed in ROADMAP (signals,
    cheapest first: hiring momentum from data already collected, recommended first and best built
    with item 5; then companies the sources keep mentioning, funding filings, HN repeat posters, layoff
    notices as a warning; shown as a "Hiring now" tab on Companies). Not scheduled; talk it through
    with the owner first.
  - **Item 3, sources for the owners' fields:** the owner had no list of copywriting boards like HN's
    "Who is hiring?" (2026-12-11). The research merged on 2026-12-16 (PR #13, docs only,
    `docs/research/copywriting-sources.md`): Superpath's job-board RSS feed is the one strong
    candidate. Nothing is built until the owner picks.
  - **Owner request, plainer wording and terminal install docs: merged** (PR #6, D-084). The pages no
    longer talk about the app in the third person; the README explains installing from a terminal.
    CI passed on Linux, Windows and macOS.
  - **Known bugs and rough edges** from a click-through of the whole app are listed in
    **`docs/PROBLEMS.md`** (P-001 to P-018), to fix in patch rounds when the owner asks (PR #7).
  - **First patch round: P-001 to P-004 merged** (PR #8, D-085): the version on Status, real source
    checks on Status and in `doctor`, the "via First seen here" date line, BambooHR in the Companies
    help text.
  - **Second patch round: P-005 to P-017 merged** (PR #14, D-090; gate report below): Search on a
    phone, plainer notes, profiles reachable from Search, the dismiss reason, Today and Triage
    agreeing, Sources cards that no longer look broken.
  - **C3, faster relevance sorting: merged** (PR #15, D-091; gate report below). The ranked query
    starts from the full-text index and ranks only jobs that pass the filters. On 50,000 synthetic
    jobs the relevance p95 went from 194 ms to 99 ms, level with newest-first.
  - **P-030, the Mac launcher: merged** (PR #17, D-092; gate report below). A friend couldn't start
    the app on a Mac: the launchers were stored without the executable bit, and the README's Gatekeeper
    step was out of date for macOS 15. Not yet confirmed on a real Mac.
  - **Patch round 3, P-019 to P-037: merged** (PR #18, D-093; gate report below). Setup now lands on
    Search with the profile applied and saves a search per profile; plus the back link, header, Sources,
    Setup keys, placeholders and BambooHR fixes, and five problems found in a third click-through.
  - **Item 12, the Claude board finder: merged** (PR #19, D-094; gate report below). Optional and
    off by default: when a careers page shows no board, Claude (Anthropic Python SDK, a hand-written
    tool loop) reads the company's pages and checks likely boards, within per-run and monthly dollar
    caps. Design and threat model in `docs/BOARD_FINDER.md`, tests AT-AGENT-01..10. The owner turned it
    on with their own key on 2026-12-16 (limits $5.00 a month, $0.50 a company).
  - **Board finder, first real run (2026-12-16):** `employmentmaxxing find-board --file` on the 72
    careers pages of the P-021 test (71 companies: Zenity was listed twice), with Claude Opus 5.5.
    The page list is `docs/eval/careers-pages.txt`; each page's result, and how it was checked, is in
    `docs/eval/board-finder-2026-12-16.md`.

    | | Boards found | Share |
    |---|---|---|
    | Earlier test, detection alone (2026-12-11) | 22 of 72 | 31% |
    | Detection alone, today | 23 of 71 (Peloton's is wrong: P-038) | 32% |
    | Detection, then Claude where it failed | 46 of 71 (Spotify's has no jobs: P-039) | 65% |

    - Claude was offered on 31 pages (the page loaded but showed no board) and found a board on 23. All 23
      are the right company: 8 match the boards found by hand for the P-021 test, the rest were checked
      by the board's own name or by opening it. On Abnormal it beat the hand check: the Greenhouse board
      found by hand doesn't exist, and Claude found the live Ashby board linked from a job page's code.
      4 of the 23 boards were linked from the company's pages, 19 were built from its name and confirmed
      by the board's API. The 8 with no board use systems the app doesn't support (Comeet for Cyera and
      Zenity, Gem for Function Health) or none Claude could find (Etsy, Onyx, 72andSunny, Bilt, Mischief).
      For Etsy it turned down two SmartRecruiters boards with 0 jobs as not proof.
    - The other 17 never reached Claude: 13 pages refused the check (HTTP 403/429), 2 were gone (404),
      1 host didn't resolve, and Grammarly's page links a Greenhouse board that doesn't exist (P-021).
    - Cost: $1.47 for 31 runs, by the app's own count (rounded up): 1.5 to 12 cents a company, about
      5 cents on average, 3.7 model calls a run (115 in all). Prompt caching carried most of the input
      (413k cache-read and 233k cache-write tokens; 11k output tokens). No run reached a cap.
    - Checked after the run: no trace of the key in the app's logs (no `sk-ant`, no auth header), and
      each run logged only its outcome, model and cost.
  - **Patch round 4, P-018, P-026 and P-034: merged** (PR #22, D-095; gate report below). `doctor`
    tests that each ready source answers by opening a TLS connection to its host, without sending a
    request (no API budget spent). Setup's sources step folds the 11 company-board systems into one
    line, and the plugin notice while the plugin isn't installed. Saved searches is a list of cards
    below 48rem.
  - **Board finder follow-ups, P-021 and P-038 to P-040: merged** (PR #23, D-096; gate report below).
    The finder is offered also when the page answers with an HTTP error, can't be reached or links a
    dead board, and Claude gets the app's own note on which; a board with no open jobs is
    `empty_board` ("Watch it anyway"); Ashby boards are named from their board page; a board in a
    page's code whose name looks unlike the site's gets a warning. Measured in the second run (below).
  - **Board finder, second run (2026-12-16, after PR #23, with the owner's OK):** the same command on
    the same 71 pages. Each page's result, what changed and how it was checked are in
    `docs/eval/board-finder-2026-12-16-rerun.md`.

    | | Boards with open jobs | Share |
    |---|---|---|
    | Detection alone | 23 of 71 (Peloton's is wrong, and now flagged) | 32% |
    | Detection, then Claude (first run) | 46 of 71 | 65% |
    | Detection, then Claude (second run) | 55 of 71 | 77% |

    - Claude was asked on 48 pages (31 as before, plus the 17 that refused the check, were gone or
      linked a dead board) and found a board with open jobs on 32: 11 of the 17 new pages (Drata, Fora,
      VaynerMedia, Zocdoc, Code and Theory, Momentum, Hims & Hers, Chime, Robinhood, Coinbase, Away),
      each checked by its name or its jobs' links. Nothing on SafetyWing or Grammarly (now Superhuman).
    - Of the first run's 23, it found 21 again. Abnormal was lost (the first run found its Ashby board
      in a job page's code; this time Claude didn't open a job page), and Spotify's 0-job Lever board
      was turned down instead of counted. Every Ashby board now has its name (P-040), and Peloton's
      wrong board carries the name warning (P-038), with no warning on any of the other 22.
    - 7 boards had no open jobs. Only 3 are real (Function Health on Ashby, VML and Warby Parker on
      SmartRecruiters). The other 4 are SmartRecruiters names that it "confirms" with 0 jobs whatever
      the name: 3 don't exist and Etsy's is another company's (P-041).
  - **P-041 fixed** (PR #25, D-097): an empty SmartRecruiters board now has to prove the company
    exists. The public page `careers.smartrecruiters.com/{company}` redirects to SmartRecruiters' own
    job search for a name no company has (now "no board there", for Add a company, bulk add and the
    finder's link check) and shows "Careers at <Name>" for a real one (now the board's name). Of the
    second run's 7 "no open jobs" boards, 3 would now be refused and Etsy's would be named "desm".
    None of the owner's watched companies is on SmartRecruiters, so nothing saved needed fixing.
    - Cost: $1.93 for 48 runs by the app's count (about 4 cents a company, at most 11 cents; 195 model
      calls, 603k cache-read and 285k cache-write input tokens, 19k output). The 17 new pages cost 2 to
      7 cents each. This month's spend is now $3.39 of the owner's $5.00. No run reached a cap, and
      the output has no trace of the key.
  - **P-035 fixed** (PR #26, D-098): the owner decided that "new" on Today means not opened yet, so
    Today counts what Triage goes through and starting Triage no longer empties it. The Saved
    searches page and the email keep "new since you last looked".
  - **Superpath added** (PR #27, D-099; ROADMAP item 3, the owner's pick): the copywriter's
    hand-picked content marketing feed, about 40 jobs a week (161 on 2026-12-17, 85 with a salary,
    160 linking the employer's own posting, which feeds discovery). It runs for profiles with
    `sources.superpath: true`, and for older profiles that read ProBlogger. The owner's own copy has
    such a profile, so it starts with the next refresh after updating.
  - **Patch round 5** (PR #28, D-100), from a fourth click-through as the copywriter: the refresh
    status counts the boards it finds mid-refresh (P-042), the job page's button says "Open on
    Superpath" when the link opens a job board's page (P-043), and placeholder employer names such as
    "<UNKNOWN>" no longer name the boards they link to (P-044). The board finder's screens without a
    key, Superpath's jobs and Today's new count checked out.
  - **P-045 kept as is** (D-101): the owner decided that boards Superpath links to stay
    auto-watched (FR-303); they may revisit it if refreshes feel slow.
  - **CI on Linux only** (PR #29, D-102; merged with #27 and #28 on local checks): December's PRs used the free $12 of Actions by the 17th
    (Windows $5.67, macOS $4.82, Linux $1.51), so GitHub stopped starting jobs. The workflow now
    runs Linux for PRs and pushes to `main`, and Windows or macOS only from "Run workflow". Before
    a merge the full gate runs on the owner's Windows machine, and `linux_gate.sh` runs Linux in
    WSL when CI can't.
  - **CI on all three systems again** (PR #31, D-104): the repository is public, so PRs run Linux,
    Windows and macOS for free; its own run passed on all three.
  - **Patch round 6** (PR #32, D-105), from a click-through as the security engineer: a newly
    watched company's jobs are fetched at once, or straight after a refresh that's running, and the
    page says so (P-046); the Companies list catches up by itself after a bulk add, and the header
    says "Starting the refresh…" before it has checks to count (P-049).
  - **Patch round 7** (PR #34, D-107), from a sixth click-through, as the copywriter: Search
    shows a refresh's jobs without a reload (P-050), Today no longer calls the automatic "Follow
    up" an interview (P-051), idle "Loading…" texts are hidden from screen readers (P-052), source
    cards say when the next scheduled refresh runs (P-053), and companies with matching jobs come
    first on the Companies page (P-054).
  - **Hacker News "Who is hiring?"** (PR #35, D-108, ROADMAP item 3): the newest monthly thread once
    a day, keeping posts that name a role from a profile's titles (21 of December's 229 for the four
    starter profiles), each titled with that role, linked to the post and to the company's own job
    page. On for every profile unless its box in the profile editor is unticked. Checking it live
    found P-055 (a card's "Next run" ignored the source's own gap between runs) and P-056 ("Apply
    on company site" for a link to Indeed), fixed in the same PR.
  - **Data kept safe across new versions** (PR #36, D-109, ROADMAP C5): a backup before an update
    changes the database, put back if the update fails; a daily backup while the app is open; each
    kind keeps its own newest few; an optional copy folder; a test that every migration keeps every
    row and value. The owner chose to stay local rather than host it.
  - **Open problems:** P-047 (copywriter-only search examples) and P-048 (Insights' first-week
    source yield), left open by the owner as unimportant (D-106; `docs/PROBLEMS.md`).
  - Ideas the owner wants kept for later, not scheduled, are listed in the ROADMAP under "Ideas for later".
- **Owner-led, any time:** a fresh install on both owners' machines with the launchers, then tag
  `v1.0.0` (ROADMAP C4). Free Adzuna and USAJOBS keys can be added in Setup whenever the owners want
  them.
- **Due eventually, when the owner has the tokens for it** (the owner asked on 2026-12-17 how to tell
  the testing is good enough; start each one only when they ask, and record what each finds as
  P-nnn items in `docs/PROBLEMS.md`, the next free number being P-161):
  - (Done: an independent code review with `/code-review` by a session that didn't write the code,
    2026-12-22, PR #37; see "Where to pick up".)
  - **Mutation testing** on `scoring/`, `match/` and `normalize/`: a tool plants small deliberate
    bugs and counts how many the tests catch, which says how well the tests catch bugs rather
    than how much code they run. Run it in WSL Ubuntu (a clone in `~/emx-check`, as
    `linux_gate.sh` makes), where mutation tools work best.
  - **A security review** with the `local-app-security` skill's review procedure (section 6, last
    done for M8), now that the board finder and patch rounds 4 to 6 have added code paths that
    fetch user-supplied URLs and render third-party text. Every gate already runs the dependency
    audit (Q8) and the fixture secret and personal-data scan (Q7).
  - **More click-throughs** with real use, alternating the two people: six so far, the fifth
    (2026-12-17) as the security engineer and the sixth (2026-12-21) as the copywriter; each one's
    findings are in `docs/PROBLEMS.md`. Next: the security engineer again.
  - (Done: coverage counts branches, D-103; 95.8% overall on 2026-12-21.)
- **Working notes from the build session** (Windows dev machine):
  - **Shipping:** the owner gave a standing go-ahead (December 2026) to commit, push, open the PR and
    merge each item once the full gate passes and CI is green. Still ask first before spending their
    money (board finder runs), for decisions the docs mark as the owner's, and for new scope. `gh`
    isn't installed: PRs are opened and merged in the built-in browser pane (`ship-roadmap-item`
    skill). Its GitHub sign-in can expire (it did on 2026-12-21): ask the owner to sign in there,
    and never type a password. To read a CI failure, open the run's "Show gate report" step.
  - **CI status without signing in:** the repository is public, so
    `https://api.github.com/repos/1Elliot1/employmentMaxxing/actions/runs?head_sha=<sha>` and
    `…/actions/runs/<id>/jobs` answer `curl` with no token. A macOS job that was never picked up by
    a runner is GitHub's capacity: re-run the failed job from the run page.
  - **The repository is public** (since 2026-12-17): new commits use the GitHub no-reply address set
    in the repo's own `.git/config`; keep names, emails and other personal details out of commits,
    docs, fixtures and PRs. A scan before it went public found no secrets in the tree or the history.
    There is no LICENSE file yet (the owner's choice to make).
  - **Power:** Q11 (speed budgets) has failed on battery before. Check
    `(Get-CimInstance Win32_Battery).BatteryStatus` (2 = plugged in, 1 = battery) before the full
    gate; a Q11 miss on battery only counts once it repeats plugged in.
  - **Click-throughs:** run a throwaway copy with its own data folder (`uv run employmentmaxxing
    serve --port 8799 --data-dir <scratch folder>`, through a `.claude/launch.json` entry for the
    preview pane that is removed afterwards), set it up as one of the two people, and stop it when
    done. Never turn on the LinkedIn/Indeed scraper plugin or run the board finder in one.
  - **WSL:** call `wsl` from PowerShell; Git Bash rewrites `/mnt/c/…` paths.
  - Line endings: `core.autocrlf=true`, so after a checkout or pull a file can be CRLF in the working
    tree, and Git Bash's `grep` and `cat` don't show the `\r`. Check with Python (`b"\r\n" in data`),
    edit as `\n`, and write back the ending the file had with `write_bytes` (Python's `write_text` on
    Windows turns every `\n` into CRLF).
  - Board finder runs spend the owner's money: ask first, with the expected cost. The key is in the data
    folder's `.env` as `ANTHROPIC_API_KEY`; never ask for it, print it or type it anywhere. Settings
    shows the month's spend; `find-board` prints each run's cost and saves nothing.
  - Set `PYTHONUTF8=1` for the fixture recorder, or printing its summary fails on the console.
  - E2E tests use the gitignored `.playwright-browsers` folder in the main checkout. In a separate git
    worktree, set `PLAYWRIGHT_BROWSERS_PATH` to that folder, or every E2E test errors with
    "Executable doesn't exist".
  - AT-PERF-01 is close to its budget on this laptop: stop any other running copy of the app before
    the gate, and treat a single miss as noise only if it then passes alone and in the gate (C3 fixes
    the cause).
  - Static CSS/JS links carry a content hash computed at server start: restart a running server to
    see stylesheet edits.


| M | Scope (SPEC §12) | Status | Gate date |
|---|---|---|---|
| M0 | Skeleton, tooling, CI, DB, serve, doctor, launchers (basic) | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-09 |
| M1 | Connector framework + Greenhouse/Lever/Ashby + normalization + dedupe v1 | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-09 |
| M2 | Search UI + API + FTS + filters + job detail + demo mode | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-09 |
| M3 | SmartRecruiters/Workable/Workday/JSON-LD + detection + discovery | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-09 |
| M4 | API & feed sources + query generation + budgets + profile editor/wizard | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-10 |
| M5 | Liveness, reposts, date refresh, disclosure, Real Job Score | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-10 |
| M6 | Tracker + Insights | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-10 |
| M7 | Scraper plugin, saved searches, triage, scheduler, digest | ☑ local gate; CI on Linux, Windows, macOS | 2026-12-10 |
| M8 | Hardening, a11y, perf, packaging, README, live check, DoD | ☑ local gate; CI on Linux, Windows, macOS; v1.0.0 tag pending (ROADMAP C4) | 2026-12-10 |

## Gate reports

### Stop when Workday refuses: D-121, P-177 (2026-12-23)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 2,221 tests (0 skipped), coverage 96.6% (lines and branches), E2E and axe pass, perf within budget, 107 AT IDs.
- Changes (D-121): new `ingest/cooldown.py` (how long a source rests, and whether a bot check was the reason); `BotCheck` in `errors.py`, raised by `ingest/http.py` at the first answer marked `cf-mitigated: challenge`; `one_board_at_a_time` in the connector policy; status `refused`; a Workday company can be watched unconfirmed while Workday refuses. No migration.
- Also changed on Sources, for any source that rests: the card keeps its last real run, and "Run now" is hidden because it wouldn't run. The recorded Workday 429 was this same check all along: the recorder had dropped the header that says so, and now keeps it.
- New tests: `test_refused_sources.py` and five cases in `test_http_and_budget.py`. 31 wrong versions were tried one at a time in throwaway copies. Two weren't caught at first; with the tests added for them, each fails at least one.
- Looked at in the browser with made-up companies and recorded answers: Sources and Companies at desktop and phone width, and adding a company at desktop width.
- Not done: not tried against Workday itself, on purpose, since every request there meets the same check.

### The live source check and a rehearsed install: D-120, P-171 to P-175 (2026-12-23)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 2,195 tests (0 skipped), coverage 96.5% (lines and branches), E2E and axe pass, perf within budget, 107 AT IDs. The run before it failed Q11 by a hair (search p95 302 ms, limit 300). On the same database `main` and this branch were equally fast in three alternating runs (106 to 119 ms and 108 to 126 ms), so the computer was slower at that moment.
- Changes (D-120): `settings_store.setup_pending` holds the scheduler back until Setup is saved; `rescore_jobs(in_steps=True)` commits every 100 jobs; `BUSY_TIMEOUT_MS` is 30 s; `ingest/runs.py` keeps what an interrupted run read; the error message in `app.js` stays in view; `jobvite.py` reads the search page behind a welcome page.
- New tests: `test_first_install.py` (integration), `test_first_install_ui.py` (browser), two in `test_jobvite.py`. 15 wrong versions were tried one at a time in throwaway copies; each failed at least one test.
- Tried live: the numbers are in `docs/LIVE_CHECK.md`. During the first refresh of a new install (5,725 jobs) the longest wait for a save was 2.2 seconds.
- Not done: the launcher was run from a command line, not by double-clicking; no key-based source, no email and nothing on a Mac was tried.

### Patch round 8: D-119, 25 known problems before the release (2026-12-23)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 2,186 tests (0 skipped), coverage 96.5% (lines and branches), E2E and axe pass, perf within budget, 107 AT IDs.
- Pages and files from outside (D-119): new `ingest/addresses.py` (connect only to a checked address) and `ingest/html_parser.py` (our own linear-time reader); sources only contact their own hosts; limits on what a listing may hold. P-090, P-127, P-131 to P-133, P-140, P-168 to P-170.
- Everyday use: P-062, P-073, P-078, P-079, P-089, P-102 to P-110, P-115, P-118.
- New tests: `test_addresses.py`, `test_html_parser.py`, `test_patch_round_8.py` (integration, pages) and `test_patch_round_8_ui.py` (browser). 62 wrong versions were tried one at a time in throwaway copies; each failed at least one test.
- The new page reader gave the same result as the old one on 196 careers pages saved earlier, and read 5 MB of the worst input in about 3 seconds. One real download through the connection guard worked.
- Looked at in the browser with sample data: Setup after a mistake, a deleted profile, Saved searches, Search, the YAML editor.

### Alerts for Strong matches: ROADMAP item 4, D-118, with P-167 (2026-12-23)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 2,082 tests (0 skipped), coverage 96.4% (lines and branches), E2E and axe pass, perf within budget, 107 AT IDs.
- Changes (D-118): new `notify/alerts.py`, asked by the scheduler after each finished full refresh; settings `alerts_enabled` (off) and `alerts_per_day` (3); the switch in Settings and the state on Saved searches; `refresh --alert`. P-167: missing mail settings have the labels of the Settings page.
- New tests: `tests/integration/test_alerts.py` (AT-ALERT-01, AT-ALERT-02: which jobs, once each, the limit per local day, one attempt per refresh, the pages, the command). 46 wrong versions were tried one at a time in throwaway copies; each failed at least one test.
- Looked at in the browser with sample data, at desktop and phone width. Not done: no email went through a real mail server.

### Add a company by its website: ROADMAP item 1, D-117, with P-063, P-065, P-067, P-068, P-075 to P-077 and P-164 to P-166 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 2,063 tests (0 skipped), coverage 96.4% (lines and branches), E2E and axe pass, perf within budget, 105 AT IDs.
- Changes (D-117): new `ingest/careers_links.py`; `ingest/detect.py` follows a site's own careers links and one job's page; "Found on" in the check, bulk add and `add-company`; job numbers from a company's own page carry its host (migration 0007, reversible); `ingest/ssrf.py` looks names up on a thread, limits a whole page to 20 s and turns bad addresses and damaged pages into messages.
- New tests: `tests/integration/test_add_by_website.py` (AT-DET-04, AT-SEC-04), `tests/integration/connectors/test_careers_page_jobs.py` (the numbers, the migration both ways, waits and counts), `tests/unit/ingest/test_careers_links.py`, and more in `test_ssrf.py`. 104 wrong versions were tried one at a time in throwaway copies; each failed at least one test.
- Measured on the 71 companies of `docs/eval/careers-pages.txt`, without Claude and at no cost: 27 boards from the home page (1 before), 31 from the careers page (23 before). All are the known right board (answer key of 2026-12-16) except Peloton's, which was wrong before and carries the warning. From the home page, 28 showed no board, 15 answered with an error and 1 couldn't be reached.
- Tried in the browser with sample data and two real sites: calm.com led to its Greenhouse board, elevenlabs.io to its own careers page. That showed P-166 (42 jobs came in, 50 after the fix). Not done: migration 0007 wasn't tried on a copy of real data.

### Resume and cover-letter versions: ROADMAP item 8, D-116, with P-163 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1986 tests (0 skipped), coverage 96.3% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-116): new `tracker/documents.py`, `web/routes/documents.py` and the page Tracker > "Resumes and cover letters"; a `document` table and `application.cover_letter_version` (migration 0006, reversible); suggestions and download links on applications; two Insights tables; the cover-letter name in the CSV and the API. P-163: `app.css` styles email, link, password and time boxes like the others.
- New tests: `tests/integration/test_documents.py` (45: the rules, pages, CSV, API, Insights, backup and restore, "Delete all data", the migration both ways with an application and its history in place), `tests/e2e/test_documents_journey.py` (add, pick, download, rename and remove under the strict CSP; axe in all four themes), and one in `test_app.py` for P-163. 50 wrong versions were tried one at a time in throwaway copies; each failed at least one test.
- Looked at in the browser with sample data, at desktop and phone width. Not done: not tried on a copy of real data, or with a real resume from Word or a Mac.

### Hiring patterns per company: ROADMAP item 5, D-115 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1940 tests (0 skipped), coverage 96.3% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-115): new `hiring_patterns.py` (how long a company's jobs stay open, how often it posts one title, whether it often lists the same job again, "Who is hiring?" threads), shown as one line on job pages and under "Open jobs" on Companies. Queries only: no new data, no migration, no change to the Real Job Score.
- New tests: `tests/unit/test_hiring_patterns.py` and `tests/integration/test_hiring_patterns.py`, which read a made-up board day by day through the real ingest code. 26 wrong versions were tried one at a time in throwaway copies; each failed at least one test.
- The estimate was compared with the true answer on 5,880 simulated boards. For a true 35 days, on boards with dates and 10 new jobs a week, 80% of the answers were between 26 and 47 days after 5 weeks, and between 30 and 42 after 12. Small boards stay quiet more often. Where 45% of jobs are never taken down it reads short: typically 41 to 46 days after 12 weeks for a true 50.
- Looked at in the browser with sample data (job page and Companies). Not done: not tried on a copy of real data, so how soon real companies show a pattern isn't known.

### Update safety: P-082 to P-085, P-087, P-088, P-093, P-094, D-114 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1899 tests (0 skipped), coverage 96.2% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-114): new `recovery.py` (updates on a copy, restore with or without the app, newest good backup, `damaged-…` folders), `db/files.py` (one place for copying, checking, claiming and swapping the database file) and `cli_restore.py` (`employmentmaxxing restore`, and the offer when `serve` finds a damaged database). `backups.py` checks the copy before pruning, removes leftovers, keeps copies in a subfolder per data folder and copies a missed backup later. The scheduler waits 15 minutes after a failed backup; Today and Settings show the failure. `doctor` names a damaged database. No schema migration.
- New tests: `tests/integration/test_update_safety.py`, one of which ends a real process in the middle of an update. Two older tests about putting the backup back after a failed update went away with that code. 43 old or wrong behaviours were put back one at a time in throwaway copies; each failed at least one test.
- Tried with the real commands on a temporary 88 MB database of sample data: start-up with an update took 6.7 seconds (2.2 without one); with its first pages overwritten, `serve` and `doctor` said it was damaged and `restore` brought the backup back in 3.3 seconds.
- Not done: not tried on a copy of real data or by double-clicking a launcher, and the notices on Today and Settings were checked by tests only, not by eye. Tests on a full disk are simulated.

### Search results: P-111 to P-113, P-146 to P-154, D-113, with P-162 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1873 tests (0 skipped), coverage 96.2% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-113): new `normalize/countries.py` (all ISO countries by code and name, `join_place` for the connectors that get city, region and country apart, large cities whose country code is also a state). `normalize/locations.py` protects OR, IN and OK and drops regions abroad; `normalize/salary.py` rewritten with bounded patterns and a choice between several amounts; `RULES` in `ingest/store.py` is 3. `scoring/engine.py` matches phrases as whole words, `evergreen_titles` in the weights, and `scoring/service.py` asks whether the title is on the employer's board before V2. `search/service.py`: the profile's minimum salary, whole-word company names, no place abroad in a US metro. "Companies to hide" in Settings (`settings_store.py`, export and import included), used by every search, Today, Triage and the digest. No migration.
- New tests: `tests/unit/normalize/test_countries.py`, `tests/integration/connectors/test_places_abroad.py`, `tests/integration/test_search_results.py`, `tests/integration/web/test_hidden_companies.py`, one browser journey in `tests/e2e/test_hidden_companies_ui.py`, and more rows in the tables of places, pay and talent-pool wording. Two connector tests now expect places abroad without their region. 74 old or wrong behaviours were put back one at a time in throwaway copies; each failed at least one test.
- Tried beside the code of `main` on 143 place and 142 pay texts, made up and from recorded postings: every example in the entries now reads correctly. 178,000 random texts gave no error; earlier rounds had found two crashes and a slow pattern in this branch's own code, fixed with tests before the merge.
- Not done: no refresh against live sources, and no click-through by hand on a copy of real data.
### The four blockers in scoring and job details: P-142 to P-145, D-112 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1671 tests (0 skipped), coverage 96.2% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs. The run before it failed Q10 on that one browser test.
- Changes (D-112): `match/dedup.py` compares titles with `token_sort_ratio` and never across seniority or level. New `ingest/openings.py`: two ids up at the same time on an employer's own board are one job only when word for word the same, and openings merged by an older version are taken apart when their source is next read. `ingest/store.RULES` in the content hash makes that read work every posting out again; `update_claim` and `set_best_date` moved to the new `ingest/claims.py`. `normalize/geo.is_only_location` for title parts and Hacker News company names; `normalize/employment.from_description`; ages and years in business skipped in `normalize/seniority.py`. No migration.
- New tests (115): `tests/integration/test_same_opening.py`, and tables of titles, types and years in `test_dedup.py`, `test_titles_seniority.py`, `test_salary_employment.py` and `test_hackernews.py`. One case in `test_open_and_closed.py` changed on purpose: a second listing with other text is now its own job. The browser test for Save and Dismiss now picks a card that isn't saved yet: the demo has 22 more jobs, so its random draws put a saved one first. 52 old or wrong behaviours were put back one at a time in throwaway copies; each failed at least one test.
- Tried with the code of `main` beside this branch: of eight made-up openings taken from the review's examples, `main` stored five jobs and the starter profiles showed none; this branch stores and shows all eight. After `main` had stored 900 made-up postings, 543 were shown under another opening's title; after one read by this branch, none.
- Measured on this machine: the first read of 900 made-up postings takes about as long as before (9.1 s, 8.5 s on `main`); the first read after updating took 9.4 s, with the database locked for 4.6 s; an unchanged read 0.3 s.
- Not done: no refresh against live sources, and no click-through by hand on a copy of real data.
### The eight blockers in refreshes and matching: P-057 to P-061, P-070 to P-072, D-111, with P-161 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1556 tests (0 skipped), coverage 96.2% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs. The run before it failed Q10 on one of 73 browser tests, a real and older timing bug on the Companies page, now fixed (P-161).
- Changes (D-111): `ingest/orchestrator.py` keeps any error inside its source, item or batch, with recording runs moved to the new `ingest/runs.py`; `scheduler.RETRY_AFTER_FAILURE` (15 minutes). `ingest/store.py` parses and matches before the first write, with the new `ingest/company_jobs.py`; reposts by the owner's rule; stand-in company names matched only by a board link. `ingest/liveness.py`: boards unseen for `stale_after_days` vouch for nothing, closed jobs can open again, link checks read visible text only (`html_scan.visible_text`), and the sweep's choices moved into SQL. `normalize/dates.parse_closing`; `normalize/text.repair_text`. `web/deps.refresh_state` reads the refresh state once per request (P-161). No migration.
- New tests (75): `tests/integration/test_refresh_survives.py` (P-057, P-070), `tests/integration/test_open_and_closed.py` (P-058 to P-061, P-071, P-072), `tests/unit/ingest/test_visible_text.py`, closing dates and text repair in `test_text_dates_posting.py`, P-161 in `test_patch_round_6.py`. 30 old behaviours were put back one at a time in a throwaway copy, and P-161's in place; each failed at least one new test. Two connector tests now expect the later closing time, and AT-SCORE-03 runs its command on the test's date.
- Measured on this machine: the first read of 900 made-up postings locks the database for 2.2 s (13.4 s before); the sweep over 50,000 jobs takes 0.8 s, then 0.3 s (9.2 s and 7.7 s before).
- Not done: no refresh against live sources, and no click-through by hand on a copy of real data.
### The seven data-loss blockers from the code review: P-080, P-081, P-097 to P-101, D-110 (2026-12-22)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1481 tests (0 skipped), coverage 96.0% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-110): `backups.py` (`unpacked`, `staged_file`, `swap_database`) and `data_admin.restore_backup` check and migrate a backup beside the database before replacing it in one step, then apply its settings; `errors.BackupError`. Setup refuses to save over a profiles file it can't read and links to the YAML editor, which now opens a file that isn't UTF-8. New `tracker/snapshots.py` (moved out of `tracker/service.py`) records the fields the user typed and keeps them when the snapshot is retaken; `on_job_state` removes only an untouched application; the details form's `was_...` fields and its "Save and mark … done" button. No migration.
- New tests (53): `tests/integration/test_restore_safety.py` (P-080, P-081), `tests/integration/web/test_tracker_keeps_typed.py` (P-098 to P-101), P-097 in `test_setup_and_profiles.py`, and one browser journey in `test_tracker_journeys.py` (a card moved while its details are open, Enter only saving, the done button keeping a note). With the old behaviour of the five Setup and Tracker problems put back, 28 of these tests fail, at least one for each problem.
- Not done: no click-through by hand on a copy of real data, and no restore of a real-size backup.
### ROADMAP C5: data kept safe across new versions, D-109 (2026-12-21)
- Windows, run_gate.py --milestone 8 (mains power): Q1 to Q11 **PASS**, 1429 tests (0 skipped), coverage 96.0% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs. The run before it failed Q4 on one existing rule (placeholders start with "e.g.", P-027; fixed) and Q10 on 60 of 72 E2E tests from one point on, as if the shared demo server stopped answering; the whole E2E suite then passed 72 of 72 on its own and again in this gate, so that looks like a one-off on this machine. Worth watching if it comes back.
- Changes (D-109): new `backups.py` (writing, listing and pruning backups per kind: 7 daily, 5 before-upgrade, 10 others; written as `.partial` and renamed; `upgrade_with_backup`, which `runtime.open_context` now calls, backs up an older database before migrating and puts it back if the migration fails; `check_copy_dir`, `copy_backup`, `daily_due`). `data_admin` delegates to it, adds `daily_backup`, and a restore whose migration fails puts the earlier state back exactly. The scheduler makes the day's backup before that tick's refresh (failures logged, refresh still runs). `Settings.backup_copy_dir` and Settings > Backups: why each backup was made, sizes in MB, the copy folder form and its status. README, ROADMAP C5, CHANGELOG.
- New tests (16): `tests/integration/test_safe_upgrades.py`: every migration keeps every row and value (fills every table, steps through each migration; covers future ones), the backup before an upgrade and what's in it, none for new or current databases, a failed upgrade put back, a newer database refused untouched, a failed restore changing nothing (also through the page), one daily backup per day in the user's zone, the scheduler's order and a failing backup, each kind's retention, a half-written backup leaving nothing, names, the copy folder (copied, pruned, unreachable), `check_copy_dir`, and the Settings page. Reverting the put-back, a retention number or the `.partial` rename fails its test; a fake migration that deletes a row or changes a value fails the migration test.
- Checked by hand on a throwaway copy of the owner's data set one version back (85 MB, 2,802 jobs, no keys copied): start-up made a 25 MB "Before an update" backup in about 5 s and upgraded; the first scheduler tick made the daily one; the copy folder got a copy; restoring the "Before an update" backup swapped it in and upgraded it with every job and company; no server or browser-console errors. The copy was deleted afterwards.
### Phase 2 item 3: Hacker News "Who is hiring?", D-108, with P-055 and P-056 (2026-12-21)
- Windows, run_gate.py --milestone 8 (mains power): Q1 to Q11 **PASS**, 1414 tests (0 skipped), coverage 95.9% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-108): `connectors/api/hackernews.py` (the newest "Who is hiring?" story from the HN Search API, then the thread in one request; a post is kept when its header or a short role line names a `title_any` term of a profile that reads it; company, places, work mode, pay and links from the header; `approx` dates); registry, `sources_meta`, the profile editor's box (on unless unticked), `hackernews: true` on the four starter profiles; SOURCES, ACCEPTANCE (connector list), ROADMAP item 3. P-055: `ingest.policy.next_allowed_run` and the source card's "With the first refresh in 23 hours or later (… asks for 24 hours between runs)". P-056: `JobDetail.apply_via` names any job board the link opens (`sources_meta.job_board_ids`).
- New tests (53): `tests/integration/connectors/test_hackernews.py` (AT-SRC-01 to 04 and 07, which posts are kept, the newest thread, header parts, company, work mode and places, role lines, links, when it runs, discovery of kept posts only, the profile editor's box, P-055 and P-056; each P test fails with its fix reverted); the privacy test now serves both Hacker News requests and expects the run. The fixtures (`hackernews/search_basic`, `thread_basic`) keep the live responses' shapes with fictional posts.
- Checked by hand: December's saved thread (229 posts) through the connector: 21 kept for the four starter profiles (15 security, 4 copywriting, 3 marketing), titles and companies right. A live "Run now" on a throwaway copy: 6 jobs in 3.4 s, shown in Search and on job pages (with "Open on Indeed" for an Indeed link), the card's new next-run text, the profile box ticked; no server or browser-console errors.
### Patch round 7: P-050 to P-054, D-107 (2026-12-21)
- Windows, run_gate.py --milestone 8 (mains power): Q1 to Q11 **PASS**, 1360 tests (0 skipped), coverage 95.8% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes: the last `/refresh/status` poll sends `refresh-finished` with the new-job count, which reloads an empty Search page and shows a "Show the latest results" note over a full one (P-050); Today's interviews leave out the automatic "Follow up" (P-051); `.htmx-indicator` is `visibility: hidden` until a request runs (P-052); source cards say "With the next refresh, in 5 hours" from `scheduler.next_refresh_at` (P-053); the Companies list puts companies with matching jobs first, the most first, with a help line (P-054). Tests: `tests/integration/web/test_patch_round_7.py` (9; each fails with its fix reverted), `tests/e2e/test_patch_round_7_ui.py` (a refresh into an empty and a full Search page, and the hidden indicator), and the empty-state markers of the P-006 and P-036 tests and the P-049 event test updated.
- Checked by hand on a throwaway copy against the live public sources: Today without the follow-up, the Sources cards' next run, Siege Media (4 matching) first on Companies, and Refresh now on a full Search page ending in "The refresh brought in 1 new job. Show the latest results" after 27 s; no server or new browser-console errors.
### Patch round 6: P-046 and P-049, D-105 and D-106 (2026-12-21)
- Windows, run_gate.py --milestone 8 (on battery): Q1 to Q11 **PASS**, 1351 tests (0 skipped), coverage 95.8% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes: `RefreshManager.fetch_companies` and `Orchestrator.refresh(company_ids=…)` fetch newly watched companies' boards at once, queued behind a running refresh (P-046); `/companies/list` and the "companies-changed" event reload the Companies tabs and table, which `app.js` skips while a Rename is open; the header says "Starting the refresh…" before any check is planned (P-049). Tests: `tests/integration/web/test_patch_round_6.py`, `tests/e2e/test_patch_round_6_ui.py`, and the add-company tests updated for the fetch.
- Checked by hand on a throwaway copy against live boards: OpenRouter (Ashby) went from "getting 29 from the board…" to 29 open jobs in about 5 s, and a bulk add of Datadog (Greenhouse) to 315 in about 12 s, both without a reload; no server or browser-console errors.
### CI on all three systems again, D-104; P-046 to P-049 recorded (2026-12-17)
- Windows, run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1341 tests (0 skipped), coverage 95.8% (lines and branches), E2E and axe pass, perf within budget, 104 AT IDs.
- Changes: `.github/workflows/ci.yml` (pull requests run Linux, Windows and macOS; pushes to `main` Linux and Windows; "Run workflow" defaults to all three); ACCEPTANCE §1 and §5, ROADMAP step 6, CLAUDE.md, the ship-roadmap-item and milestone-gate skills; `docs/PROBLEMS.md` gains P-046 to P-049 from a click-through as the security engineer. No app code changed.
### Branch coverage, D-103 (2026-12-17)
- Windows, run_gate.py --milestone 8 (on battery): Q1 to Q11 **PASS**, 1341 tests (0 skipped), coverage **95.8% counting lines and branches** (97.1% by lines alone; 3,114 of 3,418 branches taken), E2E and axe pass, perf within budget, 104 AT IDs.
- The 95% areas with branches counted: `normalize/` 99.5%, `match/` 98.4%, `scoring/` 99.1%, `search/query_parser.py` 99.0%, `ingest/liveness.py` 95.8%.
- Changes: `pyproject.toml` `branch = true`; `run_gate.py`'s per-area check adds branches; ACCEPTANCE Q5's wording. No app code changed. Also in this PR: PROGRESS's reminder of the `/code-review` and mutation testing for later, and CI run #65's pass on all three systems.
### CI on Linux only, D-102 (2026-12-17)
- Windows, run_gate.py --milestone 8 on f973113 (mains power): Q1 to Q11 **PASS**, 1341 tests (0 skipped), coverage 97.1%, E2E and axe pass, perf within budget, 104 AT IDs. The app code is the same as PR #28's, so this also settles #28's Q11, which had failed on battery (and on `main` too).
- Linux, `linux_gate.sh` in WSL Ubuntu (`--ci --e2e-elsewhere`) on dff210c (#27), c49e27c (#28) and f973113 (#29): Q1-Q3 and Q5-Q9 **PASS**, the AT and TODO checks pass, Q10 left to Windows; Q4 failed on all three only because `tests/unit/test_launchers.py`'s two `start.ps1` tests skipped ("PowerShell not found"). With PowerShell 7.7.1 for Linux installed in Ubuntu's home folder (the owner's OK), the rerun on dff210c, c49e27c and ac422df **PASS**: 1325, 1341 and 1341 tests, 0 skipped, coverage 97.0%, 97.1% and 97.1%.
- Changes: `.github/workflows/ci.yml` (Linux for PRs and `main`; `workflow_dispatch` with macOS, Windows or all), `run_gate.py --e2e-elsewhere`, `scripts/linux_gate.sh`; ACCEPTANCE §1 and §5, ROADMAP "How to work" step 6, CLAUDE.md, the milestone-gate and ship-roadmap-item skills.
### Patch round 5: P-042 to P-044 (2026-12-17)
- run_gate.py --milestone 8: Q1 to Q10 **PASS**, 1341 tests (0 skipped), coverage 97.1%, E2E and axe pass, 104 AT IDs. **Q11 FAIL:** AT-PERF-01's API p95 was 315 ms against 300 (Search page 377 ms of 600). Not this change: nothing here touches search, and `main` (b38fd67, checked out separately) failed the same test minutes later at 312 ms. The laptop was on battery (18%), which slows it; earlier full gates that day passed Q11. **To do:** rerun `uv run pytest -m perf` on mains power before merging.
- Changes (D-100): the orchestrator plans the boards discovery fetches (P-042); `JobDetail.apply_via` and the job page's "Open on <board>" (P-043); `normalize.company.is_placeholder`, used by the store before recording a discovered board and by Superpath's title split (P-044); the setup notices say a first refresh takes "a few minutes".
- New tests (16): `tests/integration/web/test_patch_round_5.py` (P-042 with a recording progress listener; P-043 on the job page after a Superpath refresh and for Himalayas, Adzuna, LinkedIn and Greenhouse links; P-044's placeholder names, Superpath's brackets, and a refresh whose undisclosed employers link boards). Each P test fails with its fix removed.
### Phase 2 item 3: Superpath's job feed (2026-12-17)
- run_gate.py --milestone 8: Q1 to Q11 **PASS** on the third run, 1325 tests (0 skipped), coverage 97.1%, E2E and axe pass, perf within budget, 104 AT IDs. The first run stopped at lint (three en dashes in the new test file; now written as escapes). The second failed only Q11: AT-PERF-01's API p95 was 350 ms against 300 (Search page 442 ms of 600); search code is unchanged, the perf tests then passed alone, and the full gate passed after.
- Changes (D-099): `connectors/feeds/superpath.py` (title split on " @ ", the Location/Type/Salary lines, places split at each country, the employer link as `direct_url`, `wants_superpath` with the ProBlogger fallback); registry, `sources_meta`, the profile editor's box, `superpath: true` on the bundled copywriting profile; SOURCES, ACCEPTANCE (connector list), ROADMAP item 3.
- New tests (32): `tests/integration/connectors/test_superpath.py` (29: the fixture's six items, how their places parse, places, locations, salaries, titles, when it runs, a refresh that stores the jobs and records the linked boards, the profile editor's box) and Superpath in the shared AT-SRC-02/03/04 tests (3). The privacy test now serves and expects the feed. The fixture (`superpath/feed_basic`) keeps the live feed's structure with fictional companies, links and summaries. Also run against the whole live feed (161 items) outside the tests: every item parses, and every place resolves to a country except two that give only "Onsite".
### Phase 2: P-035, "new" on Today (2026-12-17)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1293 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-098, the owner's decision): `today.triage_picks` counts each saved search's unseen matches (`triage.unseen_ids`, capped at `QUEUE_LIMIT`, shown as "200+") instead of the jobs found since the last visit; the "older jobs" note is gone and a help line says what "new" means; the empty state reads "Nothing new: you've seen every job in your saved searches."
- New tests (3): `tests/integration/web/test_today_new_jobs.py` (starting Triage and seeing one job leaves the rest on Today while the Saved searches page still counts since the last visit; jobs from before the last visit count until seen; a full queue is marked). Updated: the P-013 test, the Today page test and the Today E2E journey, which now checks the demo search stays listed with fewer new jobs after triaging one.
### Phase 2: P-041, SmartRecruiters empty boards (2026-12-17)
- run_gate.py --milestone 8: Q1 to Q11 **PASS** on the second run, 1290 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 104 AT IDs. The first run failed only Q1 and Q2 (one long line and the formatting of the new test file); the second ran after `ruff format`.
- Changes (D-097): SmartRecruiters' `board_name` opens `careers.smartrecruiters.com/{company}` (not followed) when the list is empty: the redirect to `jobs.smartrecruiters.com` raises NotFound, "Careers at <Name>" gives the name (`careers_page_name`), anything else keeps the board. `confirm` passes NotFound on for an empty board only. `careers.smartrecruiters.com` added to the connector's hosts.
- New tests (17): `tests/integration/test_smartrecruiters_check.py`, with two fixtures checked on 2026-12-17: `smartrecruiters/careers_page` (synthetic: the real page is about 100 KB of scripts with an error-tracking token) and `smartrecruiters/careers_page_unknown` (the real redirect, without its cookie and trace headers). With the `raise` in `confirm` taken out, 3 of them fail.
### Phase 2: board finder follow-ups, P-021 and P-038 to P-040 (2026-12-16)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1273 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-096): `Detection.reason` and `LookupFailed`, with `AddResult.finder_reason` deciding the offer (`no_board`, `page_error`, `unreachable`, `dead_board`); `board_finder.START_NOTES` and the `why` form field; the `empty_board` outcome; the connectors' `board_name` hook and Ashby's board-page reader; `PageScan.title` and `match/board_names.py` for the name warning on the check, in bulk add, `add-company` and `find-board`.
- New tests (33 cases): `tests/integration/test_board_finder_fixes.py` (28) and `tests/integration/web/test_board_finder_fixes_pages.py` (5). The Ashby board page is a synthetic fixture (`ashby/board_page`): the real page carries the company's account IDs.
- Checked by eye on a throwaway copy of the app with mocked pages and a scripted Claude (no key, no cost): the name warning on the check and in bulk add, and the empty-board result with "Watch it anyway". Not yet measured on real pages (needs a paid run).
### Phase 2: patch round 4, P-018, P-026 and P-034 (2026-12-16)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1240 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 104 AT IDs.
- Changes (D-095): `reachability.py` and `doctor`'s "Sources reachable" row (a TLS handshake per ready source's host, no request sent; per-company systems tested on a watched company's board; a source that doesn't answer is a warning); Setup's company-board fold and the folded plugin notice; Saved searches as cards below 48rem, with the summary wrapping at every width.
- New tests (32): `tests/unit/test_reachability.py` (20), four doctor tests in `tests/integration/test_cli.py`, `tests/integration/web/test_patch_round_4.py` (6), `tests/e2e/test_patch_round_4_ui.py` (2: Saved searches at 375 px with nothing past the right edge and a table at 1280 px; the Setup fold). The phone test first failed on the search summary: row headers never wrap (`tbody th`), now overridden for this table.
- Checked by eye in screenshots: Saved searches at 375, 820 and 1280 px, Setup steps 3 and 4.
### Phase 2 item 12: Claude board finder (2026-12-16)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1210 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 104 AT IDs (AT-AGENT-01..10 added). An earlier run passed too (1204 tests, 96.4%), but the `find-board` command was only 10.6% covered. Its tests were added, plus a fix so a run whose API client fails to build is still marked finished, and the gate was run again.
- Changes (D-094): `src/employmentmaxxing/agent/` (pricing, spend log, the two tools, the loop, the background manager); migration 0005 (`agent_run`); Settings section; "Ask Claude to look for the board" on the add-company result with a polled progress panel; `employmentmaxxing find-board`; `anthropic` 2.22.0 as a dependency, imported only when a run starts; `sk-ant-…`/`x-api-key` log redaction and the SDK loggers kept at WARNING.
- New tests (57): `tests/unit/test_board_finder_units.py` (11), `tests/integration/test_board_finder.py` (33), `tests/integration/web/test_board_finder_pages.py` (7), `tests/integration/test_cli_find_board.py` (5), plus one code-policy test. The model is scripted with real SDK message objects. One test runs the real SDK over a mocked transport with a hostile `ANTHROPIC_BASE_URL` and a second key in the environment. No test calls the API.
- Mutation-checked: turning off each of nine controls (link provenance, SSRF guard, check-without-fetch, confirmed-only answers, run cap, month cap, explicit base URL, off by default, escaping) made a test fail. Not yet run against the real API: that needs the owner's key and credit.
### Phase 2: patch round 3, P-019 to P-037 (2026-12-16)
- run_gate.py --milestone 8: Q1 to Q11 **PASS** on the second run, 1153 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 94 AT IDs. The first run failed only Q10: E2E-01 waited for `/search?welcome=1` (Setup now adds the profile), then found 6 sample jobs instead of 20+, because Load sample data opened on the remembered profile. Load sample data now opens `/search?sort=newest` (every sample job, the memory kept); the test and `test_demo_load_button` follow.
- Changes (D-093): Setup saves a search per picked profile and lands on Search with the first one applied; Search remembers the last profile (cookie); "Back to search" keeps the search; a score chip at the top of job pages; the header says OK, counts on and polls once a minute when idle (it missed scheduler refreshes); Sources folds the company boards and shows one notice; keyed sources start off; "e.g." placeholders; BambooHR's file hosts ignored; README update steps.
- New tests: `tests/integration/web/test_patch_round_3.py` (18). 12 of the first 13 fail on the old code (the blank-profile one passes either way). Checked by eye on a fresh install (the scheduler's first refresh, Search, a job page, Triage, Saved searches, Today, Sources at 561 px); P-034 and P-035 came from that and stay open.
### Phase 2: P-030, the Mac launcher (2026-12-16)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1135 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 94 AT IDs.
- Changes (D-092): `scripts/start.command` and `start.sh` stored as 100755; the AT-PLAT-05 launcher test runs the file itself on macOS and Linux instead of `bash <file>`; the README's Mac steps cover macOS 15 (Privacy & Security > Open Anyway), earlier versions, and a Terminal fallback.
- New test: `test_AT_PLAT_05_mac_and_linux_launchers_are_executable` reads the stored modes with `git ls-files -s` (fails on the old 100644 mode, checked on Windows). Gatekeeper on a downloaded copy isn't testable in CI.
### Phase 2 C3: faster relevance sorting (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1133 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 94 AT IDs. After the gate, one more test was added (`test_C3_relevance_with_profile_keywords`); ruff and the search tests (46) pass with it.
- Changes (D-091): `search/service.py` builds the whole `FROM … WHERE … ORDER BY …` in `_ordered`. Relevance with a search-box query reads `job_fts CROSS JOIN job` and orders by bm25, without the second index scan, the materialized ranks or the automatic index. The `_Where` collector remembers the text-query clause so the ranked query can leave it out.
- Measured with a probe on the perf data (50,000 synthetic jobs, 200 searches with 3 random filters, relevance and newest each): relevance median 31 → 18 ms, p95 194 → 99 ms, max 322 → 133 ms; newest p95 119 → 116 ms (unchanged code).
- New tests: `tests/integration/test_relevance_order.py` (10): eight queries and the query-plus-profile-keywords case give the same jobs in the same order as a ranking worked out in Python; a plan test asserts one `job_fts` scan and no MATERIALIZE or AUTOMATIC index (it fails on the old query).
### Phase 2: patch round 2, P-005 to P-017 (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q11 **PASS** on the second run, 1124 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 94 AT IDs. The first run failed only Q11 (AT-PERF-01 API p95 392 ms against the 300 ms budget, Search page p95 545 ms) while board detection ran against 72 real careers pages and a second copy of the app served the owner on port 8765. With the detection finished, the perf tests passed alone (2 passed) and then in the full gate.
- Changes (D-090): the Filters panel starts closed on narrow screens and counts the filters that are on; one "No jobs yet" with links instead of a terminal command; the welcome note matches the scheduler; an "Edit role profiles" link; a labelled, boxed dismiss reason; plain notes for link values the app doesn't know; the Daily email link; Setup's work-mode wording on profiles; the same box on every Setup step; Triage starts with new jobs and Today says how many older ones follow; a web-address check before any lookup; "No companies yet" and call-limit notes on source cards.
- New tests: `tests/integration/web/test_patch_round_2.py` (20) and `tests/e2e/test_patch_round_2_ui.py` (375 px and 1280 px layouts).
### Phase 2 item 9: contacts and referrals per company (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1104 tests (0 skipped), coverage 97.0%, E2E and axe pass, perf within budget, 94 AT IDs, alembic upgrade and check pass with migration 0004.
- Changes (D-089): a `contact` table (migration 0004, ON DELETE CASCADE from `company`) and `contacts.py` (add, change, remove, per-company summaries with the furthest referral state, an application's company by its job or its saved name, a typed company name found or added unwatched, safe "how to reach them" links); the People page and its HTMX forms (`web/routes/people.py`, `pages/people.html`, `partials/contact_*.html`; posts go to `/people…`, since `/companies/{id}/{action}` is taken); a people line on Companies rows, job pages ("You know 1 person at …" or "Know someone at …?") and a "People at …" section in the Tracker drawer. New tests: `tests/integration/test_contacts.py` (13: the service, bad input, safe links, finding a company, cascade, the page's add/edit/remove and their problems, the three places it shows) and `tests/e2e/test_people_journey.py` (keyboard-only add, edit and remove under the strict CSP; axe on the page with someone on it and Edit open, in all four themes).
- Checked by eye on the demo data: Companies row link, the People page after adding someone (notice, referral badge, email link, notes), and the job page line under the pay hint.
- CI's first run failed E2E on macOS only: the keyboard-only test changed the Referral dropdown with ArrowDown, which opens the menu on macOS instead of changing the value. The test now types the start of the option ("Ask", "Agr"), which works on every platform. Use type-ahead for dropdowns in keyboard-only tests.

### Phase 2 item 11: salary ranges by role and city (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1091 tests (0 skipped), coverage 96.9%, E2E and axe pass, perf within budget, 94 AT IDs. Run from a git worktree with no `PLAYWRIGHT_BROWSERS_PATH` set: E2E found the main checkout's `.playwright-browsers` by itself (new in this branch, `tests/e2e/conftest.py`).
- Changes (D-088): `pay.py` groups US-dollar pay stated in job ads (structured or parsed, never Adzuna's estimates) from the last 183 days by enabled role profile and metro, leaving out part-time, temporary and internship jobs; each job counts once per place at the midpoint of its yearly range; a range is the 25th to 75th percentile with the median, from at least 5 jobs. Insights shows the table (with no applications too); a job page says whether its pay is below, within or above the range, or what the range is when the ad gives none. New tests: `tests/integration/test_pay.py` (the numbers, what's left out, a job in two places, the hint's four wordings, both pages). The existing axe scans of Insights and the job page cover the new markup (the demo data fills 14 ranges).
- Checked by eye on the demo data: a Philadelphia copywriting job reads "Pays within the usual range for Copywriting & Content jobs in Philadelphia, PA ($77k–$108k, the middle half of 10 jobs with pay)".

### Phase 2 item 2: Jobvite (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1086 tests (0 skipped), coverage 96.9%, E2E and axe pass, perf within budget, 94 AT IDs. The first run's Q10 errored before running (62 errors in 19 s): this worktree had no `.playwright-browsers` folder, the same as BambooHR's; rerun with `PLAYWRIGHT_BROWSERS_PATH` pointed at the main checkout's folder.
- Changes (D-087): `connectors/ats/jobvite.py` reads each company's public careers page (`jobs.jobvite.com/{slug}/jobs`: every job, its place, department and "Hybrid Remote"/"Remote") and, for titles matching the profiles, the job page's schema.org `JobPosting` (exact `datePosted`, every place, pay, description); a redirect or 404 means no careers site. The JSON-LD helpers `locations_of`/`salary_of` are shared. Jobvite links (`/careers/{slug}` prefix too) recognised in `match/ats_urls.py` and removed from the unsupported list; Companies help text names Teamtailor and Jobvite. Fixtures `tests/fixtures/jobvite/` (two real boards and three job pages, anonymised); tests `tests/integration/connectors/test_jobvite.py` (19: AT-SRC-01/02/03/04/07, AT-DET-02, details only for profile matches, a failed detail not failing the board, not-found handling) and Jobvite cases in `tests/unit/match/test_ats_urls.py`.
- Live check 2026-12-11 (throwaway data folder): `detect` found a 52-job board from a job link; `add-company` watched two real boards (27 and 52 jobs) and refused a made-up slug ("Jobvite has no job board at that address"); a refresh stored 79 jobs: 15 with exact dates (the profile matches), 11 remote, 1 hybrid, 9 with pay.

### Phase 2 item 2: Teamtailor (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1055 tests (0 skipped), coverage 96.9%, E2E and axe pass, perf within budget, 94 AT IDs. (The first run failed Q1/Q2 on one over-long comment line in a test; fixed and rerun.)
- Changes (D-086): `connectors/ats/teamtailor.py` reads each company's `jobs.rss` (100 a page, page cap marks the board incomplete), exact `pubDate`, remote/hybrid/on-site from `remoteStatus`, offices in English, the company name from the feed title; Teamtailor links recognised in `match/ats_urls.py` (`.na` region kept in the slug) and removed from the unsupported list; companies added by link are named "Acme", not the slug (`ingest/detect.py`, `companies.py`). Fixtures `tests/fixtures/teamtailor/` (two real feeds, anonymised); tests `tests/integration/connectors/test_teamtailor.py` (AT-SRC-01/02/03/04/05/07, AT-DET-02) and Teamtailor cases in `tests/unit/match/test_ats_urls.py`.
- Live check 2026-12-11: detection and a refresh on two real sites (23 jobs in Europe, 7 in North America): 30 jobs stored, all with exact dates, pay read from the North American ads.

### Phase 2: patch round 1, P-001 to P-004 (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q11 **PASS**, 1023 tests (0 skipped), coverage 96.9%, E2E and axe pass, perf within budget, 94 AT IDs.
- Changes (D-085): the version on the Status page; `doctor.py`'s sources check reads each source's on/off switch (policy defaults with no database) and names those needing a key or the contact email; the reachability row points to the Sources page (P-018 open); the posted-date tooltip drops "via …" for first-seen dates (`web/cards.py`); BambooHR in the Companies help text. New tests: `tests/unit/test_cards.py`, four in `tests/integration/test_cli.py`, one assertion in `tests/integration/web/test_companies_pages.py`.

### Phase 2: plainer page wording (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q3 and Q5 to Q11 **PASS** (coverage 96.9%, E2E and axe pass with the footer gone, perf in budget, 94 AT IDs); Q4 failed on one test that still expected the old migration message ("newer than this copy"). With that test updated, the full unit/integration suite passed: 1017 tests.
- Changes: wording only (D-084) in `base.html` (footer removed), the Today, Tracker, Companies, Sources, Saved searches, Setup, Add application and Import pages, the job page, help text, the detection messages, the "first seen" date label, the Status line, the app's "isn't responding" message and two Status-page checks; the README's "From a terminal" section. Tests updated for the new strings.

### Phase 2 item 2: BambooHR (2026-12-11)
- run_gate.py --milestone 8: Q1 to Q9 and Q11 **PASS**, 1017 tests (0 skipped), coverage 96.9%, perf within budget, 94 AT IDs. Q10 (E2E) errored before running: this branch was built in a separate git worktree without the main checkout's `.playwright-browsers` folder, so Chromium wasn't found. Rerun with `PLAYWRIGHT_BROWSERS_PATH` pointed at that folder on the same code: 62 passed.
- Changes: `connectors/ats/bamboohr.py` (D-083): the whole board from `/careers/list`, details for matching titles with exact `datePosted`, pay parsed from `compensation`, the application form never stored; BambooHR links recognised as a supported board (any company subdomain) and job (`/careers/{id}`, `/jobs/view.php?id=`) in `match/ats_urls.py`; `bamboohr` added to the registry, the tier table and the company-board sources that liveness counts. New tests: `tests/integration/connectors/test_bamboohr.py` (AT-SRC-01, 02, 03, 04, 05, 07: mapping, list-only jobs, the remote flag and second location, the whole board in one request, details only for profile matches with a failed detail not failing the board, a job gone from the board closing after two misses, politeness, bad answers, adding by a job link with no detail requests, AT-DET-02 detection from a careers page's BambooHR embed), BambooHR cases in `tests/unit/match/test_ats_urls.py`. Fixtures `tests/fixtures/bamboohr/` recorded from a real board and anonymised.
- Live check (2026-12-11, a real five-job board, in a throwaway data folder): `detect` found it from the careers link; `add-company` confirmed 5 jobs; refresh fetched 5 (list only with the starter profiles; with no profiles, 5 details: exact dates, pay and descriptions, no form data stored).

### Phase 2 item 6: the Today page (2026-12-11)
- run_gate.py --milestone 8: **PASS** (exit 0) on the second run: Q1 to Q11 pass, 993 tests (0 skipped), coverage 96.9%, E2E pass, 94 AT IDs. The first run failed only Q11: AT-PERF-01 API p95 was 357 ms against the 300 ms budget while a demo server, `uv sync` and a demo load were running in other folders on this laptop. With those stopped, the perf tests passed alone (2 passed) and then in the full gate.
- Changes: `/today` (D-082) with the daily goal and streak, saved searches with new jobs to triage, follow-ups due and interviews coming up; the `daily_goal` setting; Today first in the navigation and `/` opening it after setup. New tests: `tests/integration/test_today.py` (local-day counting and the streak, the 366-day cap, triage picks with Strong/Good counts, unseen matches without saved searches, what counts as an interview, the page in each state, the setting's limits), E2E keyboard-only journey from Today into triage and back (`tests/e2e/test_today_journey.py`), and axe on `/today` in all four themes.
- Checked by eye in the browser pane (terminal theme, 800 px wide): the four sections stack in one column, the seven-day strip fits on one line, and the Strong/Good counts and Triage button wrap cleanly.

### Phase 2 C2: GitHub Actions on Node.js 24 (2026-12-11)
- CI-only change (`.github/workflows/ci.yml`, D-081); no application code changed since the C1 gate below, so the local gate wasn't rerun. The new action versions are checked by the PR's CI run (`run_gate.py --ci`).
- Same PR: the `ship-roadmap-item` project skill (the docs, commit, PR, CI and merge steps above as one checklist) and an "Ideas for later" list in the ROADMAP, starting with the owner's idea of finding up-and-coming companies in their fields.

### Phase 2 C1: rename a company (2026-12-11)
- run_gate.py --milestone 8: **PASS** (exit 0) on the first run. 983 unit/integration tests, coverage 96.9%, E2E pass, perf within budget, 94 AT IDs.
- Changes: Rename on every Companies row, with "Also use it for jobs already found and in your Tracker" (D-080). New tests: `tests/integration/test_rename_company.py` (watched Oracle board named by its code: jobs, search index, tracker snapshots, digest, the next refresh, name checks, key matching), Companies page tests (HTMX and plain posts, problems, CSRF/Origin), E2E keyboard-only rename, and axe on the open form in all four themes.
- Checked by eye in the browser pane (terminal theme, 800 px wide): the form fits the Actions column, and the "Renamed to …" notice shows after saving.

### After M8: add several companies at once (2026-12-11)
- run_gate.py --milestone 8: **PASS** (exit 0) on the first run. 976 unit/integration tests, coverage 96.9%, E2E pass, perf within budget, 94 AT IDs.
- Changes: bulk add on the Companies page and `add-company` with several links or `--file` (D-079).
- CI on PR #1 (run 6, commit 8e6d993) passed on Linux, Windows and macOS: the first macOS run to get a runner, confirming the ControlOrMeta+A fix.

### After M8: Neon Noir and Synthwave themes (2026-12-10)
- run_gate.py --milestone 8: **PASS** (exit 0) on the first run. 968 unit/integration tests, coverage 96.8%, E2E pass (axe on 9 pages in 4 themes), perf within budget, 94 AT IDs.
- Changes: two more themes (D-078) and content fingerprints on static links (D-078).

### After M8: Oracle Recruiting Cloud and sample-data removal (2026-12-10)
- run_gate.py --milestone 8: **PASS** (exit 0). 962 unit/integration tests, coverage 96.8%, E2E pass, perf within budget, 94 AT IDs.
- Changes: `oracle` connector (D-076), "Remove sample data" and sample marking, sample loader no longer touches real jobs (D-077).
- The run before this one failed on a registry test that listed sources in order (updated for `oracle`) and on AT-PERF-01 (API p95 328 ms). AT-PERF-01 then failed once and passed once run alone, and passed in this gate. Today's local API p95 readings ranged 158-330 ms against the 300 ms budget, with no change to the search code, so the margin on this laptop is thin.

### After M8: terminal theme and HTMX submit guard (2026-12-10)
- run_gate.py --milestone 8: **PASS** (exit 0). Q1-Q11 and AT all pass: 935 unit/integration tests, coverage 96.8%, E2E 33 passed (re-run: 33 passed), perf within budget, 94 AT IDs.
- Changes: owner-chosen terminal look (D-073), narrow-screen fixes, hold back form submits until HTMX is ready (D-074).
- Three earlier gate runs in this round failed: the E2E race fixed by D-074 (AT-TRIAGE-01 once, AT-A11Y-02 once), ruff format on a new test once, and AT-PERF-01 twice (API p95 up to 360 ms against 300) while a demo copy of the app was running on the same machine. AT-PERF-01 passed when run alone and in both gate runs after that copy was stopped.

### M8: 2026-12-10
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 935 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 96.8% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) | PASS |  |
| Q11 | performance budgets | PASS |  |
| AT | acceptance IDs have tests | PASS | 94 IDs covered |
| TODO | untracked TODO/FIXME in src/ | PASS |  |

Manual DoD items (ACCEPTANCE §5) still need evidence: live check (docs/LIVE_CHECK.md), usefulness smoke test, fresh-install test per OS, README content, CHANGELOG v1.0.0.

- Platform: Windows 11, Python 3.12.5, Chromium (Playwright) - local run.
- ATs covered: AT-PLAT-05 full (start.ps1 and start.bat bring the app up and /api/health answers; on Linux/macOS the same test runs start.sh / start.command); AT-SEC-05 (canary keys and SMTP password planted in .env, a real-looking refresh that sends them, a crash page, every export, a backup, the database files and logs scanned: no canary anywhere; fixtures clean); AT-SEC-06/07 (as before); AT-PRIV-02 (Delete all data refuses anything but the typed words, then removes the database, logs, backups and .env and keeps working on an empty database); AT-A11Y-01 (axe-core: 0 serious or critical on Search, Job detail, Tracker board and table, Companies, Settings, Saved searches, Insights and Sources, in light and dark); AT-A11Y-02 (keyboard only: search, open a job, save, mark applied, open the application, set a next step and due date, save); AT-UX-01 (empty states for no sources on, no results, no applications, no companies, no saved searches); AT-PERF-01 (50,000 synthetic jobs: API p95 158 ms, Search page p95 197 ms); AT-PERF-02 (200 boards at 300 ms latency: 44 s, at most 2 requests per host).
- Live check (docs/LIVE_CHECK.md): all six no-key sources returned real postings; Copywriting & Content 30 jobs from 5 sources and Security Engineering 48 from 4 (thresholds met); exact dates 0% (threshold not met: no employer boards were reachable through these feeds; see D-071). Adzuna/USAJOBS not checked (no keys).
- Deviations: [D-067](docs/DECISIONS.md) navigation · [D-068](docs/DECISIONS.md) backups and delete-all · [D-069](docs/DECISIONS.md) log redaction at the source · [D-070](docs/DECISIONS.md) database tuning · [D-071](docs/DECISIONS.md) live exact-date share · [D-072](docs/DECISIONS.md) deferred items and Docker
- Still open for v1 (DoD §5/§6): CI green on all three systems (needs the first push), the fresh-install test per system, the v1.0.0 tag, the colour and font choice, the exact-date threshold (needs watched companies or keys), and the owner's persona walkthroughs.

### M7: 2026-12-10
- run_gate.py result: **PASS** (exit 0)

| ID | Check | Status | Detail |
|---|---|---|---|
| Q1 | ruff check | PASS |  |
| Q2 | ruff format --check | PASS |  |
| Q3 | mypy --strict src/ | PASS |  |
| Q4 | pytest (unit+integration) | PASS | 923 tests, 0 failures, 0 errors, 0 skipped |
| Q5 | coverage thresholds | PASS | overall 93.7% |
| Q6 | network isolation (pytest-socket) | PASS |  |
| Q7 | fixture secret/PII scan | PASS |  |
| Q8 | dependency audit (pip-audit) | PASS |  |
| Q9 | alembic upgrade head + check | PASS |  |
| Q10 | E2E (Playwright) | PASS |  |
| Q11 | performance budgets (optional) | SKIP | required from M8 |
| AT | acceptance IDs have tests | PASS | 85 IDs covered |
| TODO | untracked TODO/FIXME in src/ (optional) | PASS |  |

- Platform: Windows 11, Python 3.12.5, Chromium (Playwright) - local run.
- Coverage note: 93.7% because two M8 modules (`data_admin.py`, `web/routes/settings_page.py`) were written while this run was going and were measured before their tests existed; the M7 code itself was at about 97% in the previous full run.
- ATs covered: AT-SAVED-01 (a saved search counts jobs first seen since it was last opened, two of three new jobs match; opening it resets the count, the banner says "2 new since your last visit" and those cards carry New); AT-TRIAGE-01 (E2E, keyboard only: j/k move, s saves, d dismisses, o opens the listing in a new tab (stubbed, nothing leaves the machine), a marks applied, ? opens help; after a reload the position and every state are stored, checked through the JSON API); AT-SCHED-01 (frozen clock: due at once when never refreshed, skipped while a refresh runs, next run 6 h after the last finished full refresh, the same for a freshly started scheduler; a failing tick doesn't stop the loop; `serve` starts and stops it); AT-DIGEST-01 (new jobs >= 55 from "Email me" searches only, follow-ups due today and overdue, HTML escaped; SMTP mocked: STARTTLS, login with the right password, send, quit; nothing sent on a quiet day; a refused login is reported plainly; the planted password never appears in logs, the database or messages); AT-JSPY-01 (no `python-jobspy`: app starts, card says not installed, sites skipped even when asked by name); AT-JSPY-02 (an enabled site doesn't run until the notice is acknowledged; the acknowledgment is stored with its time; Disable all withdraws it); AT-JSPY-03 (every mocked `scrape_jobs` call uses only allowlisted arguments, never login/cookie/proxy ones; no such setting exists in code, config or templates); AT-JSPY-04 (results_wanted <= 50 and within the 200-a-day budget; a second run within 6 h is skipped; the interval never goes below 1 h); AT-JSPY-05 (a 429 pauses that site for 24 h, its other queries aren't tried, other sites and Greenhouse carry on; a per-site block reported in `attrs["errors"]` works the same); AT-JSPY-06 (2,000 random filter combinations never produce an invalid JobSpy combination).
- Also checked: `python-jobspy==1.5.0` and its 144 pinned dependencies audited separately with pip-audit (no known vulnerabilities; the gate's audit only covers installed packages). Every page fits a 288 px wide screen (wide tables scroll inside their own box).
- Deviations: [D-059](docs/DECISIONS.md) navigation · [D-060](docs/DECISIONS.md) save from the results header · [D-061](docs/DECISIONS.md) no APScheduler · [D-062](docs/DECISIONS.md) JobSpy 1.5 details · [D-063](docs/DECISIONS.md) scraper sites as connectors · [D-064](docs/DECISIONS.md) saved search storage and New · [D-065](docs/DECISIONS.md) triage snapshot · [D-066](docs/DECISIONS.md) digest settings in config.toml
- Blocked on human: CI matrix (the M0-M6 commit is ready; the first push needs your GitHub sign-in). SMTP details only if you want the daily email.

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
- **v1.0.0 sign-off:** fresh install with the launchers on the owner's Windows machine and the copywriter's Mac, then tag (ROADMAP C4).
- **Optional live checks:** free Adzuna (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`) and USAJOBS (`USAJOBS_API_KEY` + contact email) keys, entered in Setup, to confirm those connectors against the real APIs.
- **Exact-date share (D-071):** needs real employer boards watched; the owners' company lists go into Companies > "Add several companies at once".
