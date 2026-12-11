# Known problems

Bugs and rough edges found while using the app, kept here so they can be fixed in batches ("patch
rounds") instead of interrupting roadmap work. Pick any open item, fix it on a branch with its test,
then move it to **Fixed** with the PR number.

**Kind:** *bug* = something is wrong or untrue; *UX* = it works but is confusing or awkward.
**Size:** S = under an hour or so; M = a few hours.

## Open

Found 2026-12-11 by clicking through a fresh install (Setup, then sample data, then one real refresh)
at desktop and phone width.

### Bugs

- **P-018 · bug · M · `doctor` doesn't test that sources are reachable.** SPEC §6.12 asks `doctor` to
  check that each enabled source answers (skipped offline). It reports "not tested" and points to the
  Sources page, which shows each source's last run. A real check must not spend API budgets (Adzuna
  allows 15 calls a day), so it should only open a connection to each source's host. See D-085.

### UX

- **P-005 · UX · S–M · Search on a phone starts with four screens of filters.** At 375 px wide the
  filter panel is open by default, so the first result starts about 3,400 px down. Collapse the
  filters by default on narrow screens (or show results first).
- **P-006 · UX · S · Search's empty state repeats itself and points at the terminal.** Heading "No
  jobs yet" is followed by "No jobs yet. …", and the last line says "(or run employmentmaxxing
  refresh)" and "turn on job sources" right after Setup turned them on. Point to the Refresh button
  instead.
- **P-007 · UX · S · The welcome message says to press "Refresh now", but the first refresh starts
  by itself** within a minute of finishing Setup (the scheduler treats "never refreshed" as due).
  Say that it's starting.
- **P-008 · UX · S · Saved searches sends people to the README for the daily email.** "To turn it
  on, follow 'Daily email' in the README", but Settings has the whole email form. Link to Settings
  (the README only for app passwords).
- **P-009 · UX · S · Role profiles aren't in the main navigation.** Profiles drive every search,
  but the page is reached only from Settings, the Sources page or Setup's "on the Profiles page".
  Add a link (nav, or next to Search's profile filter).
- **P-010 · UX · S · Profiles list shows raw setting values,** e.g. "Remote: onsite ok" instead of
  Setup's wording "Remote, hybrid or on-site in my locations".
- **P-011 · UX · S–M · The dismiss-reason dropdown is unlabelled on screen and breaks the action
  row.** "No reason" sits between Save and Dismiss with only a screen-reader label; in Triage the
  Dismiss button wraps under it. Group reason + Dismiss visibly, or ask for the reason after
  Dismiss.
- **P-012 · UX · S · Setup's six steps are styled two ways.** Steps 1, 3 and 4 (`fieldset.checks`)
  have no box; steps 2, 5 and 6 do.
- **P-013 · UX · S–M · Today and Triage count different things.** Today showed "6 new" for the
  saved search; its Triage button opened "Job 1 of 27". Show both numbers ("27 to triage, 6 new") or
  start Triage at the new ones.
- **P-014 · UX · S · Add-company error for a non-address is technical.** Typing "hello" gives
  "Couldn't open that address: couldn't look up hello." after a DNS lookup. Check it looks like a web
  address first and say "Paste the full link, like https://acme.com/careers".
- **P-015 · UX · S · Company job boards say "Not run yet" with nothing to run.** On Sources, each
  company-board system shows "Not run yet" and a "Run now" button even with no watched companies.
  Say "No watched companies yet" and link to Companies.
- **P-016 · UX · S · Remotive's daily limit isn't explained.** One refresh with two profiles used 3
  of Remotive's 4 calls a day ("Calls left 1 of 4 today"), so later refreshes that day can't run all
  its checks. Show on the card when a source was skipped for its limit, so it doesn't look broken.
- **P-017 · UX · S · Raw note for a bad sort value.** A hand-edited link like `?sort=match` shows
  "Ignored sort='match'." Low priority: normal use can't produce it.

### Checked and fine (2026-12-11)

Setup validation (the error is shown at the top and gets focus), Triage keyboard shortcuts, 404
pages, no browser-console or server errors, a real refresh of 7 sources (about 1,500 jobs in 45 s),
search relevance for the copywriting and security profiles, the Tracker board on a phone (it scrolls
sideways inside the board; the page doesn't), Insights, Settings and Backups. Duplicate jobs across
sources merge (FR-407): 10 real jobs were merged across aggregators (for example Vercel's Detection
& Response role from We Work Remotely, Jobicy and Himalayas), and no missed duplicates were found by
company name and title.

## Fixed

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
