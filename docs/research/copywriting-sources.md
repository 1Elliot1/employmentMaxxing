# Job sources for the copywriter: research shortlist

For ROADMAP item 3, "Writing and content boards for the copywriter: shortlist with the owner, then
add only those with a public feed or API and terms that allow it". Researched on **2026-12-11**.
Nothing has been built yet. The owner picks from this list, and each pick becomes its own
connector, built with `.claude/skills/add-source-connector`.

## What was checked, and how

- **Already built, so left out:** ProBlogger, We Work Remotely, Remotive, Himalayas, Jobicy,
  RemoteOK, Adzuna, USAJOBS and the company job-board (ATS) connectors (`connectors/registry.py`,
  `docs/SOURCES.md`).
- **Ruled out by the project's rules (CLAUDE.md, SPEC §11):** anything that needs a login,
  cookies, a session token, a paid membership or CAPTCHA handling, sits behind a bot wall, or has
  terms that forbid automated reading.
- **Each site was checked live on 2026-12-11** with the app's own `User-Agent`
  (`EmploymentMaxxing/0.1.0 (personal job search)`). For each site: the `User-agent: *` group of
  its `robots.txt`; its terms of service, searched for clauses about bots, scraping, crawling,
  feeds and copying; one fetch of the feed or API. Weekly volumes are counted from the feed's
  own dates on that day, so treat them as a snapshot.
- **"Terms allow it"** below means the terms contain no clause against automated reading, and
  `robots.txt` allows the URL. None of these sites gives written permission for a personal feed
  reader.

## Ranked shortlist

The finding in short: **one strong candidate (Superpath) has a public feed and nothing against
reading it.** The other boards with feeds carry few copywriting jobs or have terms that forbid
automated requests. Two of the best copywriting sources have no feed, so they are worth following
by email or by hand.

| # | Source | Feed or API | `robots.txt` and terms | Posted date | Copy/content jobs a week | Cost | US / remote | Recommendation |
|---|---|---|---|---|---|---|---|---|
| 1 | Superpath Jobs | RSS | Allowed; no terms page | Yes | ~35–45 | Free | Many US, 61 of 158 remote | **Build** |
| 2 | Content Writing Jobs | Newsletter (Substack RSS) | Substack terms forbid scraping | Issue date only | ~45 free, 100+ paid (its own figures) | Free 5 a day; from $5/month for all | Remote, US and abroad | Subscribe by email |
| 3 | Exit Five Jobs | None (job pages carry JSON-LD) | Allowed; copying limited to a personal copy | Yes (JSON-LD) | ~5 marketing, few writing | Free | Mostly US companies | Follow by hand |
| 4 | Authentic Jobs | RSS | Allowed | Yes | ~15 creative, almost no copy | Free | Mixed | Optional, low yield |
| 5 | Working Nomads | JSON API | Allowed | Yes | ~0 writing | Free | Remote only | Skip for now |
| 6 | Jobspresso | RSS (unfiltered only) | Filters blocked; personal-viewing licence | Yes | ~0 writing or marketing | Free | Remote only | Skip |
| 7 | BloggingPro Jobs | RSS | Terms forbid automated requests | Yes | ~1–2 | Free | Mostly remote freelance | Don't build |
| 8 | NoDesk (Marketing) | RSS | Terms forbid scraping and crawling | Yes | ~14 marketing, no copy | Free | Remote only | Don't build |

### 1. Superpath Jobs: build this one

- **URL:** <https://jobs.superpath.co/>. Feed: <https://jobs.superpath.co/api/rss.xml>, linked as
  "RSS feed" in the job board's own footer.
- **Roles:** content marketing, hand-picked. Feed categories in the 158 items on 2026-12-11:
  Writer 63, Content Leader 29, Storyteller 27, SEO & AEO 25, Audience Builder 7, Content
  Engineer 6. 140 of 158 titles contain "content", "writer", "copy" or "editor".
- **Feed or API:** RSS 2.0. Each item has `title` ("Role @ Company"), `link` (the employer's own
  posting), `guid`, `pubDate`, `category`, and a plain-text `description` that ends with
  `Location:`, `Type:` (145 full-time, 8 contract, 4 freelance) and, on 83 of 158, `Salary:`
  ("100000–200000 USD / Annual").
- **robots.txt and terms:** `jobs.superpath.co` says `Allow: /`. No terms of service were found
  on `superpath.co` or `jobs.superpath.co` (`/terms` and similar paths return 404; there is only a
  privacy statement). The feed is offered publicly for readers.
- **Posted date:** `pubDate` on every item. This is when Superpath added the job, not always the
  employer's own posting date.
- **Volume and freshness:** 158 items from 2026-11-13 to 2026-12-11, so the feed holds about four
  weeks. 30 were added in the last 7 days, 74 in the last 14, and 35–44 in each full week before.
- **Links:** most go straight to the employer's job board: Ashby 46, Greenhouse 36, Workable 19,
  Lever 8, Rippling 7, SmartRecruiters 4. Discovery can therefore suggest those companies for the
  watch list. A job the app already reads from a watched company's board is the same posting, so
  dedup should keep the company board's copy (tier 1) over this feed's.
- **Cost:** free to read. Employers pay to post, and Superpath curates the list.
- **US / remote:** 96 of 158 mention the United States (most often "Remote · United States", then
  New York and San Francisco on-site or hybrid). 61 are remote. There are UK and EU jobs too, so
  the usual location filter matters.
- **Recommendation:** build first. It is a small RSS connector like ProBlogger's, with richer
  fields (company in the title, type, location, salary).

### 2. Content Writing Jobs (newsletter): subscribe by email, don't build

- **URL:** <https://contentwritingjobs.com/> (from Best Writing, bestwriting.com). Feed:
  `https://contentwritingjobs.com/feed` (Substack).
- **Roles:** copywriters, content strategists, editors, technical, medical and proposal writers,
  reporters. Salaries are usually listed.
- **Feed or API:** each RSS item is one daily issue ("30 Content Writing Jobs (December 11,
  2026)") listing jobs in free text, so a connector would have to parse each issue, like Hacker
  News comments. No per-job feed.
- **robots.txt and terms:** `robots.txt` allows `/feed`. Substack's terms (substack.com/tos)
  forbid anyone who "crawls", "scrapes" or "spiders" any page or data of Substack, by manual or
  automated means. Pulling jobs out of the issues comes too close to that.
- **Posted date:** the issue's date only, not each job's posting date.
- **Volume and freshness:** one issue each weekday (20 issues from 2026-11-12 to 2026-12-11),
  21–35 jobs each. Free readers see 5 a day, and some days the whole list.
- **Cost:** free tier (5 a day; the newsletter says that's about 45 a week against 100+ paid);
  paid tier from $5 a month or $50 a year for the full list (prices on its page on 2026-12-11).
- **US / remote:** remote roles in the US, Canada, the UK, Europe, India and worldwide (from the
  issues' own summaries).
- **Recommendation:** the copywriter subscribes by email (free to start). It has the most
  copywriting-specific volume found, but don't connect it.

### 3. Exit Five Jobs: follow by hand

- **URL:** <https://jobs.exitfive.com/>. It's the job board of Exit Five, a B2B marketing
  community and newsletter, running on Niceboard.
- **Roles:** B2B marketing: demand generation, product and lifecycle marketing, events, brand,
  PR and communications, a few content marketing jobs (2 of the 20 open on 2026-12-11).
- **Feed or API:** none public. No RSS. The board's own `/api/jobs` endpoint is undocumented and
  rejected plain requests. Job pages carry schema.org `JobPosting` JSON-LD and are listed in
  `sitemap-jobs.xml`, so the existing JSON-LD reader could in principle read them page by page.
  That is page reading rather than a feed, so it doesn't meet item 3's bar.
- **robots.txt and terms:** `Allow: /`, `Disallow: /api/` (except `/api/jobs`), `Crawl-delay: 1`.
  The terms have no clause about bots, but allow only "a single copy made for personal use" of
  anything on the site.
- **Posted date:** `datePosted` and `validThrough` in each job's JSON-LD.
- **Volume and freshness:** 20 open jobs. Their `datePosted` values run from 2026-09-29 to
  2026-12-04, and 15 were posted from 2026-11-23 on, about 5 a week.
- **Cost:** free.
- **US / remote:** mostly US companies, plus a few roles abroad (EMEA, Greater China). Remote
  status wasn't checked per job.
- **Recommendation:** worth a weekly look, or the board's email alerts, for marketing and content
  roles. Don't build unless the owner accepts reading job pages.

### 4. Authentic Jobs: optional, low yield

- **URL:** <https://authenticjobs.com/>. Feed: <https://authenticjobs.com/job-feed.xml>, linked in
  the page head.
- **Roles:** "hand-reviewed design, development, and creative jobs". In the 49 items on
  2026-12-11, one was a copy role ("Associate Creative Director – Copy at Squarespace"); the rest
  were design and engineering.
- **Feed or API:** RSS 2.0 with `title` ("Role at Company"), `link`, `guid`, `pubDate`,
  `description`. No category or location fields.
- **robots.txt and terms:** `Allow: /`, except the admin and post-editing paths. The terms have
  no clause about automated access.
- **Posted date:** `pubDate`.
- **Volume and freshness:** 49 items, 25 of them dated 1–11 December 2026, about 15 a week in
  total. Fewer than 1 copy job a month.
- **Cost:** free. **US / remote:** mixed; location is only in the description text.
- **Recommendation:** add only if the copywriter wants brand and creative-agency roles next to
  design ones. Otherwise skip.

### 5. Working Nomads: skip for now

- **URL:** <https://www.workingnomads.com/>. API: <https://www.workingnomads.com/api/exposed_jobs/>,
  linked as "API" in the site footer.
- **Roles:** remote jobs in all fields. The site has copywriting, writing and marketing
  categories, but the API returned 39 jobs (2026-11-12 to 2026-12-10): Development 24,
  Administration 11, Education 2, Sales 1, Marketing 1, Writing 0.
- **Feed or API:** JSON list with `url`, `title`, `description` (HTML), `company_name`,
  `category_name`, `tags`, `location`, `pub_date`. No key, no filters.
- **robots.txt and terms:** `robots.txt` disallows nothing. The terms have no clause about bots
  or scraping.
- **Posted date:** `pub_date` (ISO with time zone).
- **Volume and freshness:** about 10 jobs a week in the API, almost none in writing.
- **Cost:** free (the site sells a premium job-seeker plan, which the API doesn't need).
- **US / remote:** remote only; `location` gives allowed regions ("USA, Canada, Ireland and UK
  ONLY").
- **Recommendation:** skip. Revisit only if the API starts carrying the site's writing category.

### 6. Jobspresso: skip

- **URL:** <https://jobspresso.co/remote-work/>. Feed: `https://jobspresso.co/feed/job_feed/`
  (WP Job Manager), with `job_listing` fields for company, category, type and location.
- **Roles:** remote jobs across fields. The 10 items in the feed on 2026-12-11 were sales,
  engineering, support and security, with no writing or marketing jobs.
- **robots.txt and terms:** `robots.txt` disallows every URL with a query string (`/*?`), so the
  feed can't be filtered by category (`?job_categories=`). Only the unfiltered 10 newest items are
  allowed. The terms license "personal, non-commercial transitory viewing" only.
- **Posted date:** `pubDate`. **Volume:** at least 10 a day overall, too few of them writing jobs
  to catch in a 10-item window. **Cost:** free. **US / remote:** remote only.
- **Recommendation:** skip.

### 7. BloggingPro Jobs: don't build

- **URL:** <https://www.bloggingpro.com/jobs/>. Feed: `https://www.bloggingpro.com/?feed=job_feed`
  (WP Job Manager, with a `job_type` field).
- **Roles:** freelance blog, SEO and content writing gigs, many at low per-word rates (the same
  kind of work ProBlogger, already built, carries).
- **robots.txt and terms:** `robots.txt` allows the feed. The terms grant a "personal,
  noncommercial" licence, but they also forbid using "software or automated agents or scripts … to
  generate automated searches, requests, or queries to the Site". A feed reader makes automated
  requests.
- **Posted date:** `pubDate`. **Volume:** 8 items from 2026-11-02 to 2026-12-11, about 1–2 a
  week. **Cost:** free. **US / remote:** mostly remote freelance, often worldwide.
- **Recommendation:** don't build. The terms forbid it, the volume is small, and ProBlogger
  already covers this kind of gig.

### 8. NoDesk (Marketing): don't build

- **URL:** <https://nodesk.co/remote-jobs/marketing/>. Feed:
  `https://nodesk.co/remote-jobs/marketing/index.xml` (there's one feed per category; there is no
  writing category).
- **Roles:** product marketing, demand generation, paid media, community. Mostly larger tech
  companies (Qualtrics, GitLab, Stripe, LastPass) whose own job boards the app can already watch.
- **robots.txt and terms:** `robots.txt` allows everything. The terms forbid using any means "to
  'mirror', 'frame', 'scrape', 'crawl' or 'spider' any web pages or other services" on the site,
  and any commercial use.
- **Posted date:** `pubDate`. **Volume:** 10 items from 2026-12-07 to 2026-12-12, about 14 a week.
  **Cost:** free. **US / remote:** remote only.
- **Recommendation:** don't build. The terms say no, and few of its jobs are copywriting.

## Ruled out

| Source | Why |
|---|---|
| Mediabistro (mediabistro.com/jobs) | Terms §10.2: no "bots, scrapers, spiders, or automated systems to extract data" without written permission. No feed. |
| JournalismJobs.com | No feed found. Terms forbid copying or displaying any of its content without written permission. |
| PRSA Jobcenter (jobs.prsa.org) | `robots.txt` disallows its XML feeds (`/xml_feed/`, `/xml-feed/`) and search pages. |
| AMA Career Center (jobs.ama.org) | No feed found, only email job alerts. `Crawl-delay: 3600`. |
| HigherEdJobs (communications and marketing jobs at universities) | Imperva/Incapsula bot wall: even `robots.txt` returns a JavaScript challenge. |
| Remote.co | Gave no response to automated requests (timed out twice). |
| Dynamite Jobs | Its RSS feed is the blog, not jobs. Job search runs through `/api/`, which `robots.txt` disallows. |
| The Muse | The public API (`/api/public/jobs`) now returns 404, confirming the "verify first" note in `docs/SOURCES.md`. |
| Reddit (r/forhire, r/HireaWriter, r/copywriting) | `robots.txt` is `Disallow: /` for all bots. The official API needs an account and app registration. |
| Craigslist writing gigs | Terms: "You agree not to copy/collect CL content via robots, spiders, scripts, scrapers, crawlers". |
| Idealist (nonprofit communications jobs) | No public jobs API. Its API covers volunteering only, by separate agreement. |
| Working in Content | No feed. Jobs load in the browser after the page loads (the page itself says "0 Content Jobs"). |
| Remote Writing Jobs, Freelance Writing Jobs (UK) | Substack newsletters: same Substack terms as #2. Remote Writing Jobs sent 3 issues in the last 30 days; the other is UK-focused. |
| FreelanceWriting.com ("Morning Coffee" job list) | No job feed; `/feed/` redirects to the home page. |
| UX Writing Hub job board, Krop, Communication Arts jobs | Gone: 404, or redirected to the home page. |
| Contena, Writers Work, Peak Freelance, FlexJobs, Freelance Writers Den | Paid memberships behind a login (known from the guides that list them; not fetched). |
| LinkedIn, Indeed | Only through the opt-in scraper plugin (SPEC §11), as now. |

## Copywriting jobs the app can already reach

- **Agency and brand job boards.** Many agencies post on systems the app already reads, so adding
  them to the watch list (Companies → bulk add) needs no new connector. A web search on
  2026-12-11 for copywriter and art director jobs turned up Critical Mass and DEPT jobs on
  Greenhouse, for example. Superpath's
  links (#1) would add companies through discovery as well.
- **Hacker News "Who is hiring?"** (the other half of item 3) also carries some marketing and
  content jobs at startups.
- **Built remote sources with copywriting filters:** Jobicy (`copywriting` industry), Remotive
  (`writing`), We Work Remotely (Sales & Marketing, All Other), Himalayas, RemoteOK and
  ProBlogger.

## Next step

The owner picks. If Superpath is chosen, add its entry to `docs/SOURCES.md` (Tier 3: RSS feeds)
and build it with `add-source-connector`, recording fixtures with `record-test-fixture`.
(Done 2026-12-17: the owner chose Superpath, built in PR #27, D-099.) Separately,
`docs/SOURCES.md` can mark The Muse as unavailable.
