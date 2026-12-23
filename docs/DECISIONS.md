# Decisions log (ADR-lite)

Add one entry per decision that the spec left open, or where reality differed from the spec. Newest first.

Template:
```
## D-<nnn>: <short title> (<YYYY-MM-DD>, milestone M<n>)
Context: what was unclear or different (link SPEC/SOURCES section).
Decision: what you chose.
Consequence: what this affects; follow-ups, if any.
```

## D-121: A site that turns programs away is left alone for a day (2026-12-23, before the C4 install)
Context: Workday's boards answer many requests with Cloudflare's bot check, whatever the pace (P-177). The app took it for a speed limit: it tried again up to three times, paused for an hour and said "rate limited". SPEC section 13 rules out getting round such a check. The owner chose "stop when refused" over dropping Workday.
Decision: An answer marked `cf-mitigated: challenge` ends that source's work at once: no retry, status `refused`, no request for 24 hours (the pause SPEC section 11 sets for a blocked scraper). That holds for every job board system, API and feed; a company's own careers page that refuses still concerns only that company. What was read before is kept and closes nothing. Workday's companies are read one after another, the one read longest ago first, so one refusal stops the rest and each gets its turn. A Workday company can be watched without being confirmed while Workday refuses. Sources, Companies and the terminal say so and point to the employer's own page.
Consequence: Workday's jobs stay incomplete, and on some days none come in. Someone who watches many Workday companies waits days for a turn. A wrong Workday link added while it refuses shows as "not found" only when its turn comes. The nightly look at saved jobs' own links (one visit a day each) is unchanged.

## D-120: The first refresh waits for Setup, and long writes make room for the user's (2026-12-23, before the C4 install)
Context: rehearsing a fresh install, "Save and start searching" failed. The scheduler had started a refresh of all starter profiles a minute after launch, before Setup was finished. Scoring its 6,107 jobs held the database for 54 seconds, while a save gave up after NFR-REL-2's 5.
Decision: While nothing was ever refreshed and Setup isn't done (`settings_store.setup_pending`), the scheduler doesn't refresh. A save waits up to 30 seconds, not 5. Scoring after a refresh, at night and with `rescore` commits every 100 jobs; storing one source batch stays a single transaction (NFR-REL-1). When a source cuts a run short, the jobs it had already sent are kept, and since the read wasn't complete no job is closed because of it.
Consequence: during a real first refresh of 5,725 jobs, the longest wait for a save was 2.2 seconds. A scoring run that is interrupted leaves some jobs with older scores until the next one. "Refresh now" and the `refresh` command still work before Setup.

## D-119: Connections go only to the address that was checked, and sources only to their own hosts (2026-12-23, patch round 8)
Context: The owner asked whether pages the app opens could be used against it. D-027 accepted one gap: a name could answer with a public address for the check and a private one for the connection (DNS rebinding). Connectors build some addresses from stored data, which an imported setup file can bring along (P-090), and small hostile pages could keep the app busy for minutes (P-127, P-168, P-169).
Decision: Every client the app makes connects through `ingest/addresses.py`: it looks the name up once, refuses it unless every address is public, and connects to one of the addresses it checked; TLS still verifies the name. It sets httpcore's network backend, which httpx offers no public way to do, so a test fails if an update moves it. Behind a proxy the proxy looks names up, so there only the checks before each request apply. A source's requests must go to a host it declares, over https. Pages are read by our own linear-time reader, and what a listing may hold has generous limits.
Consequence: D-027's residual risk is closed, except behind a proxy. The Claude client isn't covered; its address is fixed.

## D-118: An alert goes out after a refresh, only for Strong matches of searches that email (2026-12-23, phase 2 item 4)
Context: ROADMAP item 4 asks for an email within a couple of hours of a refresh finding a Strong match, with its own on/off and a cap per day.
Decision: `notify/alerts.py`, off by default, uses the daily email's mail settings and its "Email me" switch per search, so there's nothing else to set up. After each full refresh has finished, the scheduler's next tick emails the jobs that were first seen in the last day, score 75 or more and haven't been opened, saved, dismissed or sent before. At most `alerts_per_day` (3) emails a local day; what misses out goes with the next one while it's still new. Each refresh gets one attempt, also when the mail server refuses: asking every minute with a wrong password could lock the user's email account. `refresh --alert` does the same from a scheduled task.
Consequence: alerts come within a minute or two of a refresh, so how fast they are depends on `refresh_interval_hours` (6) and on the app running (D-109). "Run now" for one source and a newly watched company's first fetch don't send one; the next full refresh does. The daily email repeats jobs that were already in an alert.

## D-117: Adding a company by its website follows the site's own careers links (2026-12-22, phase 2 item 1)
Context: ROADMAP item 1. Pasting a company's home page found a board on 1 of 71 real companies, and pasting its careers page on 23: the board is usually linked a page or two further on.
Decision: when a page shows no board, `detect` follows links whose words or address say careers, jobs or open roles and nothing else (`ingest/careers_links.py`), on the company's own site or a domain with its name in it. It opens at most four such pages in 25 seconds, then one job's own page, which often names the board or holds the job data. A board whose name doesn't look like the company's (P-038) is only used when nothing better turns up, and keeps its warning. It never guesses a board from a name, and every page goes through the SSRF guard. Jobs read from a company's own page are now stored under that site's name plus their number (P-063).
Consequence: 27 of the 71 from the home page and 31 from the careers page, all the known right board except Peloton's, which carries the warning. Works in bulk add and on the command line too, and the paid board finder is needed less often. Sites that build their pages with scripts or refuse programs (HTTP 403) still need the board finder or a pasted link. Migration 0007 rewrites the stored job numbers. At most 50 jobs are followed on a company's own page.

## D-116: Resume and cover-letter files live in the database, and applications name them (2026-12-22, phase 2 item 8)
Context: ROADMAP item 8 asks for a small library of the user's files, recorded per application, opened with one click, with reply rates by version in Insights. `resume_version` was already a free-text name that people (and imported spreadsheets) had filled in.
Decision: a `document` table (kind, name, file name, content) in the database, so backups, restoring, updates and "Delete all data" cover the files with no code of their own. Applications keep storing a **name** (`resume_version`, new `cover_letter_version`), matched whatever its capitals and spacing: names typed before keep working, the CSV stays readable, and history stays when a file is removed. A version's file can't be replaced, only added under a new name, so an application always opens the file it was sent with; renaming a version renames it in the tracker. Files are limited to 5 MB (each backup holds them all) and to PDF, Word, OpenDocument, Pages, RTF, TeX and text, and are only ever offered as a download (`application/octet-stream`, `attachment`). Naming a cover letter records that one was sent.
Consequence: migration 0006. The database and each backup grow by the size of the files. Exports hold the names, not the files. Insights has two more tables; with few applications per version they say so, and a difference between versions can come from the jobs they were sent to. The app doesn't read, change or write resumes (no AI writing features).

## D-115: What the job history says about how a company hires (2026-12-22, phase 2 item 5)
Context: ROADMAP item 5 asks for patterns such as "posts this role about monthly" and "usually closes in ~3 weeks" from data the app already has. The obvious average over closed jobs misleads: on simulated boards it gave a quarter to three quarters of the true time where the source gives no dates or only "30+ days ago", where the board was new, and where some jobs are never taken down. With dates it did as well.
Decision: `hiring_patterns.py`. How long jobs stay open is the age by which half are gone (Kaplan-Meier: open jobs count too, and a job first seen at 10 days old joins at that age), from the company's own board only; jobs of unknown age ("30+ days ago", or undated and there at the first read) are left out. It needs 5 jobs watched at every age up to the answer, and 5 closed; if most are still open after a month or more, it says "longer than". A title's rhythm needs 3 times at least a week apart, counted within the employer's board or within Hacker News, never added up, because one opening can be in both; other sites repeat one opening under many ids. "Often lists the same job again" needs 5 jobs and one in five. Threads count from 3. Undisclosed employers ("Confidential") have no patterns. Every sentence says how much it's based on.
Consequence: one line on job pages, and lines under "Open jobs" on Companies. No new data, no migration, no effect on the Real Job Score. Small companies stay quiet for weeks. A closing is dated halfway between the last read with the job and the read that missed it, so long breaks from the app make the times vaguer. A rhythm over openings with the same title can be steady hiring rather than an evergreen role; the text doesn't claim either.

## D-114: Updates work on a copy, and a damaged database has a way back (2026-12-22, P-082 to P-085, P-087, P-088, P-093, P-094)
Context: D-109 put the backup back only when a migration raised `MigrationError`; a closed window or a power cut left the database half-changed for good. A damaged database ended in a traceback, the only restore was inside the running app, and damaged backups pushed out the good ones.
Decision: `recovery.py`. An update migrates a copy beside the database (`.employmentmaxxing.db.restoring`) and swaps it in with one `os.replace`; the first start, with nothing to keep, builds a new file the same way. Before copying, the app makes sure no other program has the database open, and refuses otherwise. SQLite's "corrupt" and "not a database" answers, or a failed `PRAGMA quick_check` of a backup's copy, count as damage. Then no backup is made and none is deleted. Started in a window, `serve` offers the newest backup that passes the check, with "no" as the default; `employmentmaxxing restore [NAME] [--list] [--yes]` does it without the app. A restore over a damaged database keeps its files in `damaged-<UTC stamp>`, because they can't be backed up. In the copy folder each data folder has a subfolder of its own (`employmentmaxxing-<id>`, the id kept in `backups/.copy-folder`).
Consequence: no migration of the schema. This replaces D-109's "puts that copy back". An update needs free disk space for a second copy of the database while it runs. `damaged-…` folders are never deleted by themselves, only by "Delete all data". A data folder copied to another computer keeps its id, so both write into the same subfolder until one gets another copy folder. A database an older version already left half-changed isn't repaired; `restore` brings back the backup from before that update.

## D-113: Places, pay and hidden companies in search results (2026-12-22, P-111 to P-113, P-146 to P-154)
Context: "DE", "CA" and "IN" are both US states and countries; a description can name several amounts; talent-pool phrases matched inside other words; V2 fired for jobs that were on the employer's board under another place; and FR-602 kept Search's "Never these companies" as a global list, which the app never did and which would make one search change all others.
Decision: A two-letter code is a country where the source has a country field, or where no state has that code; otherwise it's a state, except for a short table of large cities ("Berlin, DE"). Regions abroad are dropped, so "Toronto, ON, CA" is Toronto, Canada. Money beside words such as bonus, budget or insurance isn't pay; of the rest, an amount named as pay wins, then a range or one with a unit, then the first; above $5 million a year nothing is. Talent-pool phrases are whole words, and general applications are recognised by title. V2 needs that the employer's board has no open job with the same normalized title. Hidden companies are a list of their own in Settings, matched on whole words of the name and part of the setup export; the field on Search counts for that search only. A profile's minimum salary keeps jobs whose pay is unknown or not in dollars.
Consequence: `RULES` is raised to 3, so places and pay of stored jobs are worked out again at their source's next read (D-112), which takes longer once. Scores change at the next rescore. A small town abroad written with a code that is also a state ("Kiel, DE") is still read as Delaware when it comes as free text.

## D-112: Every opening on an employer's board is a job, and stored jobs follow the rules (2026-12-22, P-142 to P-145)
Context: the independent code review found four ways a real job never reached the user. FR-407's `token_set_ratio` gives 100 when one title contains the other, so "Security Engineer" vanished into "Senior Security Engineer"; "Distributed Systems" was cut from titles as a place; and mentions of interns, or of being 18, set the wrong type or years. Titles, types and years are stored, so fixing the rules alone changes nothing for jobs the app already has.
Decision: On an employer's own board (tier 1), two ids up at the same time are one job only when title, places and description are word for word the same (the owner's P-061 rule, now also for merging); where a description wasn't read, the title decides. Other sources repeat one opening under many ids, so they still merge by title. FR-407 rule 3 uses `token_sort_ratio` ≥ 92, and never joins titles of different seniority or level ("II" and "III"). A title part goes only when every word is a place, a work style or filler; a type in a description needs wording about this role; ages and years in business aren't experience. The posting's content hash starts with the number of the rules (`RULES` in `ingest/store.py`): raising it makes the next read of each source work every posting out again, from what the source says rather than from the database, which doesn't keep the source's own type field. That read also takes wrongly merged postings apart (`ingest/openings.py`): the listing the job shows keeps the job and everything the user did with it; the others go to the job they belong to or get one of their own, with their own first-seen date; and reposts and date refreshes that came only from the merge are removed.
Consequence: no migration. The first refresh after updating takes longer and reports most postings as updated, and companies with many openings show more jobs, which aren't marked "New" because they were first seen earlier. Two openings that differ in a few words of text now show as two jobs with the same title. Jobs no source lists any more keep the old reading until they go stale. A listing that had already closed isn't split off, so a false repost from one can stay.

## D-111: What keeps a job open, what closes it, and what a repost is (2026-12-22, P-057 to P-061, P-070 to P-072)
Context: the independent code review found eight blockers in refreshes and matching. D-046 let a job follow its company board for good, even one that's gone or no longer watched, and closed jobs by date or link with no way back; D-047 called every further id of a role a repost, also when a board lists the role several times at once.
Decision: A board posting vouches for its job (open, "On company site", V1) only while it has been seen within `stale_after_days`. Closing dates count to the end of the day in the last US time zone, unless the source's own zone is known (USAJOBS: Washington). A job closed by its date opens again when the date moves or goes; one closed by a link check gets one more check if its source has listed it since. The owner's rule for reposts: a new id counts when the job had closed, when the earlier id has come down, or when it repeats an earlier one word for word (title, places, description); ids first seen in the same refresh never count, and in a source read only in part a missing id isn't taken as gone. Jobs under a stand-in name ("Confidential") are matched only by a link to the same board job. Any error in one source, item or link check stays there, and the scheduler waits 15 minutes after a refresh that stopped early.
Consequence: no migration. Repost counts and merges already stored aren't corrected. On the first refresh after updating, jobs of boards not read for `stale_after_days` turn "Possibly stale". A hidden employer's job that two sources list shows up twice. Because a bare date runs to the end of the day in Hawaii, a job can stay open a few hours past its closing day elsewhere.

## D-110: What the user typed is never lost on the way (2026-12-22, P-080, P-081, P-097 to P-101)
Context: the independent code review found seven ways to lose or change what the user had entered, all marked as blocking v1.0.0: two in restoring a backup, one in Setup, four in the Tracker. The owner chose to fix these first, and left what unsaving a job does to its notes to the reviewer.
Decision: A restore changes nothing until the backup has been unpacked beside the database, checked (`PRAGMA quick_check`, an `alembic_version` table, a readable `config.toml`) and migrated there; then come the safety backup, the settings files, and last the database, swapped in with one `os.replace`, and the running app takes on the restored settings. Setup saves nothing while `role_profiles.yaml` can't be read. A snapshot of a known job lists the fields the user typed (`typed`), and retaking it at apply time (D-053) keeps those; one from before this has no list, so every editable field in it counts as typed. Unsave and Dismiss still take a job out of the tracker (D-052), but only when nothing was added to its application: no field filled in, no corrected detail, no move in its history. Otherwise it stays, and the page says so. The details form sends the status, applied date and next step it was drawn with, and a field the user didn't alter keeps its current value; "Save and mark … done" is a second submit button of that form.
Consequence: no migration (`typed` lives in the snapshot's JSON, and neither the page nor the CSV export shows it). An application saved before this whose job has since been re-titled or re-priced by the employer keeps its old title and pay when marked applied, and stays when unsaved, because the app can't tell that from the user's own correction. A restore needs free disk space for a second copy of the database while it runs. The 15 other blockers are still open in PROBLEMS.md.

## D-109: Data kept safe across new versions; the app stays local (2026-12-21, ROADMAP C5)
Context: the owner will start using the app for real while it keeps changing, and asked whether hosting and data storage should be rethought first. They chose to stay local (one copy per person, refreshes only while the app is open) and to make sure new versions can't lose data. Starting a new version migrated the real database with no copy first (Alembic's SQLite DDL isn't transactional, so a failing migration could leave it half-changed), backups were only made by hand, the newest 10 of any kind were kept, and all of them sat on one disk.
Decision: `backups.py`. `open_context` backs up a database from an older schema (`before-upgrade`, with `schema_from`/`schema_to` in `about.json`) before migrating, and if the migration fails puts that copy back and says so in the MigrationError; a new or current database makes no backup, a newer one is refused untouched. The scheduler makes a `daily` backup on its first tick of each day in the user's time zone, before that tick's refresh; a failure is logged and doesn't stop the refresh. Each kind keeps its own newest: 7 daily, 5 before-upgrade, 10 of the others (by hand, before-restore). A backup is written under a hidden `.partial` name and renamed when complete. A restore whose migration fails puts the state from before the restore back. An optional `backup_copy_dir` (Settings: a full path to an existing folder outside the data folder) gets a copy of every backup, pruned the same way; one that can't be reached is logged and shown on Settings. `test_D109_every_migration_keeps_every_row_and_value` fills every table and applies each migration in turn, failing if any row or stored value is lost; it covers future migrations without changes.
Consequence: no migration. On the owner's data (85 MB, about 2,800 jobs) a backup is a 25 MB zip made in about 5 seconds, so start-up after an update takes that much longer and the folder holds about 250 MB in normal use (up to 800 MB if every kind is full). Going back to an older version after an update still means putting the "Before an update" backup's database in place by hand, since an older app refuses a newer database. No hosting, accounts or sync are planned (README "Limits").

## D-108: Hacker News "Who is hiring?" keeps only posts that name a profile's role (2026-12-21, ROADMAP item 3)
Context: the owners picked Hacker News's monthly thread next (D-106). A thread has about 230 posts of every kind of tech job; storing them all would fill Search with unrelated jobs and let the 37 board links a month auto-watch unrelated companies, as Superpath's did (P-045). ROADMAP item 3 left the choice open ("ask the owner if it isn't clear"); the owners were away, and filtering matches how every other keyword source works (it fetches only what the profiles search for).
Decision: a `hackernews` api connector (tier 2) reads the newest "Ask HN: Who is hiring?" story (HN Search API by Algolia, two requests, `min_interval` a day) and keeps a post only when its header or a short role line names a `title_any` term of a profile that reads it; that role is the title, one posting per post, the whole post is the description, `created_at` is `approx` (companies repost monthly). `sources.hackernews` is on unless a profile sets it to `false` (the four starter profiles set `true`), because the filter already keeps a profile's jobs to its own titles; the profile editor has a box for it. Only kept posts' links reach discovery.
Consequence: about 20 jobs a month for the starter profiles (21 of December's 229: 15 for the two security profiles), most from small companies posting directly, and a few new boards discovered. Posts that describe roles only in sentences are missed. To keep every post instead, `fetch` would yield all posts (title from the header's second part) and HN's links would need leaving out of discovery; the owners can ask for that. Checking it live found P-055 (a card's "Next run" ignored the source's own gap between runs) and P-056 (the apply button called an Indeed link "company site"), fixed in the same PR. The owner confirmed both choices on 2026-12-21: match on the profiles' terms like every other source, on for every profile.

## D-107: Patch round 7, from the copywriter's click-through (2026-12-21, P-050 to P-054)
Context: a sixth click-through, as the copywriter, found Search still empty after the first refresh until reloaded (P-050), Today calling the automatic "Follow up" an interview once an application reached Screening (P-051; D-082 counted every next step in Screening or Interviewing), idle progress texts left in the accessibility tree by `opacity: 0` (P-052), source cards saying "When you refresh" under the scheduler (P-053), and the 18 companies with matching jobs scattered among 88 auto-watched boards (P-054, after D-101).
Decision: the poll that sees a refresh end (HTTP 286) sends `HX-Trigger: {"refresh-finished": {"new": N}}` (plus "companies-changed" after a company fetch, as D-105); Search's "No jobs yet" reloads its results on that event, and with results on screen `app.js` shows "The refresh brought in N new jobs. Show the latest results" rather than swapping the list. `today.is_interview` never counts a next step that is just "Follow up" (any case); FR-904 still sets it, and moving on doesn't clear it. `.htmx-indicator` is also `visibility: hidden` while idle. With the scheduler on, cards say "With the next refresh, in 5 hours" (`scheduler.next_refresh_at`), or "within a minute" when it's due. `list_companies` puts the most matching jobs first, ties and the rest A to Z, with a line above the table saying so.
Consequence: no migration or new setting. The "refresh-finished" event is there for other pages to use (Today's counts, for one). A refresh that starts and ends between two of the idle header's once-a-minute looks sends no event, which only short company fetches can do.

## D-106: The owner's priorities after the security click-through (2026-12-21)
Context: the 72 real careers pages measured for the board finder (`docs/eval/`) use none of the enterprise systems ROADMAP item 2 lists next (iCIMS, Taleo, SuccessFactors); the only unsupported systems among them were Comeet (2 companies) and Gem (1). The security click-through left P-046 to P-049 open, and a wrong line in PROBLEMS.md about which boards the finder found.
Decision: the owner chose to fix P-046, P-049 and the wrong line (patch round 6, D-105), to leave P-047 (copywriter-only search examples) and P-048 (Insights' first-week yield) open as unimportant, and to hold the enterprise systems until a "Not supported yet" row in the owners' own bulk adds asks for one. Next: Hacker News "Who is hiring?" (item 3), hiring patterns per company (item 5) and the v1.0.0 release (C4).
Consequence: ROADMAP item 2's enterprise line is on hold. Résumé versions (item 8), adding a company by its website (item 1) and faster alerts (item 4) weren't picked this time; they stay in the ROADMAP, after those three.

## D-105: A newly watched company's jobs are fetched at once (2026-12-21, P-046, P-049)
Context: watching a company only confirmed its board (one request, for the job count); its jobs came with the next scheduled refresh, 6 hours away by default, and the Companies page said "0 (96 on the board)" without saying why. A finished bulk add also left the list below it empty until a reload.
Decision: Watch, "Add several companies at once" (once, when the list is done) and Watch on the Discovered tab call `RefreshManager.fetch_companies`, which runs a refresh of just those boards (`Orchestrator.refresh(company_ids=…)`: company-board sources only, no maintenance pass, not recorded as the scheduled refresh). If a refresh is already running, the boards are fetched as soon as it ends, since it planned its boards before they were watched. The Companies tabs and table reload on a "companies-changed" event, sent when a bulk add finishes and when such a fetch ends; `app.js` skips that while a Rename is open or focus is in the list.
Consequence: watching costs one more request per board (the check, then the jobs). The header shows the fetch's progress like a refresh, and its "Last refresh" time is the fetch's, as after a source's "Run now". The CLI's add commands still don't fetch; `employmentmaxxing refresh` does.

## D-104: CI runs on all three systems again (2026-12-17)
Context: D-102 cut CI to Linux to stay inside a private repository's free Actions minutes. The owner then made the repository public, which makes GitHub's standard runners free, and CI run #65 passed on `main` on Linux, Windows and macOS.
Decision: Pull requests run the gate on Linux, Windows and macOS again, and pushes to `main` run Linux and Windows, as before D-102. "Run workflow" now defaults to all three. The local full gate on the owner's Windows machine still comes first (it's the only one that runs Q11), and `linux_gate.sh` stays as the fallback if CI can't run.
Consequence: Each PR is checked on every system it ships to before it merges, macOS included. A macOS job that gets no machine is re-run; the owner still pays nothing for Actions.

## D-103: Coverage counts branches (2026-12-17)
Context: The owner asked how to tell whether the testing is good enough. Line coverage counts an `if` as covered once its line runs, even when the other way through it never does, so the 97.1% overstated what the tests exercise.
Decision: `pyproject.toml` turns on branch coverage, and Q5 counts lines and branches together, overall and for the 95% areas (the gate's per-area check now adds branches the way coverage.py's own total does). The thresholds stay as they were.
Consequence: Coverage reads 95.8% instead of 97.1%: 304 of 3,418 branches are never taken by a test. Every 95% area still passes (`ingest/liveness.py` is closest at 95.8%). Coverage still shows only what runs, not what's checked; mutation testing, which measures that, is listed in PROGRESS for when the owner asks.

## D-102: GitHub CI runs Linux only; Windows and Linux are also gated on the owner's machine (2026-12-17)
Context: The repository is private, so Actions minutes come out of the free plan's monthly allowance ($12). December's PRs used all of it by the 17th (Windows $5.67, macOS $4.82, Linux $1.51; about 75 cents a PR), after which GitHub stopped starting jobs ("recent account payments have failed or your spending limit needs to be increased") and PRs #27 and #28 got no CI. The owner doesn't want to pay for CI.
Decision: The workflow runs the gate on Linux only, for pull requests and pushes to `main`; Windows and macOS run in CI only when started by hand (Actions tab, "Run workflow"), as for the release (ACCEPTANCE §5). Before each merge the full gate runs on the owner's Windows machine (with E2E and Q11, the latter on mains power), and when CI can't run, `linux_gate.sh` runs Q1–Q9 on Linux in WSL Ubuntu, in a separate clone. Its E2E is left to Windows (`--e2e-elsewhere`), because Chromium can't start in WSL without system packages that need the owner's password.
Consequence: CI should stay free (Linux used $1.51 in a busy month). macOS is checked only before a release, so a macOS-only problem would show up late; the code has no macOS-specific paths besides `start.command`. If the owner installs the WSL browser packages, `EMX_LINUX_E2E=1` adds E2E on Linux.

## D-101: Keep auto-watching the boards Superpath links to (2026-12-17, P-045)
Context: Discovery auto-watches every company board an aggregator's job links to (FR-303), and Superpath's links mostly go to employer boards: a fresh copywriter install watched 91 companies (4,136 jobs, 15 of the companies with a job matching the profile) after one refresh, which took about 3 minutes instead of 25 s.
Decision: The owner chose to keep FR-303 as it is: the extra boards are useful for now, and the copywriter will add their own keywords to the profile later.
Consequence: Refreshes check more boards and the watched list grows by roughly 40 a week until the 300 cap, after which new boards go to the Discovered tab. If refreshes feel slow, the owner may revisit it; the alternatives (watch only boards whose job matches a profile, or list them all under Discovered) are in PROBLEMS.md under P-045.

## D-100: Where the apply button goes, and placeholder company names (2026-12-17, patch round 5)
Context: FR-702 names the job page's button "Apply on company site", but it links to the best URL there is, which for a job known only from a job board is that board's page (P-043). And discovery named a newly found board after the job that linked it, even when that name was a stand-in such as "<UNKNOWN>" or "[Stealth Mode Startup]" (P-044).
Decision: The button keeps FR-702's label when the link is a company board system's (tier 1) or leaves the job board's own site; when it stays on the board's site (the board's attribution address or API hosts, compared by their last two name parts) it says "Open on <board>". `is_placeholder` in `normalize/company.py` spots stand-in names (Unknown…, Confidential, Undisclosed, Stealth [Mode] [Word] [Startup/Company], N/A, TBD, brackets ignored); discovery passes no name for those, so the board is named from its address (`register_discovered`'s existing fallback).
Consequence: The label is accurate for aggregator-only jobs; the link itself is unchanged. A real company whose name starts with "Unknown" or is exactly "Stealth <word>" would have its board named from the address instead, which the Rename button fixes.

## D-099: Superpath's job feed for the copywriter (2026-12-17, ROADMAP item 3)
Context: The research in `docs/research/copywriting-sources.md` found one strong new source for the copywriting profile, Superpath's hand-picked content marketing job board, which publishes an RSS feed; the owner chose it on 2026-12-17. The feed's titles carry the company ("Role @ Company"), its links mostly go to the employer's own posting, and its summaries end with Location, Type and Salary lines (SOURCES.md, "Superpath Jobs").
Decision: A `superpath` feed connector (tier 3, like ProBlogger): `pubDate` is `approx`, the salary line is structured, places are split at each country (with "England, United Kingdom" kept as one) and the region dropped outside the US, the employer link is the `direct_url` so discovery finds those boards (and, by default, watches them: P-045), and the summary is not a full description. It runs when a profile sets `sources.superpath: true`; a profile without the key follows `problogger`, so a copywriting profile saved before this change gets it too. The bundled copywriting profile sets it, and the profile editor has a box for it.
Consequence: One more request an hour for copywriting profiles, about 40 hand-picked jobs a week, many with salaries, and new agency and brand boards found through their links. A security profile is unaffected (the key is false there). If Superpath changes its summary lines, jobs still come in with their title, company, link and date, only without location, type or salary.

## D-098: On Today, "new" means not opened yet (2026-12-17, P-035)
Context: FR-606 defines a saved search's "new" jobs as those first seen after its `last_viewed_at`, and opening its Triage counts as a visit. So after triaging 1 of 54 jobs, Today said there was nothing new while Triage still held 53 unopened jobs (P-035). The owner decided that to the user, "new" is a job they haven't opened yet.
Decision: Today's "New jobs to triage" counts each saved search's matches not opened or shown in Triage yet: the same jobs (at most 200, then "200+") Triage goes through, with a line saying what "new" means. The "N older jobs you haven't opened" note (P-013) goes, since those jobs are now in the count. Triage still starts with the jobs found since the last visit. The Saved searches page ("New since you last looked") and the daily email keep FR-606's meaning.
Consequence: Today keeps a saved search listed until its jobs have been seen, and its number can be larger than the Saved searches page's. The page no longer computes the since-last-visit list, so it does one query less per saved search.

## D-097: An empty SmartRecruiters board must prove the company exists (2026-12-17, P-041)
Context: SmartRecruiters' postings API answers 200 with `totalFound: 0` for any company name, even a made-up one (SOURCES.md, observed 2026-12-09), so checking a SmartRecruiters link never failed. The board finder's second run "confirmed" four SmartRecruiters names with 0 jobs that don't exist or belong to another company, and a mistyped link in Add a company was accepted the same way. Checked 2026-12-17: the public page `careers.smartrecruiters.com/{company}` answers 302 to `https://jobs.smartrecruiters.com` for a name no company has and 200 "Careers at <Name>" for a real one (in any letter case); a few big employers redirect it to their own careers site (Bosch Group to jobs.bosch.com).
Decision: When the list is empty, the SmartRecruiters connector's `board_name` hook (D-096) opens that page once: the redirect to SmartRecruiters' own job search raises NotFound, which `confirm` passes on for an empty board only, so the check says there's no board there and the finder's link check answers `no_board`; "Careers at <Name>" gives the board's name; a redirect anywhere else, or a page that can't be read (an error, 404, a failed connection), keeps the board as before. A list with jobs proves the company exists, so it costs no extra request. `careers.smartrecruiters.com` joins the connector's hosts (reachability still tests the API host, listed first).
Consequence: Adding an empty SmartRecruiters board takes one more request, and its name now shows: a real board of another company (Etsy's guess was "desm"'s) is still accepted, but its name gives it away to the owner and to Claude. Refreshes of watched companies don't change (the check runs only when a board is added or found). If SmartRecruiters changes where the page sends unknown names, empty boards are kept again, as before this fix, rather than refused.

## D-096: The board finder's follow-ups: offered on more failures, empty boards, Ashby names, wrong-company boards (2026-12-16, P-021, P-038 to P-040)
Context: The finder's first real run (71 careers pages, D-094) showed four gaps. It was offered only when a page opened and showed no board, so the 17 pages that refused the check (HTTP 403/429), were gone (404, unknown host) or linked a dead board (Grammarly) never got it, though 19 of Claude's 23 boards needed nothing from the page (P-021). A board with 0 open jobs counted as found (Spotify, P-039). Ashby boards had no name, because Ashby's job API leaves it out (P-040). And detection, without Claude, matched Peloton's page to an unrelated clinic's BambooHR board found in its code (P-038).
Decision: Detection records why it found nothing (`no_board`, `page_error`, `unreachable` for a host with no address or a failed connection, a new `LookupFailed` subclass of `BlockedURL`), and a board linked from the page that answers 404 is `dead_board`. The finder is offered for those four, never for a private address, an unsupported system, a busy board or a board link the user pasted. The reason reaches Claude only as one of three fixed sentences the app wrote (`START_NOTES`); the form's value is checked against their keys, so nothing a page or form says gets into the prompt. A board confirmed with no open jobs ends a run as `empty_board`: "found a job board, but it lists no open jobs right now", with "Watch it anyway"; the prompt tells Claude to keep looking past such boards. Checking a board whose jobs don't name the company asks the connector's new `board_name` hook (one request at most; errors only lose the name); Ashby's reads `organization.name` from `window.__appData` on `jobs.ashbyhq.com/{board}`, else the page title without " Jobs", parsed as data and never run. A board found in a page's code whose slug and name both look unlike the page's domain and title (case, spaces and filler words such as "inc", "hq" or "health" ignored: `match/board_names.py`) gets a warning on the check, in bulk add, in `add-company` and in `find-board`; it never blocks.
Consequence: With the finder on, about 17 more of the 71 pages get the offer; whether Claude finds their boards needs a second paid run (about $1.50, the owner's call). Without the finder, nothing changes apart from the Ashby names and the name warning. Checking an Ashby board costs one more request, to Ashby's own board page. The name check can miss a wrong board that shares a word with the company, and can flag a right one whose board uses an unrelated name; it only asks the user to look.

## D-095: Patch round 4: doctor tests the sources, a shorter Setup, Saved searches on a phone (2026-12-16, P-018, P-026, P-034)
Context: SPEC §6.12 asks `doctor` to check that each enabled source is reachable, which D-085 left as P-018 because a real request would spend API budgets (Adzuna allows 15 calls a day). Setup's sources step listed all 19 sources with technical blurbs and a full notice for a plugin that isn't installed (P-026). Saved searches ran off the right of the screen below about 700 px (P-034).
Decision: `doctor` (not `--offline`, and never the Status page) opens a TCP connection and a TLS handshake to each ready source's first fixed host, then closes it: no HTTP request, no budget, nothing read (`reachability.py`, 5 s timeout, 8 at a time). Systems with a host per company (Workday, Oracle, BambooHR, Teamtailor) are tested on one watched company's board, only when its host is the system's own domain; company sites read with schema.org data and the scraper plugin's sites aren't tested. A source that doesn't answer is a warning, not a failure, so `doctor` still exits 0 offline or behind a proxy it can't use. Setup folds the 11 company-board systems into one closed line with an "N of 11 on" count (a closed `<details>` still submits its boxes) and keeps the job sites listed. Step 4 stays, as FR-101 requires the toggle and its notice, but while the plugin isn't installed the notice is folded away under "What the plugin would do" instead of hiding the step. Below 48rem each saved search is a card; "Email me" keeps its label through a `data-label` shown by CSS, and the search's summary wraps at every width.
Consequence: `doctor` now takes up to 5 s more when a source is slow. It connects directly, so a computer that only reaches the internet through a proxy sees warnings there. P-021 and P-038 to P-040 (the board finder's follow-ups) and P-035 (needs the owner's call) stay open.

## D-094: An optional Claude agent finds job boards that detection misses (2026-12-16, P-021)
Context: Adding a company by its careers page found a board on 22 of 72 real pages (P-021); most build their job list with JavaScript or keep the board link a page or two deeper. The owner asked for an agent built on an Anthropic SDK, with a hard spending cap and security-first engineering, and approved sending careers pages to Anthropic for it (a deliberate exception to "nothing leaves the computer except requests to job sources", only while it's turned on).
Decision: A hand-written tool loop on the Anthropic Python SDK's Messages API (`agent/board_finder.py`), default model Claude Opus 5.5 at low effort with server-side refusal fallbacks, two read-only tools (`open_page`: SSRF-guarded, only the start address or links seen on opened pages; `check_board_link`: the existing board parser plus `detect.confirm`), and a JSON answer accepted only for a board confirmed in the run. Caps per run (8 calls, 4 pages, 6 checks, 4,096 output tokens per call, $0.50) and per month ($2.00), checked before every call against that call's worst case and recorded after it in a new `agent_run` table (migration 0005). Off by default; started only by a click for one company. The Claude Agent SDK was not used: it brings shell and file tools this must never have. Managed Agents was not used: tools have to run on this computer, and it keeps session history on Anthropic's side. Full design and threat model: `docs/BOARD_FINDER.md`; tests AT-AGENT-01..10.
Consequence: Users who never turn it on see nothing new and nothing is sent. Users who do need an Anthropic Console account with prepaid credit, which is billed apart from any claude.ai plan. Board slugs still come only from live confirmation. The finder can propose a slug guessed from the company's name, but only the board's API confirming it makes it usable, and the user still clicks Watch. A fallback attempt after a safety decline is priced after the fact, so the monthly cap can be passed by that one attempt.

## D-093: Patch round 3: Setup leads somewhere, and the header notices the scheduler (2026-12-16, P-019 to P-037)
Context: The second click-through (P-019 to P-029) found that Setup ended on every job with nothing saved, so Search, Today and Triage didn't reflect the choices just made; the third found that the header ignored refreshes the scheduler starts (P-032) and a few smaller things (P-033, P-036, P-037).
Decision: Setup saves one search per picked profile (`profile=<id>&min_score=55`, the Strong and Good jobs Today already links to; never a second one for a profile, none for a profile with no titles or keywords) and lands on Search with the first one applied. Search remembers the last profile picked in an HttpOnly, SameSite=Strict cookie scoped to `/search` (not the database: a GET shouldn't write, and it's a per-browser view choice); a request with no query string at all reopens it, and an explicit `profile=` forgets it ("Load sample data" opens `/search?sort=newest`, so it shows all the sample jobs and keeps the memory). "Back to search" uses the same-site Referer's query, never another site's. On the first run a source that lacks its key starts unticked, and pasting every key it needs ticks it. The idle header asks `/refresh/status?idle=1` once a minute (200 keeps it polling; 286 still ends the 2 s poll) and sends "refresh-started" when it finds one running. Relative times marked `live` count on in app.js from the server's clock at render time, with `aria-live="off"`.
Consequence: A new user lands on relevant jobs, and Today and Triage work straight after Setup. One extra local request a minute per open tab. P-034 (Saved searches on narrow screens) and P-035 (Triage start resets Today's count) stay open; P-035 needs the owner's call on what "new" means on Today.

## D-092: Launchers are stored executable, and tested the way they're opened (2026-12-16, P-030)
Context: A friend couldn't start the app on a Mac. `start.command` and `start.sh` were committed from Windows with mode 100644, so the Download ZIP copy wasn't executable and a double-click was refused. CI's macOS run passed because the launcher test started `bash start.command`. Separately, macOS 15 removed the right-click > Open way past Gatekeeper that the README described.
Decision: Store both launchers as 100755 (`git update-index --chmod=+x`; Windows checkouts have `core.fileMode=false`, so the bit has to be set in the index). The macOS/Linux launcher test runs the file itself, and a unit test reads the stored modes with `git ls-files -s`, so it fails on Windows too. The README describes System Settings > Privacy & Security > Open Anyway for macOS 15 and later, right-click > Open for earlier versions, and `bash` + the dragged file as a fallback that needs neither.
Consequence: New downloads open with a double-click (after the one-time Gatekeeper step). Copies downloaded earlier still need the fallback or a fresh download. Gatekeeper itself isn't exercised in CI (a git checkout isn't quarantined); a signed and notarized app would avoid it, but needs a paid Apple developer account. Any new shell launcher needs the same `--chmod=+x`.

## D-091: Relevance sorting starts from the full-text index (2026-12-11, ROADMAP C3)
Context: `sort=relevance` with a search-box query was the slow tail of AT-PERF-01. The query ranked every full-text match with bm25 in a materialized subquery, built a temporary index on it, and scanned the index a second time for the `job.id IN (…)` filter, all before any other filter ran. On 50,000 synthetic jobs, 200 relevance searches had a p95 of 194 ms (max 322 ms) against 119 ms for newest-first.
Decision: When there is a search-box query, the ranked query reads `FROM job_fts CROSS JOIN job ON job.id = job_fts.rowid WHERE job_fts MATCH :q AND <filters>` and orders by bm25 directly, dropping the redundant `IN` clause. CROSS JOIN keeps SQLite from looping over jobs and probing the index for each. bm25 is worked out only for jobs that pass every filter. The count query and profile-keyword ranking (`rk`, half weight) are unchanged. ROADMAP's "ORDER BY rank LIMIT before joining" idea was dropped: filters come after the join, so a pre-joined top-N could miss matches.
Consequence: Same order as before (bm25, then newest, then id), checked against a ranking worked out in Python in `tests/integration/test_relevance_order.py`. A plan test fails on the old query. On the same 50,000 jobs the relevance p95 is 99 ms (max 133 ms), level with newest-first.

## D-090: Second patch round: P-005 to P-017 (2026-12-11, owner request)
Context: Thirteen UX rough edges from the click-through (docs/PROBLEMS.md): Search on a phone opens with screens of filters, empty and welcome notes that repeat themselves or send people to the terminal and README, profiles hard to reach and shown with raw setting values, an unlabelled dismiss reason, two styles of Setup step, Today and Triage counting different jobs, a DNS error for a typed company name, Sources cards that look broken when nothing is wrong, and raw notes for bad link values.
Decision: Fix each in place without new data or settings. Notable choices: the filter panel is rendered open and app.js closes it below 1024 px (the two-column width), so wide screens and no-script readers keep it open; Triage still covers every unseen match (up to 200), but the jobs found since the last visit come first and Today says how many older ones follow; the remote wording moved to `profiles.REMOTE_LABELS` for Setup, the profile form and the list; an address must have a host with a dot before any lookup; a job-board system card counts watched, not-ignored companies, as a refresh does; a skip for a call limit is a source run with status `skipped` and an error starting `budget:`.
Consequence: Tests in `tests/integration/web/test_patch_round_2.py` and `tests/e2e/test_patch_round_2_ui.py`. P-018 (a live reachability check in `doctor`) stays open.

## D-089: Contacts live on companies, in their own table (2026-12-11, phase 2 item 9)
Context: ROADMAP item 9 wants people and referral state per company, shown on the company row and the application drawer. Applications already have free-text referral and contact fields (FR-903), but those belong to one application, and the same friend helps with every job at a company.
Decision: A `contact` table (migration 0004) keyed to `company` (ON DELETE CASCADE): name, their job, who they are to you (someone I know, recruiter, hiring manager, other), how to reach them (an email becomes a mailto link, an http(s) address a link, anything else plain text), referral state (not asked, asked, agreed, referred, couldn't), the date asked (filled with today when the state first moves past "not asked") and Markdown notes (sanitized like tracker notes). The People page (`/people`, or `/people?company=ID`) lists and edits them; the forms post to `/people…` because `/companies/{id}/{action}` is taken. An application finds its company through its job, else by the company name it was saved with; a typed company name that isn't known adds an unwatched company. The application fields stay as they are.
Consequence: Shown on Companies rows (count and furthest referral state), job pages and the Tracker drawer. Not in tracker CSV/JSON exports, and nothing is sent anywhere. Removing the sample data removes people added at its made-up companies.

## D-088: Pay ranges by role profile and metro (2026-12-11, phase 2 item 11)
Context: ROADMAP item 11 asks for typical pay "for a title family and metro", never from fewer than 5 postings, without Adzuna's estimates. The app has no title families, but every user has role profiles (SPEC §10), and the metros list (with "Remote (US)") already groups cities.
Decision: `pay.py` groups jobs by enabled profile (title terms and exclusions, as in search) and metro. It counts US-dollar pay only (structured or parsed from the ad, never `predicted`), from jobs seen in the last 183 days, leaving out part-time, temporary and internship jobs (hourly pay times 2080 overstates them). Each job counts once per place, at the midpoint of its own yearly range. The range is the 25th to 75th percentile, with the median, from at least 5 jobs. A job page compares the job's midpoint with the range for its first matching profile and place.
Consequence: Shown on Insights ("Pay by role and place", also with no applications) and as one line on job pages. No new data or migration. Other currencies and roles outside the profiles aren't covered; seniority isn't split out (a senior and a junior copywriter share a range), which may be worth adding once there's more data.

## D-087: Jobvite connector from the public careers pages (2026-12-11, phase 2 item 2)
Context: Jobvite's XML job feed is opt-in for job-board partners and its JSON API needs a key from each company. Every company's careers site (`jobs.jobvite.com/{slug}/jobs`) is a public HTML page listing every job, and each job page has a schema.org `JobPosting` (docs/SOURCES.md → "Jobvite").
Decision: New `jobvite` ATS connector (tier 1), shaped like BambooHR: the list page in one request (title, location line, department), the job page's `JobPosting` only for titles matching the profiles (exact `datePosted`, every place, structured pay, description). "Hybrid Remote"/"Remote" on the list line set the work style. A redirect or 404 for the list means no careers site. The JSON-LD connector's location and pay helpers are now shared (`locations_of`, `salary_of`).
Consequence: Live check 2026-12-11 on two real sites (27 and 52 jobs): detection named both from their pages; a refresh with the starter profiles stored 79 jobs, read 15 job pages (exact dates; 9 with pay), and marked 11 remote and 1 hybrid; a made-up company was refused as "no job board at that address". Item 2's quick wins are done except Recruitee (D-083).

## D-086: Teamtailor connector from each company's RSS feed (2026-12-11, phase 2 item 2)
Context: Teamtailor has no public jobs API without a company's key, but every career site serves `/jobs.rss` with the full ad, the publish date, offices and a remote flag (docs/SOURCES.md → "Teamtailor"). North American companies live on `{name}.na.teamtailor.com`, and job ids are numbered per region.
Decision: New `teamtailor` ATS connector (tier 1) reading the feed 100 items a page up to the page cap. Slug = the subdomain, with `.na` kept (`acme.na`); `source_job_id` = `{slug}:{id}`; `pubDate` → `exact` (it matches the job page's `datePosted`); `remoteStatus` → remote/hybrid/on-site. The feed is parsed with the standard library after refusing any entity declarations. Custom-domain career sites stay with `jsonld`. Spotted while testing: detection passed a board's repeated slug off as the company name, so links on Greenhouse, Lever, Ashby and BambooHR named companies "acme"; it now leaves that to the tidier "Acme".
Consequence: Live check 2026-12-11 on two real sites (one European with 23 jobs, one North American with 7): detection found both from their links, with the company names from the feeds; a refresh stored 30 jobs, all with exact dates, offices in English ("Copenhagen, DK"), hybrid and remote US marked, and pay read from the North American ads. Jobvite is next.

## D-085: First patch round: P-001 to P-004 (2026-12-11, owner request)
Context: A click-through of the app found four small bugs (docs/PROBLEMS.md): no version shown anywhere since the footer went (D-084 said Status shows it), M0 placeholders on Status and in `doctor` ("no job sources installed yet", "no sources enabled yet"), "via First seen here" in the posted-date line, and BambooHR missing from the Companies help text. SPEC §6.12 also asks `doctor` to check that each enabled source is reachable, which was never built.
Decision: Status shows the version. The sources check counts the real sources from their on/off switches (policy defaults when there's no database yet; `doctor` still never creates one) and names the ones that need a key or the contact email. The reachability row says "not tested; the Sources page shows each source's last run", offline or not; a live check that opens a connection to each host without spending API budgets is left as P-018. The date line leaves out "via …" when the date is the first-seen date. The help text lists BambooHR.
Consequence: `doctor --offline` behaves as before; `doctor` without it no longer claims there are no sources. P-018 stays open.

## D-084: Plainer page wording, and installing from a terminal (2026-12-11, owner request)
Context: The owner found that the pages talk about the app in the third person ("Where EmploymentMaxxing looks for jobs", "EmploymentMaxxing checks the job boards...") and asked for the footer ("runs only on this computer. It never applies for jobs on your behalf"), the Today line "What to do next, top to bottom" and the Tracker's "never applies for you" to go, and for the rest to be reworded and shorter. They also asked that the docs explain installing and starting the app with commands.
Decision: The footer is gone (the version is on the Status page). Page intros, help text, labels and messages say things directly: "Company boards are checked for the companies you watch", "isn't supported yet", "First seen here", "Job details", "Everything is in place". The job page's "never applies or fills in forms" line is gone too. The scraper plugin's consent notice (quoted in SPEC §11) keeps its wording except "EmploymentMaxxing never uses your accounts" → "It never uses your accounts". The name stays where it names the product rather than narrates: CLI output, email subjects, the User-Agent, and "isn't an EmploymentMaxxing backup". Not applying for the user is still a rule (SPEC, README), just not page text. The README's Quick start gains "From a terminal": install uv, `git clone`, `uv run employmentmaxxing serve --open`, and updating with `git pull`.
Consequence: Wording only; no behaviour changes. Tests that matched the old strings now match the new ones.

## D-083: BambooHR connector; Recruitee deferred (2026-12-11, phase 2 item 2)
Context: ROADMAP item 2 lists Recruitee, BambooHR, Teamtailor and Jobvite as the quick wins, with no bulk-add results yet to set the order. Recruitee's documentation says its Careers Site API needs an `X-Careers-Sites-Token` issued by each company from 10 February 2027, and its XML feed is for job-board partners, so a connector built now would stop working within two months. BambooHR has no public jobs API, but every company's careers site (`{slug}.bamboohr.com/careers`) is a script app over two JSON resources that need no sign-in, and the subdomain's `robots.txt` allows everything.
Decision: New `bamboohr` ATS connector (tier 1): `GET /careers/list` returns the whole board in one request (so liveness counts misses, FR-501); `GET /careers/{id}/detail` adds the HTML description, the pay text and `datePosted`, read only for profile-matching titles up to the detail cap, like Workday. `datePosted` is the opening's own posting date on the employer's system, so `exact`, like JSON-LD `datePosted`. Remote only when `isRemote` is true; the numeric `locationType` isn't used because what its codes mean isn't documented. Pay is parsed from `compensation`. The detail's `formFields` (the application form) is dropped and never stored. 1 request/s, one at a time per company. Any link to a company subdomain counts as its board (careers pages embed it with `/js/embed.js`), so detection finds it on a company's own careers page; BambooHR's own hosts (`www`, `api`, `app`, `help`...) don't. Recruitee moves to the end of the quick wins: revisit after February 2027, when its careers pages show how they get their token.
Consequence: Live check 2026-12-11 on a real five-job board: detection found it from the careers link; a refresh with the starter profiles read only the list (no titles matched, so no details: those jobs have no date until a matching title appears); with no profiles, all five got exact dates, pay ($19 an hour to $240K a year) and full descriptions, and no form data was stored. Fixtures are anonymised to Acme, with the about-us and EEO paragraphs that named the employer replaced. Tests that used BambooHR as the example of an unsupported board now use iCIMS.

## D-082: The Today page (2026-12-11, phase 2 item 6)
Context: ROADMAP item 6 asks for a home page with new Strong/Good matches to triage, follow-ups due, upcoming interviews from tracker next steps, and a daily goal with a short streak set in Settings. D-054 had put the follow-up widget on Search because there was no dashboard page.
Decision: `/today`, first in the navigation; `/` opens it once setup is done (the setup wizard still ends on Search, where a new user's jobs are). The goal is `daily_goal` in config.toml (default 5, 0 to 50, 0 turns the goal and streak off), counted from `application.applied_at` on the user's local day; the streak counts days in a row the goal was met, ending today once today's goal is met and otherwise yesterday, and stops counting at 366 ("a year or more"). Triage lists each saved search with new jobs since its last visit (the Saved searches page's count) with how many are Strong (75+) or Good (55 to 74), Strong first, and a Triage button; with no saved searches it counts unseen Strong and Good jobs under Search's default filters and links there. Follow-ups are the tracker's due list (today and overdue), as links to each application; Done stays on the Tracker. Interviews are open applications in Screening or Interviewing, or whose next step names an interview ("interview", "phone screen", "screening call", "onsite"), with that step due in the next 14 days.
Consequence: A read-only page, no migration. The nav badge and the Search notice for follow-ups stay (D-054). Each visit runs the new-jobs count once per saved search, like the Saved searches page. Tests in `tests/integration/test_today.py`, `tests/e2e/test_today_journey.py` (keyboard only) and axe on `/today` in all four themes.

## D-081: GitHub Actions on Node.js 24 (2026-12-11, phase 2 C2)
Context: CI warned that Node.js 20 actions are deprecated. ROADMAP C2 asks for releases that run on Node.js 24, checked against each action's release notes.
Decision: `actions/checkout@v7` (v7.0.1, node24; its one breaking change blocks fork checkouts for `pull_request_target` and `workflow_run`, which this workflow doesn't use) and `actions/upload-artifact@v7` (v7.0.2, node24 since v6; the inputs used here are unchanged). `astral-sh/setup-uv` has published no major or minor tags since v8, so it is pinned to the release `v10.4.2` (node24); v9's `prune-cache` default and v10's `enable-cache: auto` changes don't apply, since the workflow sets `enable-cache: true` and runs on push and pull_request.
Consequence: setup-uv updates are manual (bump the pinned release when needed). Checked by the PR's CI run, which is the only place the workflow runs.

## D-080: Renaming a company (2026-12-11, phase 2 C1)
Context: Oracle and Workday boards often give no company name, so the board's short code becomes the name. ROADMAP C1 asks for a rename on the Companies page whose new name reaches search, tracker snapshots and the digest, with existing jobs changed only on request. D-002 had noted that a rename must update `job.company_name`.
Decision: `rename_company` sets `Company.name` and `company_key` (so jobs from other sources listed under the new name join the company). "Also use it for jobs already found and in your Tracker" sets `company_name` on every job linked to the company (the FTS triggers re-index it), and the snapshot company of their applications when it still shows the job's or the company's old name; names typed in the tracker and applications without a job stay. Names are trimmed, spacing collapsed, 1-200 characters (the tracker's limit). The form is on every tab; success redirects to the page with a "Renamed to …" notice.
Consequence: No ingest change. A board that reports no name gets the watch-list name from the refresh (Oracle, Lever, Ashby, Workday jobs without details), so its open jobs take the new name at the next refresh whether or not the box was ticked. Where a board reports its own name (Greenhouse, SmartRecruiters, Workable, Workday details), its jobs keep that name unless the box is ticked, and a later change to one of those postings can bring the board's own name back for that job. Tests in `tests/integration/test_rename_company.py`, the Companies page tests and E2E (keyboard and axe).

## D-079: Add several companies at once (2026-12-11, after M8)
Context: Building a watch list one link at a time is slow, and real employer boards are what give exact dates (D-071).
Decision: `bulk_add.py` parses pasted text (one link per line, text around a link ignored, # comments, repeats dropped, at most 100) and runs the single-company flow on each link in turn, so politeness limits still apply. A link to a board that is already watched is reported without any request. The web page runs the list on its own thread, like a refresh, and polls `/companies/bulk/status` every second until it answers 286; results stay until the app restarts. `add-company` takes several links or `--file`; one link behaves as before.
Consequence: Tests in `tests/integration/test_bulk_add.py`. Only one list runs at a time.

## D-078: Neon Noir and Synthwave themes; fingerprinted static links (2026-12-10, after M8)
Context: The owner's friend finds red on black hard to read. The owner picked two of three cyberpunk palettes from a preview, to sit beside the red terminal look and the light theme.
Decision: Theme values `neon-noir` and `synthwave` (Settings > Appearance). They reuse every terminal rule in `theme-terminal.css` and only swap colour variables; new variables `--heading`, `--nav` and `--button-hover` let their body text be near-white while headings, buttons and links carry the neon (the red look is unchanged). Each copy of the app keeps its own choice. Static CSS/JS links now end in `?v=<content hash>`, because browsers kept serving the old stylesheet after it changed.
Consequence: axe runs on 9 pages in all four themes (AT-A11Y-01); every text pair is at least 6.6:1. Updates to CSS or JS now show without a hard refresh.

## D-077: Sample data can be removed, and is clearly marked (2026-12-10, after M8)
Context: Sample jobs link to example.com, carried no marker, and could only be removed with "Delete all data"; after real refreshes they mixed with real jobs. Loading samples into a database that already had jobs also crashed and gave real jobs random states and statuses.
Decision: Sample jobs are recognised by their `demo-` ids and `https://example.com/demo/` links. They show a "Sample" badge and no listing, apply or board links. Settings > Sample data, `POST /settings/remove-sample` and `employmentmaxxing demo --remove` delete them with their applications, the sample saved search and made-up companies left without jobs (never watched companies or real data). The loader now touches only the jobs it created.
Consequence: Tests in `tests/integration/test_sample_data.py` and an E2E check of a sample job in triage; the "o" triage test runs on demo jobs relinked to example.org.

## D-076: Oracle Recruiting Cloud connector, with exact dates (2026-12-10, after M8)
Context: The owner tried a large employer's Oracle Candidate Experience site; detection said "no job board found". Oracle wasn't supported or listed. The site's own public REST resources return the jobs with a posting start date and timestamp.
Decision: New `oracle` ATS connector (tier 1) modelled on Workday: keyword series from the profiles, newest first, capped pages, stop at the fetch window, details only for matching titles, 1 request/s. `ExternalPostedStartDate`/`PostedDate` is the start of the posting on the employer's own system, so `exact`, like USAJOBS `PublicationStartDate`; a re-posting shows up through the usual repost detection. Recruiter contact fields are dropped before storing. Also listed Taleo, SuccessFactors and Eightfold as recognised-but-unsupported, with readable names in the message.
Consequence: Live check 2026-12-10: detection found the board (6,306 jobs); a refresh with the starter profiles fetched 821 postings (686 jobs, all exact dates) in about 2 minutes with no contact data stored. Fixtures are anonymised to Acme.

## D-075: CI runs Q1-Q10; performance is measured on the reference machine (2026-12-10, after M8)
Context: ACCEPTANCE section 1 says CI runs Q1-Q10 on three OSes, but `run_gate.py` also ran Q11 there. On the shared Linux runner AT-PERF-01 measured an API p95 of 1,225 ms (relevance-sorted searches; 16-75 ms for the rest) while Windows and macOS runners and the local machine met the 300 ms budget. The owner chose not to spend effort on Linux, as no current user runs it.
Decision: `run_gate.py --ci` reports Q11 as skipped (not required) and CI passes `--ci`. The local gate without `--ci` still requires Q11, and PROGRESS gate reports come from it.
Consequence: Linux, Windows and macOS CI check Q1-Q10. Linux search speed is unmeasured; revisit if a Linux user appears.

## D-074: Hold back form submits until HTMX has wired up swapped content (2026-12-10, after M8)
Context: HTMX inserts swapped HTML at once but only attaches its handlers after the settle delay (20 ms). A form submitted in that gap was posted by the browser itself, without the HX-Request/CSRF headers, and the CSRF check correctly answered 403. Seen as rare E2E failures (AT-A11Y-02, AT-TRIAGE-01) under load.
Decision: `app.js` listens for `submit` in the capture phase; a form inside an element still marked `htmx-added` has its submit cancelled and re-sent through the same button on that element's `htmx:load`. Triage shortcuts wait the same way, so j/k links also stay partial. The CSRF rules are unchanged.
Consequence: Two E2E regression tests widen the gap to 800 ms; both fail with the 403 page without the guard and pass with it.

## D-073: Terminal look chosen by the owner (2026-12-10, after M8)
Context: The owner was consulted on colours and fonts at the end of M7/M8 and found the blue palette too soft; they asked for deep black, neon red text and a typewriter/terminal font.
Decision: New default theme in `css/theme-terminal.css`: near-black background, neon red text (#ff2e3e), near-white links with a red underline that invert on hover, green/cyan/amber/grey for score bands and statuses (each still labelled in words and shapes), a faint glow on headings, and IBM Plex Mono (OFL, vendored woff2 in `static/vendor/fonts/`) for both themes. Theme values "system" and "dark" both mean the terminal look; "light" keeps the old light palette. The old blue dark palette was removed. Monospaced text is wider, so form fields, fieldsets and single-column grids may now shrink and the remaining wide tables scroll in their own box.
Consequence: All text pairs are at least 5.3:1 and field borders 3.4:1; axe passes on 9 pages in both themes (AT-A11Y-01), and every page fits a 288px-wide screen in both themes.

## D-072: Deferred SHOULD/COULD items and unverified packaging (2026-12-10, milestone M8)
Context: DoD §5.1 needs every SHOULD done or deferred here with a reason.
Decision: FR-803 (COULD, browser notifications) is not built: the daily email covers new high-score jobs. FR-1004's "jobs that pass your saved searches" is deferred: source yield counts every job a source found in four weeks (D-057), which is what the live check needed; filtering by saved searches can follow. The Dockerfile is written but not built here (Docker isn't installed on the build machine); the launchers are the supported way to run it.
Consequence: Listed in README "Known limitations" where users would notice.

## D-071: Live check: exact-date share comes from employer boards (2026-12-10, milestone M8)
Context: DoD §5.4 wants >= 40% exact dates with no-key sources plus discovery. In the 2026-12-10 run none of the six no-key feeds linked a job directly to an employer board, so discovery had nothing to read and every date was a board's own (approx).
Decision: Recorded the real numbers (30 and 48 jobs from 5 and 4 sources: passing; 0% exact: not passing) in docs/LIVE_CHECK.md with the reason, and did not tune anything to pass. Exact dates arrive once companies are watched, with a USAJOBS key, or through the scraper plugin's direct links.
Consequence: The owner decides whether to add companies or keys and re-run the check.

## D-070: Database tuning for NFR-PRF-1 (2026-12-10, milestone M8)
Context: On 50,000 synthetic jobs (about 200 MB) the search API's p95 was 811 ms against a 300 ms budget: SQLite's default 2 MB page cache made every broad search re-read the file.
Decision: Every connection sets `mmap_size` 256 MB (shared through the OS cache), `cache_size` 16 MB and in-memory temp storage; nightly maintenance runs `PRAGMA optimize`. Result: API p95 158 ms, Search page p95 197 ms; 200 boards at 300 ms latency refresh in 44 s with at most 2 requests per host.
Consequence: A large database uses more memory while the app runs, all of it reclaimable by the OS.

## D-069: Log records are redacted when they are created (2026-12-10, milestone M8)
Context: AT-SEC-05 found that a secret in an exception message reached the raw log record; our file and console formatters redacted it, but any other handler (uvicorn's console, a test capture) saw it.
Decision: `configure_logging` installs a log-record factory that redacts the message, the formatted traceback and the stack text of every record from every library, before any handler sees it. The formatters still redact too.
Consequence: Tracebacks are formatted once at record creation when a record carries an exception.

## D-068: Backups, restore and "Delete all data" (2026-12-10, milestone M8)
Context: FR-1103 lists backup, restore and delete-all without details; AT-SEC-05 forbids secrets in exports.
Decision: A backup is a zip (SQLite backup API snapshot plus config.toml, role_profiles.yaml, scoring.yaml), never `.env`; the newest 10 are kept (D-109 later gave each kind its own number). Restore first backs up the current state, then swaps files in and migrates. "Delete all data" needs the words DELETE EVERYTHING typed exactly, removes the database, logs, backups, imports, settings files and `.env`, then starts an empty database and returns to the setup wizard. Setup export (FR-105) is JSON: profiles, watched/ignored boards, saved searches.
Consequence: After a restore, keys stay as they are now; after "Delete all data", they must be entered again.

## D-067: Settings gathers Profiles, Setup and Status (2026-12-10, milestone M8)
Context: SPEC §8's navigation ends with Settings and has no Profiles, Setup or Status entries.
Decision: The navigation is exactly the SPEC §8 list. Settings links to the setup wizard, the role profile editor and the Status page, and the Settings link stays highlighted on those pages.
Consequence: Eight navigation links instead of ten.

## D-066: Digest settings live in config.toml until the Settings page (2026-12-10, milestone M7)
Context: FR-802 needs SMTP details and a send time; the Settings page that would edit them is FR-1103 (M8).
Decision: `digest_enabled`, `digest_time` (local, 24-hour), `digest_min_score`, `digest_to`, `smtp_host`, `smtp_port`, `smtp_security` (`starttls` or `ssl`) and `smtp_username`/`smtp_from` are validated `config.toml` keys; the password is `SMTP_PASSWORD` in `.env`. The README explains Gmail and Outlook app passwords. The Saved searches page says whether the email is on, what is missing, and how the last attempt went. "New" in a digest means first seen since the last digest that was sent (the first one looks back a day); one attempt per local day, whatever happened.
Consequence: M8's Settings page edits the same keys.

## D-065: Triage works on a snapshot of the queue (2026-12-10, milestone M7)
Context: FR-605 shows "new, unseen jobs", and FR-606 marks a job seen as soon as it is shown, so a live query would shrink under the user and make j/k jump around.
Decision: Starting triage stores the ids of up to 200 unseen jobs matching the saved search, in its sort order (`triage_queue:<id>` setting). j/k move through that list; s, d and a act and move on; the URL carries the position. Starting again takes a fresh snapshot. Starting triage also counts as viewing the saved search.
Consequence: Jobs found during a triage session wait for the next one.

## D-064: Saved searches store the Search page's own parameters (2026-12-10, milestone M7)
Context: SPEC §7 gives `saved_search.filters` as JSON without a shape; FR-606 ties the New badge to `last_viewed_at`.
Decision: `filters` holds the Search query parameters that differ from the defaults (page left out), so opening a saved search is opening its Search URL. A new saved search starts "viewed" (count 0). "Open" records the visit and passes the previous visit's time along, so cards of jobs first seen since then get the New badge on that visit; elsewhere "New" still means unseen. The new count runs the saved search with "first seen after the last visit".
Consequence: Changing the defaults later would change what an old saved search means; filters that differ from today's defaults are kept exactly.

## D-063: Scraper sites are connectors; the daily cap is their budget (2026-12-10, milestone M7)
Context: SPEC §11 sets per-site limits (results per query, results per day, runs per 6 h, 24 h cooldown) that don't map one-to-one onto the API budgets and per-target intervals of M4.
Decision: Each site (LinkedIn, Indeed, ZipRecruiter, Glassdoor, Google Jobs) is its own connector, registered always, off by default. The 200-a-day cap is the connector's daily budget counted in results (lowerable, never raisable). The interval is per site (the last real run of any query) and checked before a refresh plans the site, together with "installed" and "notice acknowledged". A block raises `RateLimited` with a 24-hour retry; a site's queries run one at a time, so a block stops the queries still waiting. At most 4 queries a run (4 x 50 = 200). "Disable all" turns every site off and withdraws the acknowledgment.
Consequence: The Sources page shows the plugin as one section with per-site cards; the generic cards and the setup wizard's source list leave the scraper sites out.

## D-062: JobSpy 1.5 details (2026-12-10, milestone M7)
Context: SOURCES.md was written against an older JobSpy. Version 1.5.0 (2026-11-20) deprecates `linkedin_fetch_description` for `fetch_description` and reports per-site errors in `DataFrame.attrs["errors"]`.
Decision: Pin `python-jobspy==1.5.0` in the `scrapers` extra. Send `fetch_description=False` and `description_format="html"` (the HTML goes through the normal sanitizer, so no Markdown step). Treat a per-site error or exception mentioning 429, "too many requests", "blocked", "rate limit" or "captcha" as a block. `date_posted` becomes midnight UTC that day, `approx`. Only an allowlisted set of arguments is ever sent.
Consequence: A future JobSpy that renames arguments fails only the plugin's sites, with the error on the Sources page.

## D-061: No APScheduler: a small scheduler thread (2026-12-10, milestone M7)
Context: SPEC §2.3 names APScheduler, but AT-SCHED-01 needs the frozen clock to drive scheduling, and the app already has a single-refresh RefreshManager.
Decision: `scheduler.py` ticks once a minute on a daemon thread started by `serve` (tests never start it). A tick reads the injected clock: a full refresh is due `refresh_interval_hours` after the last finished full refresh (stored in the database, so it survives restarts; never refreshed means now), and is skipped while any refresh runs. The same tick sends the daily digest when it's due. Nightly maintenance stays with refreshes (D-049).
Consequence: One less dependency; `tick()` is directly testable.

## D-060: The Search page saves searches from its results header (2026-12-10, milestone M7)
Context: FR-604's "Save this search" must save the filters currently shown, but the filter form updates results without reloading the page.
Decision: The "Save this search" form sits in the results header, which is re-rendered with every search, so its hidden copy of the filters is always current. Saving can switch "Email me" on at once.
Consequence: A name typed into the form is lost if the filters change before saving.

## D-059: Navigation grows to the SPEC §8 list (2026-12-10, milestone M7)
Context: SPEC §8 lists Search, Triage, Saved searches, Tracker, Companies, Insights, Sources, Settings.
Decision: Triage and Saved searches join the navigation after Search. Profiles, Setup and Status stay until M8's Settings page absorbs them.
Consequence: Ten links for now; M8 will trim them.

## D-058: Native drag and drop instead of SortableJS (2026-12-10, milestone M6)
Context: SPEC §2.3 and D-009 planned to vendor SortableJS for the kanban. The board only needs to move a card from one list to another (no reordering inside a list), and a vendored library is one more file to download, pin and audit.
Decision: `static/js/app.js` uses the browser's own drag events (about 60 lines, event delegation, no inline handlers). A drop posts the new status with `htmx.ajax` and the server returns the whole board. Every card also has a "Move to" menu and a Move button, which is the keyboard alternative (NFR-A11Y-1) and works without JavaScript.
Consequence: No new vendored file; `VERSIONS.txt` is unchanged. Cards keep server order (newest change first) rather than a hand-sorted order.

## D-057: Insights definitions (2026-12-10, milestone M6)
Context: FR-1002 defines a response as "any transition out of applied to screening, interviewing, offer, accepted or rejected", but imported or hand-added applications can start in those statuses without a recorded transition, and FR-1004's "pass the user's saved searches" needs saved searches (M7).
Decision: An application counts in rates once it has `applied_at`. It got a response if it ever reached one of those five statuses, by a move or by starting there. Breakdowns use the snapshot taken when it was sent (discovery source = the job's earliest posting; score bucket; posting age in whole days). Time to first response uses only real status changes after `applied_at`. Weeks start on Monday in the user's time zone. Source yield counts every job first seen in the last 28 days; filtering by saved searches waits for M7.
Consequence: Spreadsheet imports count towards response rates; AT-INS-01's dataset includes one such application.

## D-056: CSV export and import format (2026-12-10, milestone M6)
Context: FR-908 asks for a lossless round trip and a column-mapping import, but sets no format.
Decision: One row per application, columns named after the fields (snapshot fields included), status history as a JSON column, UTF-8 with a byte-order mark so Excel shows accents. Cells starting `=`, `+`, `-` or `@` get a leading apostrophe on export, removed on import, so a spreadsheet never runs them as formulas. Import reads comma, semicolon or tab files in UTF-8 or Windows-1252 and guesses the mapping from header names and common synonyms. Bad rows are listed with the row number and reason. Rows matching an existing application (title, company, link, applied date) are skipped, so a fixed file can be imported again. A link matching a known job links to it. The upload waits in `<data_dir>/imports/` between steps and is deleted after the import (or after a day).
Consequence: Ids and job links are not exported; they are recreated (or re-linked by URL) on import.

## D-055: Ghost suggestion "Not yet" uses the follow-up date (2026-12-10, milestone M6)
Context: FR-905 says the suggestion must not change the status, but gives no way to put it off.
Decision: The suggestion shows while an application is in `applied`, its last event is 21+ days old, and no follow-up is still ahead. "Not yet" sets a "Follow up" due in `followup_days`, which hides the suggestion until that date. Accepting moves it to `ghosted` with the note "No reply for 21+ days". The tracker header shows at most three suggestions; every affected card carries a "Mark as ghosted?" badge.
Consequence: No new column. Any status change restarts the 21 days.

## D-054: The follow-up widget lives on Search and in the navigation (2026-12-10, milestone M6)
Context: FR-904 asks for a "Dashboard widget", but there is no Dashboard page in the SPEC §8 navigation (Search is the home page).
Decision: The navigation's Tracker link shows the number of follow-ups due today or overdue. The Search page shows a notice with the same count and a link to the tracker. The tracker header lists each one with a Done button.
Consequence: One small count query per full page load.

## D-053: When `applied_at` is set, and the snapshot taken at apply time (2026-12-10, milestone M6)
Context: The SPEC stores `applied_at` and a snapshot with `score_at_apply`, but an application can skip `applied` (dragged from Saved straight to Interviewing), and a saved job can change before you apply.
Decision: Entering any status that implies the application was sent (applied, screening, interviewing, offer, accepted, rejected, ghosted) sets `applied_at` to now if it is empty, and retakes the snapshot from the job at that moment (since D-110, keeping the fields the user typed). `withdrawn` does not, because you can withdraw before applying. A date typed by hand becomes noon that day in the user's time zone. The follow-up is created only when entering `applied` with no due date set.
Consequence: Insights always have an apply date and an at-apply score for jobs tracked from Search.

## D-052: Saving a job puts it in the tracker (2026-12-10, milestone M6)
Context: E2E-03 expects saved jobs in the tracker's Saved column, and FR-901's first status is `saved`, but `user_job_state` also has a `saved` state from M2.
Decision: Save creates a `saved` application with a snapshot. Unsave or Dismiss deletes it, but only while it is still just saved (and, since D-110, only if the user added nothing to it); anything further along is never removed from the job page. "Mark applied" creates or moves the application and un-dismisses the job. `hide=applied` in Search hides jobs whose application is past `saved`, so saved jobs stay visible.
Consequence: Saved jobs from before M6 have no application until saved again. Demo data now includes applications in every status.

## D-051: Application history records creation (2026-12-10, milestone M6)
Context: FR-901 asks for one event per transition; the `application_event.from_status` column is nullable.
Decision: Creating an application writes one event with no `from_status` ("Added as Saved"); every later status change writes exactly one. Moving to the status an application already has writes nothing.
Consequence: AT-TRACK-01's history is "added as saved, then saved to applied". The ghost timer uses the latest event.

## D-050: Status and scoring details SCORING.md leaves open (2026-12-10, milestone M5)
Context: SCORING.md defines signals and weights but not whether a 0-point signal "fires", how .5 rounds, or what happens to closed jobs that were never scored.
Decision: A signal fires when its condition holds, whatever its weight: F4 (0 points) and S1 (0 by default) appear in the breakdown as information. Rounding is half away from zero, once. Closed jobs keep their last score; a closed job that was never scored is scored once. The breakdown is stored biggest effect first; the card tooltip shows the top 3 non-zero signals. An invalid `scoring.yaml` shows a banner on every page (the Settings page arrives in M8).
Consequence: The ten worked examples reproduce exactly (AT-SCORE-01).

## D-049: Nightly maintenance before the scheduler exists (2026-12-10, milestone M5)
Context: FR-504/505 need a daily link check and a nightly rescore; the scheduler is M7.
Decision: `maintenance.run_nightly` (stale/closing-date sweep, link checks, full rescore) runs at the end of any refresh when the last run was 20+ hours ago. Every refresh also sweeps and rescores the jobs it touched, plus every job of a company whose board it just read. `employmentmaxxing rescore` rescores on demand.
Consequence: Without any refresh, scores don't age; the M7 scheduler will call `run_nightly` daily.

## D-048: Board completeness drives misses and contradictions (2026-12-10, milestone M5)
Context: FR-501 closes a job after two misses from successful fetches, and FR-503 contradicts jobs missing from a freshly read board. Workday is fetched by keyword search and SmartRecruiters/Workday stop at a page cap, so a missing job there proves nothing.
Decision: Connectors report `ctx.complete=False` when they didn't read the whole board. Only complete, fully successful (`ok`) reads count misses and stamp `company.ats_meta.complete_fetch_at`; contradictions need such a stamp within 48 hours. From a partial read, a posting closes only after `stale_after_days` without being seen. A posting seen again after closing reopens its job (not a repost).
Consequence: Workday jobs found by keyword close after 10 unseen days rather than after two misses.

## D-047: What counts as a repost (2026-12-10, milestone M5)
Context: FR-409 says a new posting id matching a closed job, or one seen in the last 120 days, is a repost.
Decision: A new id joins the existing job as a repost when the job had closed (it reopens) or when the same source already listed it under another id. (Since D-111 that second case counts only when the earlier id has come down or the listing is word for word the same.) The same job appearing on a different site is a duplicate, not a repost. Each repost writes a `reposted` event (and `reopened` when the job had closed); `best_posted_at` keeps the earliest credible date (AT-REPOST-01).
Consequence: R1 penalties only reflect re-listings by the same site or employer.

## D-046: Which dates close a job, and link checks (2026-12-10, milestone M5)
Context: FR-502 closes jobs whose JSON-LD `validThrough` or USAJOBS `ApplicationCloseDate` has passed. Aggregators (WWR, Himalayas, Jobicy) also send listing expiry dates. FR-504 needs a once-a-day link check.
Decision: Only tier-1 closing dates (JSON-LD, USAJOBS) close jobs; listing expiries on aggregators don't (those jobs go stale when they stop appearing). Jobs with a live company-board posting follow the board, never the stale rule (since D-111 only while the board is still read). Saved or applied jobs without a live board posting get one SSRF-guarded GET a day (new `job.url_checked_at`, migration 0003); 404/410, a redirect to a home/search page, or a closure phrase closes them; a failed fetch changes nothing; LinkedIn is never fetched.
Consequence: Closure reasons are stored on the `closed` event and shown on the job's timeline.

## D-042: The Muse is not built (2026-12-09, milestone M4)
Context: SPEC §5 lists The Muse as COULD, "status unclear; verify first".
Decision: Not built in M4. Its public API's status wasn't checked; the other no-key sources already cover the same roles.
Consequence: It can be added later as one module, one fixture set and one registry entry.

## D-041: Board dates from job APIs and feeds are `approx` (2026-12-09, milestone M4)
Context: SPEC §5 names the date field for Remotive, Himalayas, Jobicy and RemoteOK but not its confidence. SOURCES says Adzuna `created` and the RSS `pubDate`s are `approx`.
Decision: Every API/feed date is `approx` (the board's own date), except USAJOBS `PublicationStartDate`, which is `exact` because USAJOBS is the system of record. The add-source-connector rule "when unsure, choose the weaker confidence" applies.
Consequence: These sources never outrank an ATS date; the date-refreshed logic (FR-408) treats them like other board claims.

## D-040: Query generation details per source (2026-12-09, milestone M4)
Context: FR-205 describes keyword APIs (terms x locations). Several sources aren't keyword searches, or have tight caps.
Decision: Adzuna: `api_queries` (else the first 5 `title_any`) x locations, "Remote ..." entries collapse into one nationwide query, plus the profile's `adzuna_category`. USAJOBS: a profile's `usajobs_category_codes` x locations when set (series codes are precise), keywords otherwise. Himalayas: `himalayas_queries` per profile, `country=US` when its `remote_scope` is `us`. Remotive: one call per `remotive_categories` slug (at most 4, the daily cap), keyword search if none. Jobicy: one call per industry, `geo=usa` when every profile is US-only; tag searches (up to 3) for profiles without industries. WWR: one feed per `wwr_categories` slug (the all-jobs feed if none). ProBlogger: its single feed when any profile sets `problogger: true`. RemoteOK: its single feed. With no enabled profile, no keyword source runs.
Consequence: Targets are deduplicated case-insensitively; `employmentmaxxing refresh --profile <id>` limits them to one profile.

## D-039: Budgets are configurable and rotate queries (2026-12-09, milestone M4)
Context: FR-204 asks for configurable budgets. With Adzuna's default 15 calls/day, the four starter profiles produce more queries than one day allows.
Decision: `config.toml` gets a `[budgets]` table (`adzuna_per_day = 15`, `adzuna_per_month = 200`, ...). A cap that comes from a source's terms (Remotive's 4 calls/day, `budget_adjustable=False`) can be lowered there but never raised. Budgeted sources remember where the last refresh ran out of calls (`query_cursor:<source>`) and start there next time, so every query gets its turn.
Consequence: Targets beyond the budget are recorded as `skipped` with a `budget: ...` error (AT-SRC-08); the Sources page shows calls left today and this month.

## D-038: Minimum interval per target, and missing keys (2026-12-09, milestone M4)
Context: SPEC §4.2 lists `min_interval` in the policy without defining its scope. Adzuna and USAJOBS can't run without keys (and USAJOBS without an email).
Decision: `min_interval` applies per source x target: a target that ran successfully more recently is skipped with a plain reason ("ran 1 hour ago; Jobicy asks for at least 6 hours between runs"). Defaults: Remotive, Himalayas and Jobicy 6 h; RemoteOK, WWR and ProBlogger 1 h. A source missing a key is silently left out of a normal refresh, and explained ("needs Adzuna app key (see Setup)") when it is run by name. Each connector only receives the secrets it declares.
Consequence: Manual "Run now" respects the same intervals, so a click can't hammer a source.

## D-037: Himalayas uses its search endpoint with `page` (2026-12-09, milestone M4)
Context: AT-SRC-05 mentions Himalayas paging by offset. The live API (checked 2026-12-09) says offset paging on the browse feed is deprecated in favour of a cursor, and that search pages with `?page=N` (20 per page, `totalCount`) and has no cursor.
Decision: The connector uses `/jobs/api/search?q=..&sort=recent[&country=US]&page=N`, stops at `totalCount` or an empty page, and stops early when a whole page is older than the window (FR-206). The browse feed isn't used.
Consequence: AT-SRC-05 is tested with page 1/page 2 fixtures and an all-old page.

## D-036: Refreshes from the UI run on a background thread (2026-12-09, milestone M4)
Context: FR-207 needs "Refresh now" with live progress polled every 2 s; the scheduler arrives in M7.
Decision: `RefreshManager` runs one refresh at a time on its own thread and event loop, receiving per-target progress from the orchestrator. The header widget and the Sources list poll while it runs and get HTTP 286 (stop polling) when it ends; when idle they wake on a `refresh-started` event. "Last run" on a card is each target's latest run within 15 minutes of the source's newest run, so a successful retry replaces the failure it fixed. Until M7, "Next run" reads "When you refresh" (or the cooldown end).
Consequence: The M7 scheduler should start refreshes through the same manager so the UI shows them.

## D-035: Setup wizard and secret handling in the UI (2026-12-09, milestone M4)
Context: FR-101/FR-104. The CSRF rules need the `HX-Request` header or the CSRF token header, which a plain HTML form can't send, and saved keys shouldn't be sent back to the browser.
Decision: The wizard and editors post with HTMX (plain posts with the token header also work and redirect). Key fields are password inputs with a Show/Hide button for what the user types; a saved key is never rendered, only "A key is saved", with a "Remove" box. `.env` gets one `NAME='value'` line per key (owner-only file mode on POSIX), only known names, printable characters only; new values are added to the log redactor at once. Settings and secrets take effect without a restart. The first visit to `/` opens `/setup` until it has been saved once (or a profiles file exists). The scraper toggle is shown with the SPEC §11 notice but disabled until the plugin exists (M7). OS keyring storage (a SHOULD) is deferred.
Consequence: `config.toml` lines are replaced in place so its comments survive; a value that fails validation changes nothing.

## D-034: Profile editor writes clean YAML (2026-12-09, milestone M4)
Context: FR-103 wants a form editor and hand-editable YAML; PyYAML can't keep comments when re-writing a file.
Decision: Form saves validate with the same parser the app uses, then write the whole file with `yaml.safe_dump` (a short header points to `config/role_profiles.example.yaml` for the commented schema). Fields the form didn't send (unknown `sources.*` keys) are kept. "Edit as YAML" saves the text exactly as typed, after the same validation; invalid YAML is reported with its line and the old file stays. A broken file never crashes the app: the Profiles page explains it and links to the YAML editor.
Consequence: Comments in a hand-edited file are lost the first time the form editor saves it; the page says nothing about that yet (M8 polish).

## D-033: Fixtures for multi-company feeds use synthetic descriptions (2026-12-09, milestone M4)
Context: Remotive, Himalayas, Jobicy, RemoteOK, WWR and ProBlogger responses list many real employers, and their descriptions name customers, investors and people.
Decision: Each recorded item keeps its real structure, ids, dates, salary fields and locations; company names and slugs are replaced with Acme/Globex/Initech/Umbrella Labs, logos removed, and descriptions replaced with short synthetic text in the original markup shape. Trimmed pages have their totals adjusted (`_meta` says so). Adzuna and USAJOBS fixtures are synthetic from the documented shapes because no keys were available. The scrub check passes.
Consequence: A live check with keys (docs/LIVE_CHECK.md) must confirm the Adzuna and USAJOBS shapes.

## D-032: Location parsing for feed regions (2026-12-09, milestone M4)
Context: Real feed values "Anywhere in the World", "Anywhere in the U.S. (remote job)", "USA, Canada" and "Washington, D.C." parsed as a city named "World", a worldwide job, a Canada-only job and Washington state.
Decision: A named country or state beats "anywhere" for the remote scope; "world" counts as a worldwide word; two different countries in one string are two places; "D.C." is normalized to DC; filler words include "job".
Consequence: Covered in the AT-NORM-03 table.

## D-031: Test seams for outbound traffic in the web app (2026-12-09, milestone M3)
Context: E2E-04 needs "Add company" to talk to a mocked Greenhouse API from a real browser.
Decision: `create_app()` takes an `http_factory` and a DNS `resolver` (defaults: a real `HttpClient` and the system resolver). E2E-04 runs uvicorn in-process with a fixture-backed transport; the subprocess-based E2E servers still use the real defaults and make no outbound calls.
Consequence: No environment-variable switch exists that could redirect a user's traffic.

## D-030: Detail fetching, search terms and the add-company count (2026-12-09, milestone M3)
Context: SOURCES asks for details only for profile-matching jobs on big boards, and Workday searches built from profile terms.
Decision: SmartRecruiters and Workday fetch details only for titles matching an enabled profile's `title_any` (every title when no profile is enabled), at most 50 per board per refresh; a failed detail never fails the board. Workday searches each of the profiles' `workday_search_terms` (or their first five `title_any` terms), at most 10 terms, merged by `externalPath`. The add-company confirmation reports the board's own total (`totalFound` / `total`) and stores it in `company.ats_meta.confirmed_job_count` (there is no count column).
Consequence: Adding a 5,000-job SmartRecruiters company costs one request.

## D-029: Discovery rules (2026-12-09, milestone M3)
Context: FR-303/304 leave the details open.
Decision: Only boards in a non-ATS posting's direct or apply URL are discovered (a `gh_jid` link on an employer's own domain identifies the job, not the board). A discovered board attaches to an existing company with the same key that has no ATS yet, unless that company is ignored. New boards are watched if `auto_watch_discovered` is on and fewer than `max_watched_companies` are watched; only then are they fetched in the same refresh. "Remove" on the Companies page marks the company ignored, so discovery can't bring it back.
Consequence: AT-DISC-01..03 pass through the real orchestrator with a stand-in scraper connector.

## D-028: `posting.ats_ref` and job ids for the new ATSs (2026-12-09, milestone M3)
Context: FR-407 rule 1 must work in both directions (listing first or ATS first), and live data showed Workable job URLs carry no account name.
Decision: Migration 0002 adds an indexed `posting.ats_ref` ("greenhouse:42"). ATS postings store `<source>:<source_job_id>`; other postings store the ref parsed from their links; matching looks the ref up in either direction. Job ids: Workable = shortcode, SmartRecruiters = posting id, Workday = `<tenant>:<externalPath>`; Workday companies use the slug `<tenant>/<site>` with `{tenant, wd_host, site}` in `ats_meta`.
Consequence: The content hash uses the source's own date text, so Workday's "Posted 3 Days Ago" doesn't look like an edit on every fetch (FR-203).

## D-027: SSRF guard scope and residual risk (2026-12-09, milestone M3)
Context: NFR-SEC-5 and the `local-app-security` skill.
Decision: Every user-influenced URL (detect, careers pages, job pages they link to) goes through `ingest/ssrf.py`: http/https, ports 80/443, no credentials, every resolved address public (IPv4-mapped IPv6 unwrapped), `.local`/`.internal`/`localhost` refused, checked again on every redirect (max 5), 10 s, 5 MB. JSON-LD job pages must share the careers page's registrable domain (a simple eTLD+1). Residual risk accepted for a single-user local app: DNS can change between the check and the connection (no IP pinning). (Closed by D-119.)
Consequence: README "Known limitations" will mention it (M8).

## D-026: Fixtures for the M3 sources (2026-12-09, milestone M3)
Context: Same approach as D-014.
Decision: Recorded live and anonymized: SmartRecruiters list + detail (the detail's `creator`, a recruiter's name, was removed), Workday search page, a Workday 429 block page, Workable widget board and an empty board. The Workday job detail is synthetic (live detail requests got 429 and weren't retried). JSON-LD careers pages and detection pages are synthetic HTML.
Consequence: SOURCES.md marks Workday's detail endpoint as still needing verification.

## D-025: Staffing agencies (2026-12-09, milestone M3)
Context: FR-305 (SHOULD).
Decision: `config/staffing_agencies.txt` (editable) plus heuristics: agency-like words in the company name, or "on behalf of our client" style phrases in the description. Multi-word agency names also match as a prefix ("Robert Half International"); single words must match exactly. The flag is filterable and not scored.
Consequence: Demo data marks its two made-up agencies the same way.

## D-024: E2E browsers live inside the project; `uv run pytest` skips e2e/live/perf (2026-12-09, milestone M2)
Context: The gate needs Playwright from M2. The owner asked that nothing outside the project folder be changed while they're away.
Decision: Chromium was installed with `PLAYWRIGHT_BROWSERS_PATH=.playwright-browsers` (gitignored); `tests/e2e/conftest.py` uses that folder when it exists, so CI keeps Playwright's default location. Pytest `addopts` now ends with `-m "not e2e and not live and not perf"`, so plain `uv run pytest` is the network-free default suite CLAUDE.md describes; `-m e2e` etc. override it.
Consequence: E2E servers are real `serve` processes on temp data dirs; tests may only reach 127.0.0.1.

## D-023: Demo data is generated, not a static file (2026-12-09, milestone M2)
Context: FR-102 asks for bundled fixture data (300+ jobs, 6+ sources) that works offline.
Decision: `employmentmaxxing/demo.py` generates 45 days of postings from a fixed seed and feeds them through the real ingest pipeline day by day (329 jobs, 10 sources, dedupe and date refreshes included). Companies are fictional, links point at example.com, and demo companies have no ATS slug so no link can reach a real board. Loading twice changes nothing. Scores (M5) and tracker statuses (M6) are added to the demo when those features exist.
Consequence: `employmentmaxxing demo` and the "Load sample data" button share `load_demo()`.

## D-022: State changes need HTMX or the CSRF header (2026-12-09, milestone M2)
Context: NFR-SEC-3 requires `HX-Request` or a CSRF token plus a same-origin `Origin` on every state-changing request.
Decision: Forms post through HTMX (which sends `HX-Request` and the token header from `<body hx-headers>`). A plain no-JavaScript form post is refused with 403 rather than parsing tokens out of request bodies. The app needs JavaScript anyway (vendored HTMX 2.0.11).
Consequence: The middleware never buffers request bodies.

## D-021: Search semantics the spec leaves open (2026-12-09, milestone M2)
Context: FR-602/§10 don't pin down every edge.
Decision: Each location-based filter matches if any of a job's locations matches, independently of the other filters. `remote_scope=us` keeps remote locations not restricted to another country (unknown scope counts); `worldwide` keeps only worldwide. The "Remote (US)" metro uses the same rule. `location` values are separated by ";" because metro names contain commas. `salary_min` compares the annualized maximum in USD; other currencies count as unknown; predicted salaries below the threshold are always excluded. Profiles let `unknown` employment types through. The query language allows exclusions only at the top level (others fall back to plain words with a hint); relevance uses bm25 weights title 10, company 4, description 1, location 2, plus half-weight for a profile's `keywords_any`.
Consequence: An independent Python oracle in `tests/integration/test_search.py` encodes these rules and must agree with the SQL.

## D-020: Descriptions are sanitized again when rendered (2026-12-09, milestone M2)
Context: Stored descriptions are sanitized at ingest, but the DB returns plain strings, so the `SanitizedHtml` type can't follow them.
Decision: The Jinja `|sanitized` filter passes `SanitizedHtml` through and runs nh3 on anything else. `|safe` is banned by the template lint test.
Consequence: Even hand-edited or migrated HTML can't reach the page unsanitized (tested with an XSS payload written straight to the DB).

## D-019: Stylesheet and front-end files (2026-12-09, milestone M2)
Context: SPEC §2.3 suggests Pico.css.
Decision: Kept the small hand-written `app.css` (light/dark, focus rings, cards, chips); vendored HTMX 2.0.11 with its version and SHA-256 in `web/static/vendor/VERSIONS.txt`. The HTMX config disables eval and script tags and allows same-origin requests only.
Consequence: No Node build step; nothing loads from a CDN at runtime.

## D-018: Bundled config is read from `config/` (2026-12-09, milestone M1)
Context: Location parsing needs `config/metros.yaml` (and later the starter profiles) at runtime, but `config/` is outside the Python package.
Decision: `employmentmaxxing.resources.bundled_config_path()` reads `src/employmentmaxxing/data/` if present, else the repo's `config/`. Built wheels get copies through hatch `force-include`. `config/` stays the single source of truth.
Consequence: No duplicated data files in the source tree.

## D-017: Normalization judgment calls (2026-12-09, milestone M1)
Context: FR-401..405 leave edge cases open.
Decision: Titles drop parentheticals that hold digits, places or employment words ("(Contract)", "(Summer 2027)", "(NYC)"); "PR" in a title is public relations, not Puerto Rico. Seniority: "staff writer/editor/reporter..." and "lead generation" are not lead_plus. Years required = the **smallest** credible "N years" mention (a "5+ preferred" line never hides a job whose stated minimum is lower); "founded 12 years ago" and "2-year contract" don't count. Salary: a lone "$N" ≤ 300 with no unit is ignored (gift cards, fees); unitless values between 300 and 15,000 are ambiguous and ignored; daily rates annualize x260. Employment type from descriptions only counts explicit statements ("a contract role", "this is a full-time position"; since D-112 this holds for internships and freelance work too, and full-time statements come first). Lower-case state codes count right after a city ("seattle, wa").
Consequence: Each rule has table tests in `tests/unit/normalize/`.

## D-016: Best date credibility and the refresh flag (2026-12-09, milestone M1)
Context: FR-408 asks for priority order *and* the earliest credible date across postings.
Decision: An `exact` claim wins unless it is more than 1 day newer than when we first saw the job (then it isn't credible). Otherwise the earliest of the remaining claims and `first_seen_at` (lower bound) wins; on a tie the stronger confidence wins. Each posting keeps its earliest and latest claim in `job.posted_claims`; `date_refreshed` is set when any non-lower-bound claim is newer than the earliest known date by more than 3 days.
Consequence: AT-DATE-01/02/04 hold through real ingest (`tests/integration/test_ingest.py`).

## D-015: Dedupe details (2026-12-09, milestone M1)
Context: FR-407 names a "small role-noun lexicon" and company suffixes but not exact lists.
Decision: Role nouns are a fixed list in `match/dedup.py` (writer, copywriter, editor, engineer, analyst, ...; seniority words excluded); titles conflict only when both have role nouns and share none. Company keys also drop "corporation", "incorporated", "limited", "company", "plc", "gmbh". Two postings open at the same time with the same company, title and location are one job (since D-112, on an employer's own board only when their text is the same too). Canonical fields are copied when a posting of the same or a better tier arrives (the most recent fetch wins within a tier); they are not recomputed if the canonical posting later closes.
Consequence: M5 liveness may revisit canonical re-selection when a tier-1 posting closes.

## D-014: Fixtures recorded live from public boards (2026-12-09, milestone M1)
Context: The `record-test-fixture` skill wants real response shapes; the owner allowed public, read-only fetching.
Decision: One `board_basic` fixture each for Greenhouse, Lever and Ashby was recorded from a public board on 2026-12-09 (real slugs only in the recording command; names replaced with Acme), trimmed to 4 jobs. Edge cases (404, XSS content, missing dates, EU host, unlisted jobs, hourly salary) are synthetic and derived from those, with `_meta.synthetic = true`.
Consequence: SOURCES.md "(verify)" marks were cleared for the confirmed Greenhouse, Lever and Ashby fields.

## D-013: Budgets are charged by the HTTP client (2026-12-09, milestone M1)
Context: The connector skill said connectors call `ctx.budget.spend(1)` before each request, which a connector can forget and which misses retries.
Decision: `SourceHttp.request()` charges one call per real request, retries included, before sending. Connectors never touch the budget. The skill text and scaffold template were updated to match. Budgets are per UTC day and month in `source_budget`.
Consequence: A spent budget raises `BudgetExhausted` before any request goes out; the run is `skipped: budget`.

## D-012: Retry policy (2026-12-09, milestone M1)
Context: NFR-POL-2 says "up to 3 attempts ... (1 s, 2 s, 4 s)" while AT-SRC-03 says "retried up to 3 times". SPEC §2.3 suggests tenacity.
Decision: First try plus 3 retries (4 requests), backing off 1 s, 2 s, 4 s with up to 25% jitter, on 429/5xx/timeouts/connection errors. `Retry-After` up to 10 min is waited out; longer raises `RateLimited`, which sets a per-source cooldown (the `Retry-After` length, default 1 h) and stops that source's other targets in the same refresh. Implemented as a small loop with an injectable sleep instead of tenacity, so tests run instantly.
Consequence: tenacity is not a dependency.

## D-011: Greenhouse boards that live on the employer's domain (2026-12-09, milestone M1)
Context: The recorded Greenhouse board returns `absolute_url` on the employer's careers site (`careers.<company>.com/...?gh_jid=<id>`), not on boards.greenhouse.io.
Decision: ATS URL matching (`match/ats_urls.py`) also recognizes any URL with a numeric `gh_jid` parameter as Greenhouse job `<id>`.
Consequence: Postings from other sources that link to an employer-hosted Greenhouse page still merge into the ATS job.

## D-010: Dependencies arrive with the milestone that uses them (2026-12-09, milestone M0)
Context: SPEC §2.3 lists nh3, rapidfuzz, feedparser, tenacity, APScheduler, keyring and the `scrapers` extra (python-jobspy). None is used in M0.
Decision: Add each in the milestone that first uses it (nh3/tenacity/rapidfuzz in M1, feedparser in M4, APScheduler and the `scrapers` extra in M7). `tzdata` is added now: Windows has no IANA time zone database for `zoneinfo`.
Consequence: Smaller audit surface for pip-audit (Q8) until code needs a package. Build backend is hatchling; Python is pinned to `>=3.12,<3.13`.

## D-009: Hand-written stylesheet in M0; HTMX is vendored in M2 (2026-12-09, milestone M0)
Context: SPEC §2.3 suggests a classless stylesheet "for example, Pico.css" and vendored HTMX. The M0 status page needs no JavaScript.
Decision: `web/static/css/app.css` is a small hand-written stylesheet (light/dark, focus rings, text-labelled status badges). HTMX (and SortableJS in M6) will be vendored when the first page needs them, with versions recorded in `web/static/vendor/VERSIONS.txt`.
Consequence: Vendoring HTMX downloads a file from the internet, so it needs the owner's OK at M2. FastAPI's `/docs` is disabled because Swagger UI needs inline scripts that the CSP blocks.

## D-008: `serve` is idempotent; `/` shows the status page until Search exists (2026-12-09, milestone M0)
Context: NFR-PRT-2 says launchers must be re-runnable; a non-technical user may double-click twice.
Decision: Before binding, `serve` checks the port. If EmploymentMaxxing already answers `/api/health` there, it prints "already running", opens the browser (with `--open`) and exits 0; if another program holds the port it explains and suggests `--port`. Until M2, `/` redirects to `/status` (doctor checks plus database counts).
Consequence: M2 replaces the `/` redirect with the Search page.

## D-007: Host allowlist includes the port; extra hosts are configurable (2026-12-09, milestone M0)
Context: NFR-SEC-4 says reject a `Host` that isn't `127.0.0.1:<port>` or `localhost:<port>` "unless configured otherwise". Starlette's `TrustedHostMiddleware` ignores the port.
Decision: One pure-ASGI `SecurityMiddleware` checks `Host` against `host:port` pairs (plus `[::1]:port` or the custom `--host`), then CSRF/Origin, then adds the security headers. `extra_allowed_hosts` in config.toml is the "configured otherwise" escape hatch.
Consequence: Two instances on different ports also refuse each other's Host headers (tested in AT-PLAT-04).

## D-006: `doctor` on a fresh install reports the missing database as a warning (2026-12-09, milestone M0)
Context: AT-PLAT-01 requires `doctor` to exit 0 on a clean checkout, where no database exists yet.
Decision: `doctor` never creates or migrates the database. A missing database or pending migrations are WARN; only FAIL (bad Python, unwritable data dir, invalid settings, schema newer than the app, no FTS5) exits non-zero. `serve` and `init` apply migrations automatically.
Consequence: `doctor --json` gives the machine-readable report; the status page shows the same checks.

## D-005: `EMPLOYMENTMAXXING_CONTACT_EMAIL` overrides the configured contact email (2026-12-09, milestone M0)
Context: The owner listed `EMPLOYMENTMAXXING_DATA_DIR`, `EMPLOYMENTMAXXING_DB_URL` and `EMPLOYMENTMAXXING_CONTACT_EMAIL` as the settings read from the environment. The spec only had the first two (the fixture recorder already used the third).
Decision: Contact email precedence is env var > `contact_email` in `<data_dir>/config.toml` > none. It is validated as an email address and used in the NFR-POL-3 User-Agent. Data dir precedence is `--data-dir` > env var > platform default; DB URL is env var > `<data_dir>/employmentmaxxing.db`.
Consequence: Naming was already consistent with the owner's corrections (app "EmploymentMaxxing", package and command `employmentmaxxing`), so nothing was renamed.

## D-004: pytest-socket and asyncio on Windows (2026-12-09, milestone M0)
Context: On Windows, asyncio's event loop creates its wake-up pipe with `socket.socketpair()`, an AF_INET loopback pair. `--disable-socket --allow-unix-socket` blocks it, so FastAPI's TestClient can't start an event loop.
Decision: `tests/conftest.py` wraps `socket.socketpair` (Windows only) so it alone uses the real socket class. Every other socket, connect and DNS lookup stays blocked (verified: a real `httpx.get` still fails). Real-server tests use `@pytest.mark.allow_hosts(["127.0.0.1"])`.
Consequence: Q6 network isolation holds on all three OSes.

## D-003: Ruff does not touch Markdown (2026-12-09, milestone M0)
Context: Ruff 0.17 formats Python code blocks inside `.md` files. The first `ruff format .` rewrote the Protocol block in SPEC.md §4.2.
Decision: `extend-exclude = [".claude", "*.md"]`. SPEC.md was restored byte-for-byte from the original `employmentmaxxing-spec.zip`, and every other spec file was checked against the zip (unchanged).
Consequence: Q2 (`ruff format --check .`) covers Python only.

## D-002: Denormalized `job.company_name` and `job.location_text` for FTS5 (2026-12-09, milestone M0)
Context: SPEC §7 defines `job_fts` as an external-content FTS5 table over `job(title, company_name, description_text, location_text)`, but `job` has no `company_name` or `location_text` columns, and external content needs them.
Decision: Add both columns to `job`, filled at ingest. Insert/delete/update triggers keep `job_fts` in sync; the update trigger fires only when an indexed column changes, so score and status updates stay cheap. Alembic's autogenerate ignores `job_fts*` tables.
Consequence: Renaming a company must also update its jobs' `company_name` (M3 company code).

## D-001: Type checker is mypy --strict (2026-12-09, milestone M0)
Context: NFR-MNT-1 allows mypy --strict or pyright strict, chosen once.
Decision: mypy --strict over `src/` (`[tool.mypy] strict = true`).
Consequence: The gate's Q3 runs mypy.

## D-000: Owner decisions at spec time (2026-12-09)
Context: Owner interview before the spec was written.
Decision: Local app, one copy per person (D1). LinkedIn/Indeed only via an opt-in, logged-out scraper plugin (D2). Tracker only on the applying side, with no AI writing/autofill/auto-apply (D3). Python + server-rendered web UI (D4).
Consequence: No auth or hosting work; plugin policy in SPEC §11; tracker scope in FR-900s.
