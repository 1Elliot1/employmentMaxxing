# EmploymentMaxxing

A free, private job-search app that runs on your own computer. It pulls openings from company career sites (Greenhouse, Lever, Ashby, Workday, Oracle, BambooHR, Teamtailor, Jobvite and others), free job APIs and job-board feeds (and, if you switch it on, LinkedIn and Indeed). It sorts them by **when they were really posted** and **how likely they are to be real and still open**, and it tracks your applications. Nothing you do leaves your computer, and it never applies for jobs on your behalf.

## Quick start

**What's a terminal? You don't need one.** Everything below is double-clicking.

1. **Get the files.** Download this project as a ZIP (on GitHub: the green **Code** button, then **Download ZIP**) and unzip it somewhere you'll find again, such as your Documents folder.
2. **Start it.** Open the unzipped folder, then the `scripts` folder:
   - **Windows:** double-click `start.bat`. If Windows says it protected your PC, choose **More info**, then **Run anyway**.
   - **Mac:** double-click `start.command`. The first time, macOS may refuse because the file comes from the internet:
     - **macOS 15 (Sequoia) or later:** in the message, click **Done** (not Move to Trash). Open **System Settings > Privacy & Security**, scroll to the bottom, click **Open Anyway** next to `start.command`, then **Open**.
     - **macOS 14 or earlier:** right-click (or Control-click) the file, choose **Open**, then **Open** again.
     - **If that doesn't work:** open **Terminal** (in Applications > Utilities), type `bash` and a space, drag `start.command` into the window, and press Enter.
   - **Linux:** run `scripts/start.sh` (from your file manager's "Run" option or a terminal).
3. **The first time only,** a window asks whether to install **uv**, a free tool that sets up Python and everything EmploymentMaxxing needs. Type `y` and press Enter. It takes a few minutes. If the window then says to run the launcher again, close it and double-click the launcher once more.
4. **Your browser opens** at `http://127.0.0.1:8765`. The setup wizard asks what kind of jobs you want, where, and which job sources to use. To look around first, press **Load sample data** on the Search page: it's made up and stays on your computer.
5. **Keep the launcher window open** while you use EmploymentMaxxing (it refreshes jobs in the background while it runs). To stop it, close that window. Next time, double-click the launcher again.
6. **To update to a newer version** (to get a fix, for example): close the launcher window, download the ZIP again, unzip it, and use the new folder's launcher from now on (you can delete the old folder). Your jobs, tracker, settings and keys are kept: they live in your data folder (see "Backups" below), not in the project folder, and the new version backs them up before it changes anything. On a Mac the new copy needs the one-time **Open Anyway** step again.

### From a terminal
If you're comfortable with commands, this does the same as the launchers:

1. Install **uv** (it brings its own Python 3.12):
   - Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
   - Mac or Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`

   Then open a new terminal so `uv` is on your PATH ([other ways to install](https://docs.astral.sh/uv/getting-started/installation/)).
2. Get the code and start it:
   ```bash
   git clone https://github.com/1Elliot1/employmentMaxxing.git
   cd employmentMaxxing
   uv run employmentmaxxing serve --open
   ```
   The first run installs everything into `.venv` (a few minutes), creates your data folder and opens `http://127.0.0.1:8765`. Stop it with Ctrl+C.
3. **Update** later with `git pull`, then start it the same way (`uv run` installs anything new). Your jobs and settings live in the data folder, not in the code folder, so updating never touches them; the first start after an update backs up the database before upgrading it, and puts it back if the upgrade fails.

Useful extras: `uv run employmentmaxxing serve --port 8766` (another port), `uv run employmentmaxxing doctor` (health check: it also tests that each job source answers, and shows where your data folder is), `uv run employmentmaxxing --help` (every command).

## Using it

- **Today:** the home page. Your daily goal (applications sent today, the last seven days and your streak), saved searches with new jobs to triage, follow-ups due, and interviews in the next two weeks. Set the goal in Settings; 0 turns it off.
- **Search:** filter by when a job was really posted, remote or location, pay, and the Real Job Score. Save the searches you come back to; **Triage** then goes through their new jobs one at a time (keys: j next, k back, s save, d dismiss, o open, a applied).
- **Tracker:** every job you save or mark applied, on a board you can drag cards across (or use each card's "Move to" menu). It reminds you to follow up and suggests marking applications as ghosted after three quiet weeks. Import your old spreadsheet from **Import CSV**. **Resumes and cover letters** keeps the versions you send (up to 5 MB each), so each application can say which one it used and open it.
- **Insights:** which sources, ways of applying and kinds of postings actually get replies, and the usual pay for each of your role profiles by city (job pages say when one pays below or above it).
- **Companies:** type a company's website (`acme.com`) to watch its own job board: the app follows the site's "Careers" link to it. A careers page or job board address works too, and "Add several companies at once" takes a whole list, one per line. Jobs found there are marked "confirmed on the company's site". After a few weeks it also says how long a company's jobs usually stay open. If a company shows up under a short code instead of its name (some boards, like Oracle and Workday, don't give one), use **Rename** on its row; tick "Also use it for jobs already found and in your Tracker" to change the jobs you already have too.
- **People you know:** on the Companies page, "Know someone here?" (or "People you know" at the top) keeps a list of friends, recruiters and hiring managers at each company, with where each referral stands (asked, agreed, referred). Job pages and the Tracker drawer remind you when you know someone there. Kept on this computer only.
- **Settings:** time zone, reminder timing, the daily goal, appearance (the black-and-red terminal look, Neon Noir, Synthwave, or light for bright rooms), the daily email, backups, export, and "Delete all data".

### The Real Job Score (0 to 100)

Each job gets a score for how likely it is to be real, recent and still open, with every reason listed on the job's page. **Strong (75+)**: recent, confirmed on the employer's own site, transparent. Apply soon. **Good (55 to 74)**: probably real. **Caution (35 to 54)**: old, unconfirmed or carrying red flags; check before spending time. **Likely stale or ghost (under 35)**: contradicted by the employer's own board, very old, or a listing that says it isn't a current vacancy. Points come from how fresh the posting really is (boards often "refresh" dates; EmploymentMaxxing remembers when it first saw a job), whether it's on the employer's own board, whether pay is listed, reposts, and a few more signals described in `docs/SCORING.md`.

### Free API keys (optional, more jobs)

Two good sources need a free key. Enter them in the setup wizard (Setup, step 3).
- **Adzuna:** sign up at <https://developer.adzuna.com/signup>; you get an "app id" and an "app key".
- **USAJOBS** (US federal jobs): request a key at <https://developer.usajobs.gov/apirequest/>. USAJOBS also needs a contact email, which you can enter in the wizard.

Keys are stored only in the `.env` file in your data folder, never shown again, never logged, and never included in backups or exports.

### Backups and moving to another computer

EmploymentMaxxing backs up your jobs, tracker and settings by itself: once a day while it's open, and before an update changes your data. An update works on a copy, so one that fails or is cut off changes nothing. Backups go into the `backups` folder inside your data folder (keys aren't included), about 25 MB each for a few thousand jobs; it keeps the newest 7 daily backups, 5 from before updates and 10 of the others.

**Settings > Back up now** makes one whenever you like; **Restore** puts one back, with its settings (your current state is backed up first, and a damaged backup changes nothing). To keep copies off this computer's disk, set **Also copy every backup to this folder** to a folder in OneDrive or on a USB drive; your copies go into a subfolder there. If the data folder is ever lost, copy a backup zip into the new data folder's `backups` folder and restore it from Settings. To share a watchlist, use **Export my setup** and import it on the other computer. Your data folder is shown on the Settings page:
- Windows: `%LOCALAPPDATA%\employmentmaxxing`
- Mac: `~/Library/Application Support/employmentmaxxing`
- Linux: `~/.local/share/employmentmaxxing`

**If the app says its database is damaged:** nothing was deleted. The launcher's window offers to put the newest good backup back: type `y` and press Enter. The damaged files are kept in a folder named `damaged-…` in your data folder. You can also do it from a terminal in the project folder, with the app closed: `uv run employmentmaxxing restore` (add `--list` to see every backup, or a backup's name to choose one).

## Daily email (optional)
EmploymentMaxxing can email you once a day: new jobs scoring 55 or more from saved searches with **Email me** turned on, plus follow-ups that are due. It sends through your own email account, and only while the app is running (or when you run `employmentmaxxing digest --send` from a scheduled task). Nothing is sent on days with nothing new.

1. Get an **app password** from your email provider. This is a separate password just for this app, not your normal one.
   - **Gmail:** turn on 2-Step Verification for your Google account, then create an app password at <https://myaccount.google.com/apppasswords>. Server `smtp.gmail.com`, port `587`.
   - **Outlook.com / Hotmail:** server `smtp-mail.outlook.com`, port `587`, with an app password from your Microsoft account's security settings. Microsoft has been phasing out passwords for mail apps; if the server refuses the login, use Gmail or another provider.
2. Put the app password in the `.env` file in your EmploymentMaxxing data folder (the Status page shows where that is), on its own line: `SMTP_PASSWORD=your-app-password`. It's only ever read from there, and it never appears in logs.
3. In `config.toml` in the same folder, set:
   ```toml
   digest_enabled = true
   digest_time = "08:00"          # your local time
   smtp_host = "smtp.gmail.com"
   smtp_port = 587
   smtp_username = "you@gmail.com"
   smtp_from = "you@gmail.com"
   digest_to = "you@gmail.com"
   ```
4. Restart EmploymentMaxxing. (You can also fill in steps 2 and 3 on the Settings page, without a restart.) Check it with `employmentmaxxing digest` (shows what would be sent) and `employmentmaxxing digest --send`.

**Alerts for the best jobs:** tick "Email Strong matches right away" in Settings and new jobs scoring 75 or more, from searches with **Email me** on, are emailed as soon as a refresh has found them. That's at most 3 emails a day (you can change it), and each job is sent once. The app refreshes every 6 hours; a lower "Refresh sources every (hours)" in Settings means faster alerts. In `config.toml` these are `alerts_enabled` and `alerts_per_day`.

## Claude board finder (optional, paid)
Some companies' sites don't show which job board they use, so adding the company finds nothing. The board finder asks Claude to read that company's pages, follow its "open positions" links and check likely job boards for you. It's offered when the check finds no board, when the careers page refuses the check or can't be reached, and when the page links a board that no longer exists. It's off unless you turn it on, runs only when you click **Ask Claude to look for the board** for one company, and nothing is added until you click **Watch**. A board with no open jobs is shown as such, since it's often one the company stopped using.

It's billed to your own Anthropic account, which is separate from any Claude.ai plan:
1. Create an account at <https://platform.claude.com>, buy a small amount of prepaid credit (for example $5) under Billing, and leave automatic top-up off. That amount is then the most it can ever cost.
2. Create an API key there (API keys) and copy it.
3. In EmploymentMaxxing, open **Settings > Claude board finder**, paste the key, tick **Offer "Ask Claude"…**, and choose the limits: per company (default $0.50) and per month (default $2.00). A search stops before any step that could pass either limit. Settings shows what it has spent this month.

Expect about 4 to 5 cents a company with Claude Opus 5.5 (at most 13 cents in two runs on real careers pages); Sonnet 5.5 costs about half as much and Haiku 5.5 much less. Only the careers pages Claude opens are sent to Anthropic, never anything about you, your jobs or your tracker. The key is stored in `.env` like the other keys and never logged. From a terminal, `uv run employmentmaxxing find-board <careers page address>` tries it on one or more pages without saving anything and prints what each search cost. How it's kept safe: `docs/BOARD_FINDER.md`.

## LinkedIn and Indeed (optional scraper plugin)
Off unless you install it and turn it on. It reads public, logged-out listings from LinkedIn, Indeed, ZipRecruiter, Glassdoor and Google Jobs. Those sites don't allow automated access and may block your IP address for a while, so the plugin is deliberately slow and small: at most 50 results per search and 200 per site per day, each site at most once every 6 hours, a 24-hour pause after any block, and never any accounts, passwords, cookies or proxies. Its main use is finding jobs whose employer board EmploymentMaxxing can then check directly.

To install it: close EmploymentMaxxing, run `uv sync --extra scrapers` in this folder, start it again, and turn it on from the Sources page (it asks you to confirm you've read its notice first).

## Troubleshooting

- **"Port 8765 is already in use":** another program uses that port. Close it, or start EmploymentMaxxing on another port from a terminal: `uv run employmentmaxxing serve --port 8766 --open`. If EmploymentMaxxing itself is already running, the launcher just opens your browser.
- **Windows "protected your PC" or antivirus warnings** about `start.bat` or `start.ps1`: they're plain text scripts you can open in Notepad to read. Choose **More info > Run anyway**, or allow them in your antivirus.
- **Mac says `start.command` "Not Opened", "could not verify" it or that it's "from an unidentified developer"**: see step 2 of Quick start (Privacy & Security > Open Anyway on macOS 15 and later; right-click > Open on earlier versions).
- **Mac says `start.command` "could not be executed because you do not have appropriate access privileges"**: that copy was downloaded before 2026-12-16, when the file wasn't marked as a program. Download the ZIP again, or open Terminal, type `bash` and a space, drag `start.command` into the window, and press Enter.
- **Nothing new shows up:** check **Sources**: a red source shows its error; "Run now" tries again. Make sure at least one source is turned on.
- **Something else:** run `uv run employmentmaxxing doctor` in the project folder for a health check, and look at the newest file in the `logs` folder inside your data folder.

## Known limitations

- **LinkedIn, Indeed and the other scraper sites** are opt-in, slow on purpose (at most 200 results per site per day), can be blocked by those sites for a while, and give only approximate posting dates.
- **Workday turns programs away much of the time.** It checks that a visitor is a web browser, and EmploymentMaxxing doesn't try to get round that. It keeps the jobs it was given, stops at the first refusal and tries again a day later, so expect only some of a Workday company's jobs, and on some days none. **Companies** says when that happened, and "open board" there shows them all.
- **Workday**, **Oracle Recruiting Cloud**, **BambooHR**, **Teamtailor** and **Jobvite** boards use undocumented endpoints that the vendors may change at any time; when they do, those boards fail with a clear error on the Sources page until the connector is updated.
- **Posting dates from job boards and feeds** are approximate; only employer systems (and USAJOBS) give exact dates. EmploymentMaxxing shows which is which.
- **The Claude board finder** can suggest a board that belongs to a different company with a similar name, especially one it guessed from the name (it says so). Check the board's name before you click Watch.
- **Adding a company by its website doesn't always work.** On 71 real companies it found the job board for 27 from the website alone and 31 from the careers page. Many sites build their pages with scripts or turn programs away. Then paste the address of the job board itself (often behind "View all jobs"), or use the board finder.
- **A company's own careers page** (one without a supported job board) is read one job at a time, so at most 50 of its jobs are followed.
- **A careers page can link another company's board.** When the board's name doesn't look like the company's, the check says so; it can't catch a wrong board with a similar name.
- **The daily email and alerts** are sent only while the app is running (or from a scheduled task with `employmentmaxxing digest --send` and `employmentmaxxing refresh --alert`).
- **One person per copy.** It runs on your computer for you; there are no accounts and no sync between computers (export and import your setup instead).

## Adding a connector

A job source is one Python file in `src/employmentmaxxing/connectors/` (ATS boards in `ats/`, keyword APIs in `api/`, feeds in `feeds/`) plus one line in `connectors/registry.py`. It declares its politeness policy (rate limits, budgets, attribution), fetches raw items, and maps them to a `NormalizedPosting`. Recorded, anonymized responses go in `tests/fixtures/<source>/`, with contract tests next to the others in `tests/integration/connectors/`. The step-by-step guide is `.claude/skills/add-source-connector/SKILL.md`, and `docs/SOURCES.md` documents every source's endpoints, fields and terms.

## For developers
```bash
uv sync                                    # install (add --extra scrapers for the JobSpy plugin)
uv run employmentmaxxing doctor            # environment self-check
uv run employmentmaxxing serve --open      # http://127.0.0.1:8765
uv run employmentmaxxing demo              # load offline sample data
uv run pytest                              # tests (no network)
uv run pytest -m e2e                       # browser tests (run `uv run playwright install chromium` once)
uv run pytest -m perf                      # performance budgets on 50,000 synthetic jobs
uv run python .claude/skills/milestone-gate/scripts/run_gate.py --milestone 8
```
Commands: `serve`, `init`, `demo`, `refresh`, `detect`, `add-company` (one or more links, or `--file list.txt`), `rescore`, `digest`, `backup`, `export {jobs,applications,setup}`, `import {applications,setup}`, `doctor`. A `Dockerfile` is included for running it in a container (see the comments in it).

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
| `docs/ROADMAP.md` | What's planned next (phase 2), in order |
| `src/employmentmaxxing/web/static/vendor/` | Bundled third-party files: HTMX (BSD Zero Clause) and the IBM Plex Mono font (SIL Open Font License 1.1); versions, sources and checksums in `VERSIONS.txt` |
