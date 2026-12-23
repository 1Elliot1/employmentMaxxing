# Changelog

All notable changes to EmploymentMaxxing. Versions follow semantic versioning; v1.0.0 is the first release for end users.

## [Unreleased]

v1.0.0 will be tagged once the owners sign off after a fresh install with the launchers on both their machines (ACCEPTANCE §6, ROADMAP C4). CI already passes on Linux, Windows and macOS.

### Added
- Alerts: an email as soon as a refresh finds a Strong match (score 75 or more) in a saved search with "Email me" on, instead of with the next daily email. Off by default, at most 3 emails a day, and each job is sent once.
- Add a company by its website: type `acme.com` and the app follows the site's own "Careers" links to the job board, and says where it found it. Works for a whole list and in `add-company` too.
- Resumes and cover letters: keep the versions you send in the Tracker, pick one on each application and open it from there with one click. Insights shows which version gets replies. The files stay on this computer and are part of your backups.
- How a company hires: job pages and the Companies page say how long its jobs usually stay open, how often it posts the same role and whether it often lists the same job again. This comes from the jobs the app has seen, so it appears once there's enough history, usually after a few weeks.
- `employmentmaxxing restore` puts a backup back when the app can't start. If the database is damaged, the launcher's window says so and offers the newest good backup.
- "Companies to hide" in Settings: jobs from these companies never show up, not in any search, not on Today and not in the daily email. The list is part of the setup export.

### Security (D-119)
- The app connects only to addresses on the public internet, checked at the moment of connecting, so a website can't steer it to your router or another device at home. Each job source can only be asked at its own address, whatever an imported setup file says.
- Broken or hostile web pages and listings can't freeze the app any more, and job links are only ever web addresses.
- Another program's settings for Claude can't replace the key you saved.

### Fixed (first start, D-120)
- A new install waits for Setup before it looks for jobs, and then searches only for what you picked.
- Saving works while a refresh is running. Before, "Save and start searching" and other buttons could fail during a big refresh.
- Error messages stay in view, also on long pages.
- When a site stops answering halfway, the jobs it had already sent are kept.
- Jobvite companies whose jobs page is only a welcome page no longer look as if they had no jobs.

### Fixed (Workday, D-121)
- When Workday turns the app away, the app stops at once, keeps the jobs it was given and tries again a day later. Sources and Companies say so and lead to the company's own jobs page. Before, it tried three more times and called it "rate limited".
- You can watch a Workday company even while Workday refuses. Before, adding it failed.
- A source that's pausing keeps showing its last real run and no longer offers a "Run now" that did nothing.

### Fixed (everyday use, D-119)
- A saved search whose role profile was deleted finds nothing and says why. Before, it matched every job, in Triage and emails too. Deleting a profile first names the searches that use it.
- Holding down a Triage key acts on one job, not the whole queue.
- Setup shows your choices again after a mistake instead of turning every source back on, and keeps a refresh interval you set in Settings. "Nothing was saved" is now true in Setup and Settings.
- Applications for jobs in many cities can be edited, and emptying "Applied on" undoes a mistaken "Mark applied" once the status is back to Saved.
- Jobs of a company you just added get their Real Job Score at once, so they show up on Today and in your saved searches.
- Adding a company whose source is turned off says so. A source that's off, or asked the app to wait, is left alone.
- A second edit or removal on People shows, and so do the error messages of the YAML editor and the board finder.
- When a job was closed and posted again, cards, Triage and emails open the new listing.
- On page 2 of a saved search, only new jobs are marked New.
- "Delete all data" names files it couldn't delete and says where your backup copies are.
- When a refresh stopped early, its message stays even if a new company is fetched right after.
- Links on careers pages that set their own starting address (`<base href>`) work.

### Fixed (adding companies, D-117)
- Two companies whose own careers pages use the same job number no longer overwrite each other's jobs.
- A company read from its own careers page gets its real name instead of "Https:". If you already have one called that, use Rename on its row.
- Checking a company's own careers page takes a few seconds instead of up to a minute, and the rest of the app stays responsive while a slow website is looked up.
- On a company's own careers page, links that only filter the list no longer take the place of jobs, and the notice says how many jobs are really fetched.
- Workday and Teamtailor boards no longer get a wrong "doesn't look like this company" warning when they have no open jobs.
- Bad addresses, damaged pages, malformed links and very slow sites give a clear message instead of "Something went wrong".

### Fixed (pages)
- When email isn't set up, Saved searches names what's missing the way the Settings page does.
- Email, link, password and time boxes look like the other boxes.

### Fixed (updates and backups, D-114)
- Closing the app, or losing power, in the middle of an update can't harm your data any more: the update works on a copy.
- Backups are checked before older ones are deleted, so a damaged database can't push out your good backups.
- When the automatic backup fails, Today and Settings say so and why. Before, only the log file did.
- Two copies of the app can use the same folder for their backup copies without deleting each other's. Your copies are now in a subfolder there.
- If the USB drive for your backup copies wasn't plugged in, the newest backup is copied once it's back.
- An old backup that another program has open no longer stops the app from starting.
- Large hidden files left by a backup that was cut off are removed.

### Fixed (search results, D-113)
- Jobs in Oregon, Indiana and Oklahoma keep their state, so searching for "Portland, OR" finds them. "California, United States" is a state, not a city.
- Jobs in Berlin or Toronto are no longer taken for jobs in Delaware or California, and "Cambridge, UK" no longer shows up in a search around Boston.
- Pay is read more completely: both ends of "$120,000.00 - $150,000.00", "$28.50/hr - $32.00/hr" and "between $60,000 and $75,000". A signing bonus, a budget or an insurance sum is no longer taken for the salary.
- The minimum yearly salary in a role profile now works. Jobs that don't state their pay are still shown.
- "Clear all filters" clears the role profile too.
- "Join our talented team" and similar ordinary sentences no longer cost a job 15 points, and a job that is on the company's own site under another place is no longer called missing from it.
- A posting with thousands of digits in a row can't stall a refresh any more.
- After saving in Settings, the page goes to the "Saved" message.
- As with the last update, the first refresh takes longer than usual, because every job is read again.

### Fixed (jobs you never saw, D-112)
- Every opening on a company's job board is now a job of its own. Before, "Security Engineer" could disappear behind "Senior Security Engineer" at the same company, and the one you did see was marked "Reposted" and scored lower. Jobs you already have are put right at the next refresh; anything you saved or applied to stays as it is.
- Titles keep specialisms such as "Distributed Systems", "Global Payments" and "Hybrid Cloud", so you can search for them.
- A full-time job that mentions interns, an internship program or freelancers is no longer taken for an internship or freelance work, and hidden by your role profile.
- "At least 18 years of age" and "25+ years in business" no longer count as years of experience you'd need.
- The first refresh after this update takes longer than usual, because every job is read again. You may see more jobs than before from companies with many openings.

### Fixed (refreshes and matching, D-111)
- One site answering with something unexpected no longer stops the whole refresh, or makes it start over every minute. That site is marked "Failed" on Sources, and the others carry on.
- Reading a big company's board for the first time no longer locks the app for many seconds, so Save and Mark applied keep working meanwhile.
- The daily check of your saved and applied jobs no longer closes jobs that are still open, and a job it closed gets a second look if the job board still lists it.
- A job whose closing date is extended opens again, and jobs stay open to the end of their closing day.
- Jobs of a company whose board is gone, or that you stopped watching, turn "Possibly stale" after 10 days and no longer say "On company site".
- A role a company lists several times at once is no longer called a repost. Listing it again later still is.
- Jobs from different employers that hide their names are no longer merged into one.
- The Companies page no longer gets stuck on "getting its jobs…" when the jobs arrive just as the page opens.

### Fixed (nothing you typed gets lost, D-110)
- Restoring a damaged or unsuitable backup no longer harms your current data: the backup is checked and brought up to date first, and only then replaces what you have. If something is wrong with it, Settings says what.
- After a restore, the restored settings are used right away. Before, the app kept the old ones and could save them over the restored ones.
- If your role profiles file has a mistake in it, Setup says so and links to the editor, instead of replacing the file with the starter profiles.
- Marking a job applied keeps the title, company, place, pay, link and description you typed or corrected.
- In the Tracker, "Save and mark … done" saves a note you're typing along with finishing the step. Before, the note was lost.
- Unsaving or dismissing a job no longer deletes its Tracker entry if you added anything to it, such as a note, a contact or a next step. The page tells you it's still there.
- Moving a card while its details are open, then saving the details, no longer moves the card back.

### Added (data kept safe across new versions, D-109)
- Before an update changes your data, EmploymentMaxxing backs it up; if the update fails, it puts your data back and tells you, so updating can't lose your jobs or tracker.
- While it's open it also makes one backup a day by itself. Settings lists each backup with why it was made, and keeps the newest 7 daily backups, 5 from before updates and 10 of the others.
- Optional: copy every backup to a second folder (OneDrive, a USB drive) from Settings > Backups, so a failed disk doesn't take your data with it.

### Fixed (with the Hacker News source)
- A source that waits a while between runs (Hacker News a day, Himalayas 6 hours) no longer says it runs "with the next refresh" when that refresh will skip it; it says when it can run again.
- A job's button says "Open on Indeed" (or LinkedIn, Himalayas…) when a post's link opens another job board, not "Apply on company site".

### Fixed (patch round 7)
- When a refresh finishes, Search shows its jobs without a reload: an empty "No jobs yet" fills in by itself (right after Setup, for one), and with results already on screen a note says how many new jobs came in, with a link to see them.
- Today no longer lists the automatic "Follow up" reminder under "Interviews coming up" once an application has moved on to Screening.
- Screen readers no longer find "Loading…" or "Checking…" on pages where nothing is loading.
- The Sources page says when each source runs next ("With the next refresh, in 5 hours") instead of "When you refresh", since refreshes run by themselves.
- On the Companies page, companies with jobs matching your role profiles are listed first, so they aren't lost among the boards found through job links.

### Fixed (patch round 6)
- Watching a company brings in its jobs within seconds (or as soon as a refresh that's already running finishes), instead of waiting for the next scheduled refresh. The page says when they'll arrive, and the Open jobs column shows "getting … from the board" meanwhile.
- After "Add several companies at once", the list of companies below updates by itself, and again when their jobs are in.
- A refresh says "Starting the refresh…" until it has checks to count, instead of "0 of 0 checks done".

### Fixed (patch round 5)
- While a refresh checks the company boards it has just found, the status at the top counts them, instead of saying every check is done.
- A job's button says "Open on Superpath" (or Himalayas, ProBlogger…) when the link opens that job board's page, and "Apply on company site" only when it goes to the employer.
- Jobs from an undisclosed employer ("<UNKNOWN>", "Stealth Mode Startup") no longer give their name to the company board they link to; the board is named from its address instead.

### Added (phase 2)
- Hacker News "Who is hiring?" as a job source: once a day it reads the newest monthly thread, where founders and hiring managers post their openings, and keeps the posts that name one of your profiles' job titles, with the company, places, remote or on-site, pay when given, and a link to the post and to the company's own job page. It's on for every profile; untick "Read Hacker News's monthly 'Who is hiring?' posts" in a profile to leave it out.
- Superpath as a job source for copywriting: its hand-picked content marketing jobs (writers, content leads, SEO, social), with the company, location, job type and often the salary, and a link to the employer's own posting. It's on for the copywriting profile; other profiles can turn it on in the profile editor ("Search Superpath's content marketing jobs feed").
- An optional Claude board finder (off by default, needs your own Anthropic API key): when adding a company by its careers page finds no job board, **Ask Claude to look for the board** has Claude read the company's pages and check likely boards, then shows what it found, how, and what it cost; you still click Watch. Spending is capped per company and per month (defaults $0.50 and $2.00) and checked before every step. Only the careers pages it opens are sent to Anthropic. Set it up under Settings > Claude board finder; `employmentmaxxing find-board` tries it from a terminal.
- People you know: a list of friends, former colleagues, recruiters and hiring managers at each company, with how to reach them, notes, and where the referral stands (not asked, asked, agreed, referred, couldn't). Each Companies row links to its people and shows the furthest referral; job pages say "You know 1 person at …"; the Tracker drawer lists the people at that application's company. Adding someone at a company that isn't in your list adds the company (not watched). Kept on this computer only.
- Pay ranges: Insights shows the usual yearly pay for each of your role profiles in each city (and "Remote (US)"), from job ads that state their pay in US dollars in the last six months: the middle half and the median, with how many jobs are behind it (at least 5). Estimated pay and part-time or temporary jobs are left out. A job page says whether its pay is below, within or above the usual range, or what the usual range is when the ad doesn't say.
- Jobvite as a company job source: paste a company's Jobvite link (`jobs.jobvite.com/…`) to watch it, or add its careers page and detection finds the Jobvite site on it. Every job is listed, with remote and hybrid jobs marked; jobs whose titles match your profiles also get exact posting dates, every location, pay (when the company gives it) and the full description.
- Teamtailor as a company job source: paste a company's Teamtailor link (`….teamtailor.com/jobs`, including North American `….na.teamtailor.com` sites) to watch it, or add its careers page and detection finds the Teamtailor site on it. Every job comes with its exact posting date, the full description, each office and whether it's remote or hybrid.
- BambooHR as a company job source: paste a company's BambooHR careers link (`….bamboohr.com/careers`) to watch it, or add its careers page and detection finds the BambooHR board on it. Jobs whose titles match your profiles get exact posting dates, pay and the full description. The application form in BambooHR's data is never stored.
- A **Today** page, now the home page: your daily goal (applications sent today, the last seven days and how many days in a row you've met it), saved searches with new jobs to triage (with how many are Strong or Good), follow-ups due, and interviews in the next two weeks. Set the goal in Settings ("Daily goal"; 0 turns it off).
- Rename a company on the Companies page. Boards that don't give a company name (such as Oracle and Workday) used to leave a short code like "acme" as the name. Tick "Also use it for jobs already found and in your Tracker" to rename the jobs you already have, so Search, the job pages, the Tracker and the daily email show the new name; a company name you typed in the Tracker yourself is kept.

### Changed (phase 2)
- Faster "Best match" sorting: searches sorted by relevance now take about half as long on large job lists (p95 194 ms down to 99 ms on 50,000 jobs), with the same order as before.
- Shorter, plainer wording: the footer is gone, and pages no longer describe what "EmploymentMaxxing" does in the third person (for example, the Sources page now starts "Company boards are checked for the companies you watch").
- The README's Quick start also explains installing and starting from a terminal (uv, `git clone`, `uv run employmentmaxxing serve --open`) and how to update.

### Fixed (phase 2)
- Starting a saved search's Triage no longer empties Today. "New" on Today now means a job you haven't opened or seen in Triage yet, so a search stays listed, with the count going down, until you've seen its jobs. The Saved searches page and the daily email still count jobs found since you last looked.
- A SmartRecruiters link for a company that isn't on SmartRecruiters is no longer accepted as a board with 0 jobs (SmartRecruiters answers "0 jobs" for any name). An empty SmartRecruiters board is now checked on its public careers page, which also gives the company's name. This affects Add a company, bulk add and the Claude board finder.
- The Claude board finder is also offered when the careers page refuses the check (HTTP 403 or 429), can't be reached, or links a job board that no longer exists, and Claude is told which of these happened. Before, it was offered only when the page opened and showed no board.
- When Claude finds a board with no open jobs, it now says "found a job board, but it lists no open jobs right now" (often a board the company stopped using) and offers "Watch it anyway", instead of reporting it as found.
- Ashby boards show the company's name, read from the board's public page (Ashby's job data leaves it out).
- When a careers page links a job board whose name doesn't look like the company's (one page linked an unrelated clinic's board), the check says so and suggests opening the board before relying on it. This also shows in bulk add and from the terminal.
- `employmentmaxxing doctor` now checks that each job source answers. It only opens a connection to each source's server, so it uses none of a source's daily allowance; `--offline` skips it. A source that doesn't answer is named with the reason ("timed out", "address not found").
- Setup's sources step is shorter: the 11 company job-board systems are one line ("used for the companies you watch", with how many are on) that opens to the list, the technical descriptions are gone, and the scraper plugin's notice is folded away while the plugin isn't installed.
- Saved searches fits a phone: below tablet width each search is a card with its new count, Email me and its buttons on screen, and long search summaries wrap instead of widening the table.
- After Setup, Search opens with your first role profile applied (and remembers the last profile you pick), and each profile gets a saved search of its Strong and Good jobs, so Today and Triage have something to show straight away. Triage's empty page can save one in one click.
- "Back to search" on a job page keeps your search and filters; the job page shows the Real Job Score at the top, with a link to the reasons.
- The header says "OK" after a good refresh (not "Working", which read as still busy), its "Last refresh" time keeps counting, and it notices refreshes that start by themselves.
- Sources on a fresh install: one note about watching companies instead of eleven, the company-board cards folded away, and no Run now button on a source that still needs setup.
- Setup: Adzuna and USAJOBS start off and turn on when you paste their key; the USAJOBS key points to the email it also needs; one "Get a free key" link per source. Placeholders start with "e.g." and no longer look filled in.
- Adding a company no longer mistakes BambooHR's own file servers for a company's board.
- The README explains how to update a downloaded copy (download it again; your data is kept).
- Mac: `start.command` opens with a double-click again after Download ZIP (it wasn't marked as a program), and the README explains the one-time security step on macOS 15 and later (System Settings > Privacy & Security > Open Anyway).
- Search on a phone shows results first: the Filters panel starts closed on narrow screens, and its heading says how many filters are on ("Filters (2 on)").
- Today and Triage agree: Triage starts with the jobs found since your last visit, and Today says how many older jobs you haven't opened come after them.
- Plainer notes: Search's empty page and the note after Setup point to the Refresh now button (and say when the first refresh starts by itself); Saved searches links to the daily-email settings; role profiles show "Remote, hybrid or on-site in my locations" instead of "onsite ok"; a search link with a value the app doesn't know says so in words; typing a company name where a link goes says to paste the full link.
- The Sources page no longer shows "Not run yet" for job-board systems none of your companies use, and says when a source skipped checks because its daily call limit was used up.
- The reason for dismissing a job has a visible label and stays next to the Dismiss button; Search links to your role profiles; every Setup step has the same box.
- The Status page shows the version again (it was only in the footer), and its "Job sources" line counts your real sources and names the ones that need a key or your email, instead of "no job sources installed yet". `employmentmaxxing doctor` reports the same.
- A job's posted date no longer reads "(first seen here), via First seen here."
- The Companies page's help text lists BambooHR.
- A company added by its link on Greenhouse, Lever, Ashby or BambooHR is named "Acme" rather than the link's lowercase "acme".

### Changed (phase 2, for developers)
- CI uses `actions/checkout` v7, `actions/upload-artifact` v7 and `astral-sh/setup-uv` 10.4.2, which run on Node.js 24 (Node.js 20 actions are deprecated).

### Added (after M8)
- Add several companies at once: paste a list of careers links (one per line, up to 100) on the Companies page. Each is found, confirmed and watched in the background with live progress; links already watched, on unsupported boards or with no board are reported. `employmentmaxxing add-company` also takes several links or `--file`.
- Two more looks in Settings > Appearance: **Neon Noir** (navy, cyan, magenta) and **Synthwave** (purple, pink, cyan), with near-white text that's easier to read than red on black. Same font, layout and glow; the red terminal look stays the default.
- Oracle Recruiting Cloud as a company job source: paste a company's Oracle careers link (`…oraclecloud.com/hcmUI/CandidateExperience/…`) to watch it. Posting dates are exact. Recruiter contact details in Oracle's data are never stored.
- "Remove sample data" in Settings (and `employmentmaxxing demo --remove`). Sample jobs now show a "Sample" badge and no listing links.
- Clearer messages for job boards that aren't supported yet, now also naming Oracle Taleo, SAP SuccessFactors and Eightfold.

### Fixed (after M8)
- After an update, browsers could keep showing the old styles or scripts until a hard refresh. Links to those files now change whenever the files do.
- Loading sample data into a database that already had jobs crashed, and changed the existing jobs' states and statuses. It now touches only the sample jobs.

### Changed (look and feel, chosen by the owner)
- New default look: deep black background, neon red text, terminal-style IBM Plex Mono font (bundled, works offline), high-contrast green/cyan/amber/grey for scores and statuses. Settings > Appearance offers "Light, for bright rooms".
- Narrow screens: form fields and grids shrink instead of widening the page; the Status, job-detail and import-problem tables scroll in their own box.

### Fixed
- A button pressed in the instant after part of a page updated (for example "Mark applied" straight after "Save", or a triage shortcut straight after the next card appeared) could post its form without HTMX and land on a "403 Missing or invalid CSRF token" page. Such submits now wait until HTMX is ready, then go through as normal (regression tests in `tests/e2e/test_journeys.py` and `tests/e2e/test_m7_journeys.py`).

### Added (M8: hardening and release readiness)
- Settings page: time zone, reminder timing, refresh interval, appearance, scraper interval, the daily email (including the app password, never shown again), backups with restore, setup export and import, job export, and "Delete all data" with typed confirmation. Navigation is now Search, Triage, Saved searches, Tracker, Companies, Insights, Sources, Settings.
- Commands: `backup`, `export jobs`, `export setup`, `import setup`.
- A README for people who don't use terminals: double-click quick start per system, the Real Job Score explained, free API keys, backups, troubleshooting, known limitations, and how to add a connector. A Dockerfile.
- Clear empty states when no source is turned on.

### Changed (M8)
- Faster searches on big databases (memory-mapped reads, a bigger cache, nightly query-planner upkeep): on 50,000 jobs the search API answers in under 160 ms for 95% of queries.
- Wide tables scroll inside their own box on small screens instead of widening the page.
- Every log line from every library is scrubbed of keys and passwords before anything writes it.
- Times on pages follow a time-zone change right away.

### Added (M7: saved searches, triage, scheduler, digest, scraper plugin)
- Saved searches: "Save this search" on the Search page; a Saved searches page with each search's filters in plain words, how many new jobs it has found since you last opened it, an "Email me" switch, and open, triage, rename and delete. Opening one marks the jobs found since your previous visit as New.
- Triage mode: go through a saved search's unseen jobs one at a time. Keyboard: j next, k previous, s save, d dismiss, o open the listing in a new tab, a mark applied, ? help. Every key is also a visible button.
- Automatic refreshes while the app is running, every `refresh_interval_hours` after the last full refresh (remembered across restarts; skipped while a refresh is already running).
- Daily email digest through your own email account (set up in config.toml and .env; see the README): new jobs scoring 55+ from searches with "Email me" on, and follow-ups due. Nothing is sent on quiet days. `employmentmaxxing digest` previews it; `--send` sends it.
- Optional scraper plugin for LinkedIn, Indeed, ZipRecruiter, Glassdoor and Google Jobs (`uv sync --extra scrapers`): off by default, on only after you acknowledge its notice, with hard limits (50 results per search, 200 per site per day, one run per site every 6 hours, a 24-hour pause after a block, no accounts, cookies or proxies). Its own section on the Sources page with per-site switches, the limits and "Disable all".
- Navigation now includes Triage and Saved searches.

### Added (M6: application tracker and insights)
- Application tracker: Save or "Mark applied" on any job card or job page puts it in the tracker with a copy of the posting (title, company, location, link, pay, description, score and posted date at the time), which stays even after the posting closes or disappears.
- Statuses Saved, Applied, Screening, Interviewing, Offer, Accepted, Rejected, Ghosted, Withdrawn. Any status can move to any other, and each move is recorded in the application's history.
- Board view with drag and drop between columns, plus a "Move to" menu on every card that works from the keyboard. Table view with sorting. Filters for status, how you applied, tag, applied dates and text search.
- Application details (beside the board or as a page): every field from FR-903, Markdown notes (sanitized), status history, the saved copy of the posting and a "Posting closed" badge when the job closes.
- Reminders: marking a job applied creates a "Follow up" due in 7 days. Due and overdue follow-ups show in the tracker header, as a count on the Tracker link and as a notice on Search.
- Ghost suggestions: after 21 days in Applied with nothing happening, the tracker asks "Mark as ghosted?". Nothing changes unless you choose; "Not yet" puts it off for a week.
- Add an application by hand; a link that matches a job EmploymentMaxxing already knows is linked to it.
- CSV export of every application, and CSV import from any spreadsheet with a column-matching step. Bad rows are listed with the reason; rows already in the tracker are skipped.
- Insights page: funnel, applications per week (last 12 weeks), response rates by where you found the job, how you applied, Real Job Score and posting age when you applied (with n on every row, small groups greyed out), median days to first reply, and new jobs per source.
- JSON API: `GET/POST /api/applications`, `GET/PATCH/DELETE /api/applications/{id}`, `POST /api/applications/{id}/status`.
- Demo data now includes about 60 applications covering every status.

### Added (M5: liveness and the Real Job Score)
- Real Job Score exactly as `docs/SCORING.md` defines it: freshness, verification, salary and vacancy transparency, evergreen wording, reposts, quality and staffing signals, with evidence for every line. Default weights in `scoring/default_weights.yaml`; override them in `<data_dir>/scoring.yaml` and run `employmentmaxxing rescore`.
- Vacancy disclosure detector: "not for a current vacancy" (score capped at 15) and "intends to fill this position by <date>".
- Score chips with Strong / Good / Caution / Likely stale labels and a top-3 tooltip; the job page shows the whole breakdown.
- Liveness: company-board jobs close after two misses from complete board reads; other jobs go stale after 10 unseen days; official closing dates close jobs; saved and applied jobs get a daily link check. Jobs missing from a freshly read company board are marked as contradicted.
- Reposts: a new listing of a closed job reopens it and counts as a repost, keeping the original posting date.
- Nightly maintenance (sweep, link checks, full rescore) runs with a refresh when it's due.

### Added (M4: job APIs, feeds, setup)
- Connectors for Adzuna and USAJOBS (with free keys), Remotive, Himalayas, Jobicy and Remote OK (no key), and the We Work Remotely and ProBlogger RSS feeds. Each names its source and links back to the listing.
- Searches built from role profiles (FR-205): per-source terms, categories and series codes, times locations, deduplicated. `employmentmaxxing refresh --profile <id>`.
- Per-source politeness: minimum time between runs, daily/monthly call budgets (configurable in `[budgets]`, never above a source's own terms), query rotation when a budget runs out, keys only passed to the source that needs them.
- Sources page: on/off switch, attribution, "good for" note, last run with counts and duration, calls left, rate-limit pause, expandable error details and "Run now". A "Refresh now" button with live progress in the header.
- Setup wizard on first visit: starter profiles, locations and remote preference, sources and API keys (masked, with show/hide; saved keys are never shown again), the scraper notice (off), refresh cadence and contact email.
- Role profile editor: a form per profile, new/turn off/delete, and a validated YAML editor that never saves a broken file.

### Fixed (M4)
- Locations: "Anywhere in the World", "Anywhere in the U.S.", "USA, Canada" and "Washington, D.C." now parse correctly.

### Added (M3: more boards, detection, discovery)
- SmartRecruiters, Workable, Workday (CXS) and schema.org JSON-LD careers-page connectors.
- ATS detection from any careers URL (URL patterns, embedded boards, JSON-LD, unsupported ATSs) with an SSRF guard on every user-supplied URL.
- Companies page: Watched / Discovered / Ignored tabs, "Add company" (detect, confirm, watch), open and profile-matching job counts. CLI: `detect`, `add-company`.
- Discovery: links from other sources to an ATS board create (and, up to a cap, watch) the company and fetch its board in the same refresh, so the listing is verified on the employer's site.
- Staffing-agency flag from a bundled, editable list and wording heuristics.

### Added (M2: search)
- Search page with every FR-602 filter, a query language (OR, "phrases", -exclude, title:/company:/desc:, prefix*, grouping) that never errors, four sorts, pagination and shareable URLs.
- Result cards: posted badge with confidence mark and date source, "Early", salary (est. when predicted), verified badge, attribution links and "also on" sources, flags, Save / Dismiss with reason.
- Job detail page: sanitized description, every posting, timeline, company card, "Apply on company site".
- Role profiles from `role_profiles.yaml` (bundled starters until the wizard exists), applied as search filters.
- JSON API: `GET /api/jobs`, `GET /api/jobs/{id}`, `POST /api/jobs/{id}/state`.
- Demo mode: `employmentmaxxing demo` and a "Load sample data" button (329 made-up jobs from 10 sources).

### Added (M1: connectors and ingest)
- Connector framework (`connectors/base.py`, registry) with Greenhouse, Lever (global + EU host) and Ashby board connectors.
- Shared HTTP client: per-host concurrency <= 2 and spacing, 3 retries with 1/2/4 s backoff, Retry-After handling with per-source cooldowns, ETag/Last-Modified reuse, per-source call budgets, secret-free request logs.
- Normalization of titles, seniority, years required, locations (with metro aliases), employment type, salary (structured, parsed, predicted; annualized), dates and sanitized HTML.
- Dedupe (ATS URL, exact key, fuzzy with role-noun guard), canonical fields by source tier, earliest-credible posting date with the date-refreshed flag, idempotent ingest.
- `employmentmaxxing refresh [--source] [--company]`.

### Added (M0: skeleton)
- Python 3.12 project managed with uv (`pyproject.toml`, `uv.lock`); ruff, mypy --strict, pytest with pytest-socket network isolation.
- Data folder resolution (`--data-dir` > `EMPLOYMENTMAXXING_DATA_DIR` > platform default), `config.toml` settings, `.env` secrets, `EMPLOYMENTMAXXING_DB_URL` and `EMPLOYMENTMAXXING_CONTACT_EMAIL` overrides.
- SQLite schema for SPEC §7 (WAL mode, 5 s busy timeout, foreign keys) with Alembic migrations and an FTS5 search index kept in sync by triggers.
- JSON-lines logs in `<data_dir>/logs/` (5 MB x 5 rotation) with secret redaction.
- `employmentmaxxing serve` (127.0.0.1:8765 by default; refuses other addresses without `--i-understand-this-exposes-my-data`), `init`, `doctor` and `--version`.
- Status page and `GET /api/health`; strict CSP and security headers, Host-header (DNS-rebinding) guard, CSRF + Origin checks.
- Launchers: `scripts/start.bat`, `start.ps1`, `start.command`, `start.sh` (ask before installing uv; default No).
- CI workflow running the milestone gate on Ubuntu, Windows and macOS.
