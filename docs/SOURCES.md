# EmploymentMaxxing: Source Connector Reference

Research snapshot: **2026-12-09**. Public endpoints change. Rows marked **(verify)** are believed to be correct but must be confirmed against a live response when the fixture is first recorded (use the `record-test-fixture` skill). If a live response disagrees with this file, the live response wins. Update this file and add a `docs/DECISIONS.md` entry.

General rules for every connector:
- Use only public, unauthenticated read endpoints, or endpoints the user has a free key for.
- Store `raw` (truncated at 256 KB) so field mappings can be re-derived without refetching.
- Follow the per-host limits in SPEC NFR-POL-1/2 and the per-source limits below.
- Attribute the source on every card and detail page (source name plus a link to the original listing).
- Each connector ships with ≥ 2 recorded fixtures (a normal page and an edge case) plus contract tests (see ACCEPTANCE §3.2).

---

## Tier 1: Company ATS boards (MUST unless noted)

### Greenhouse: Job Board API
- **List:** `GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true`
- **Single:** `GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{job_id}`
- **Auth:** none for GET. (Only the application POST endpoint needs a key. EmploymentMaxxing never posts.)
- **Pagination:** none. The whole board comes back in one response (`meta.total`).
- **Key fields:** `id`, `title`, `absolute_url`, `location.name`, `updated_at`, `first_published` (confirmed 2026-12-09), `content` (HTML, **entity-escaped**: unescape, then sanitize), `departments[]`, `offices[]`, `metadata`, `requisition_id`, `internal_job_id`, `company_name`, `application_deadline`. Observed 2026-12-09: `updated_at` was the same board-wide timestamp on every job; `absolute_url` can point at the employer's own careers site with a `?gh_jid=<id>` parameter; `metadata` may carry a "Workplace Type" field (Remote/Hybrid/On-site), used as the remote hint.
- **Dates:** `first_published` → `exact`. If it's missing, use `updated_at` → `approx` (it changes on edits, so it is **not** a first-posted date).
- **Salary:** usually only in the content text → parse (FR-405). Structured pay ranges may be available on the single-job endpoint with a pay-transparency flag (verify; COULD).
- **Slug detection:** `boards.greenhouse.io/{token}`, `job-boards.greenhouse.io/{token}`, `boards.greenhouse.io/embed/job_board?for={token}`, `boards-api.greenhouse.io/v1/boards/{token}`; also iframes/scripts on company careers pages that reference those hosts.
- **Closed detection:** job absent from a successful board fetch (SPEC FR-501). Unknown token → HTTP 404 → mark the company `last_check_status=not_found` and don't retry for 7 days.
- Ref: <https://developers.greenhouse.io/job-board.html>

### Lever: Postings API
- **List:** `GET https://api.lever.co/v0/postings/{site}?mode=json`. If that returns 404, **retry on** `https://api.eu.lever.co/v0/postings/{site}?mode=json` and remember the region in `company.ats_meta.region`.
- **Auth:** none. Returns the whole board as a bare JSON array (`skip`/`limit` exist for very large boards; verify).
- **Key fields:** `id`, `text` (title), `categories.{location, team, department, commitment, allLocations}`, `workplaceType` (confirmed 2026-12-09: `remote`, `hybrid`, `onsite`, `unspecified`), `country` (ISO code), `createdAt` (epoch **ms**), `hostedUrl`, `applyUrl`, `descriptionPlain`, `description` (HTML), `lists[]`, `additional`, `salaryRange.{min,max,currency,interval}` (when present; verify).
- **Dates:** `createdAt` → `exact`.
- **Slug detection:** `jobs.lever.co/{site}`, `jobs.eu.lever.co/{site}`, `api.lever.co/v0/postings/{site}`.
- Ref: <https://github.com/lever/postings-api>

### Ashby: Public Job Posting API
- **List:** `GET https://api.ashbyhq.com/posting-api/job-board/{board_name}?includeCompensation=true`
- **Auth:** none. Whole board in one response.
- **Key fields (confirmed 2026-12-09):** `jobs[].{id, title, department, team, employmentType, location, secondaryLocations[].{location, address}, isRemote, workplaceType, publishedAt, jobUrl, applyUrl, descriptionHtml, descriptionPlain, isListed, compensation, address, shouldDisplayCompensationOnJobPostings}`. `employmentType` values look like `FullTime`; `workplaceType` like `Hybrid`/`Remote`. `isRemote` can be true on a Hybrid job, so location text decides. Salary sits in `compensation.summaryComponents[]` and `compensationTiers[].components[]` with `compensationType: "Salary"`, `interval: "1 YEAR"`, `currencyCode`, `minValue`, `maxValue`.
- **Filter:** keep only `isListed == true`.
- **Dates:** `publishedAt` → `exact`.
- **Salary:** `compensation` (structured) when the employer exposes it.
- **Slug detection:** `jobs.ashbyhq.com/{board_name}` (also `/embed`), `api.ashbyhq.com/posting-api/job-board/{board_name}`.
- **Company name:** not in the API. Checking a board fetches `GET https://jobs.ashbyhq.com/{board_name}` once and reads `organization.name` from the page's `window.__appData` JSON, else the `<title>` without " Jobs" (confirmed 2026-12-16; fixture `ashby/board_page`, synthetic). Read as data, never run; a failure only loses the name (D-096).
- Ref: <https://developers.ashbyhq.com/docs/public-job-posting-api>

### SmartRecruiters: Posting API
- **List:** `GET https://api.smartrecruiters.com/v1/companies/{company_id}/postings?limit=100&offset={n}` (paged with `offset`, `limit`, `totalFound`; supports `q`, `country`, `city`, `department` filters).
- **Detail:** `GET https://api.smartrecruiters.com/v1/companies/{company_id}/postings/{posting_id}` → `jobAd.sections.{companyDescription, jobDescription, qualifications, additionalInformation}`, `postingUrl`, `applyUrl`.
- **Key list fields:** `id`, `name` (title), `refNumber`, `releasedDate`, `location.{city, region, country, remote, hybrid, fullLocation}` (confirmed 2026-12-09), `typeOfEmployment.label`, `experienceLevel.label`, `department`, `function`.
- **Dates:** `releasedDate` → `exact`.
- **Observed 2026-12-09:** an unknown company id returns HTTP 200 with `totalFound: 0` (not 404). The detail document has `postingUrl`, `applyUrl` and a `creator` (a recruiter's name: strip it from fixtures).
- **Checking an empty board (observed 2026-12-17, D-097):** `GET https://careers.smartrecruiters.com/{company_id}` (not followed) answers 302 to `https://jobs.smartrecruiters.com` for an id no company has, and 200 with the title "Careers at <Name>" for a real one (any letter case; the API ignores case too). Some big employers redirect it to their own careers site, which also means the company exists. Asked only when the list is empty.
- **Cost control:** list endpoint first, then fetch detail **only** for postings that match at least one enabled profile's title rules (or that are saved), to avoid an N+1 storm on big boards.
- **Slug detection:** `jobs.smartrecruiters.com/{company_id}`, `careers.smartrecruiters.com/{company_id}`. Company IDs are case-sensitive.
- Ref: <https://developers.smartrecruiters.com/docs/posting-api>

### Workable: public widget API (SHOULD)
- **List:** `GET https://www.workable.com/api/accounts/{slug}?details=true`. It may redirect to `https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true`; both return the same payload. Follow the redirect only to `apply.workable.com`.
- **Key fields (confirmed 2026-12-09):** `name`, `jobs[].{title, shortcode, code, employment_type, telecommuting, department, url, shortlink, application_url, published_on, created_at, city, state, country, locations[], description}`.
- **Dates:** `published_on` → `exact`. Otherwise `created_at` → `approx`.
- **Observed 2026-12-09:** the www endpoint always answers 302 to `apply.workable.com/api/v1/widget/accounts/{slug}?details=true`. Job URLs are `apply.workable.com/j/{shortcode}` with no account in the path, so the shortcode alone is the job id. Hitting several accounts quickly gets non-JSON (rate-limit) answers.
- **Slug detection:** `apply.workable.com/{slug}`, `{slug}.workable.com`.
- Ref: <https://help.workable.com/hc/en-us/articles/115012771647>

### Workday: CXS JSON endpoint (undocumented, MUST)
- **List:** `POST https://{tenant}.{wd_host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs` with JSON body `{"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "<keywords>"}`. Page with `offset`; `total` comes back on the first page. Keep `limit` at 20 (verify the max).
- **Detail:** `GET https://{tenant}.{wd_host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{externalPath}` → `jobPostingInfo.{title, jobDescription (HTML), location, timeType, jobReqId, postedOn, startDate, ...}` (verify).
- **List fields (confirmed 2026-12-09):** `total`, `jobPostings[].{title, externalPath, locationsText, postedOn, bulletFields}`, `facets`. `locationsText` is country-first ("US, CA, Santa Clara") or "N Locations". Two quick requests for details got a 429 HTML page with no `Retry-After`: the bot check described under Politeness.
- **Dates:** `postedOn` is relative text. Parse it per SPEC FR-408 ("Posted Today", "Posted Yesterday", "Posted N Days Ago", "Posted 30+ Days Ago" → lower bound 31 d). Always `approx` / `lower_bound`. Workday has no structured salary field; parse the description.
- **Big tenants (thousands of jobs):** **always pass `searchText`** built from the enabled profiles' top title terms (one request series per term, merged and deduped by `externalPath`), and cap pages per run (default 10). Fetch detail only for title-matching jobs.
- **Politeness:** treat it as undocumented: 1 request/second per host, one company at a time. On 2026-12-23 many requests were refused with a bot check (429, `cf-mitigated: challenge`), whatever the pace, also the one for the `siteMap.xml` that `robots.txt` names (P-177). Don't try to get round it: the app stops at the first refusal, keeps what it has and asks again 24 hours later (D-121).
- **URL parsing:** `https://{tenant}.{wd_host}.myworkdayjobs.com/[{locale}/]{site}[/job/...]` (`wd_host` like `wd1`, `wd5`, `wd12`); also `https://{wd_host}.myworkdaysite.com/recruiting/{tenant}/{site}`. Store `{tenant, wd_host, site}` in `ats_meta`.

### Oracle Recruiting Cloud: Candidate Experience REST (undocumented, added after M8)
- **Board page:** `https://{pod}.fa[.{dc}].oraclecloud.com/hcmUI/CandidateExperience/{lang}/sites/{site}/jobs` (e.g. `site` = `CX_1001`). The page is a script app; its jobs come from the REST resources below, which need no sign-in.
- **List:** `GET https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},limit=25,offset={n},sortBy=POSTING_DATES_DESC[,keyword="{term}"]`. Response: `items[0].{TotalJobsCount, requisitionList[]}`; each requisition has `Id`, `Title`, `PostedDate` (date), `PrimaryLocation`, `secondaryLocations[].Name`, `WorkplaceType`, `ShortDescriptionStr` (plain text), `JobSchedule`. Confirmed 2026-12-10 (fixtures `tests/fixtures/oracle/`).
- **Detail:** `GET .../recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id="{id}",siteNumber={site}` → `items[0].{ExternalPostedStartDate (ISO timestamp), ExternalPostedEndDate, ExternalDescriptionStr / ExternalResponsibilitiesStr / ExternalQualificationsStr (HTML), JobSchedule, WorkplaceType(Code), workLocation[], ...}`. It also carries `ExternalContactName`, `ExternalContactEmail` and `HiringManager`: the connector drops these and never stores them.
- **Dates:** `ExternalPostedStartDate` / `PostedDate` is the posting start on the employer's own system → `exact` (D-076).
- **Big tenants:** like Workday, search with the profiles' terms (`keyword`), newest first, at most `max_pages` pages per term, and stop once a page is entirely older than the fetch window. Details only for profile-matching titles.
- **Quirk:** an unknown `siteNumber` is not an error; the tenant answers with its default site's jobs. So the site comes from the URL the user pastes.
- **Politeness:** 1 request/second per host, concurrency 1 per tenant.
- **URL parsing:** board, `.../sites/{site}/job/{id}` and `.../sites/{site}/requisitions/preview/{id}`. Store `{host, site, lang}` in `ats_meta`; slug `{pod}/{site}`; job ref `oracle:{pod}:{id}`.

### BambooHR: careers site JSON (undocumented, phase 2)
- **Board page:** `https://{slug}.bamboohr.com/careers` (older links: `/jobs`, `/jobs/view.php?id=`, the `/jobs/embed2.php` widget). The page is a script app over two JSON resources that need no sign-in. There's no official public jobs API; this is the careers site's own data.
- **List:** `GET https://{slug}.bamboohr.com/careers/list` → `{meta: {totalCount}, result: [...]}`, every open job in one response. Each has `id` (counts up per company), `jobOpeningName`, `departmentLabel`, `employmentStatusLabel`, `location.{city, state}`, `atsLocation.{country, state, province, city}`, `isRemote` (often null) and `locationType` (a code; what each code means isn't confirmed, so it isn't used). No dates or descriptions.
- **Detail:** `GET .../careers/{id}/detail` → `result.jobOpening.{jobOpeningName, description (HTML), compensation (free text, e.g. "$220K - $240K"), datePosted (YYYY-MM-DD), location.{city, state, postalCode, addressCountry}, employmentStatusLabel, departmentLabel, minimumExperience, ...}` and `result.formFields` (the application form's fields; never stored). Confirmed 2026-12-11 (fixtures `tests/fixtures/bamboohr/`).
- **Dates:** `datePosted` is the opening's own posting date → `exact`, like JSON-LD `datePosted`. Jobs whose detail isn't read have no date.
- **Details:** like Workday, only for titles matching the profiles, at most `max_details` per refresh; the list itself is one request, so liveness sees the whole board.
- **Pay:** `compensation` is parsed as free text (origin `parsed`).
- **Politeness:** undocumented: 1 request/second per host, concurrency 1 per company. A company subdomain's `robots.txt` allows everything (`Disallow:` empty; checked 2026-12-11).
- **URL parsing:** any `{slug}.bamboohr.com` link is that company's board (careers pages also embed it with `/js/embed.js`); `/careers/{id}` and `/jobs/view.php?id={id}` are jobs. Slug = the subdomain (`www`, `api`, `app`, `help` and similar are BambooHR's own); job ref `bamboohr:{slug}:{id}`.

### Teamtailor: career site RSS feed (public, phase 2)
- **Career site:** `https://{slug}.teamtailor.com/jobs`, or `https://{slug}.na.teamtailor.com/jobs` for companies on Teamtailor's North American region (slug `{name}.na`). Companies with their own domain (e.g. `careers.acme.com`) still have the `teamtailor.com` address, and their job pages carry JSON-LD, so a custom-domain link works through `jsonld` when detection finds no Teamtailor link on it.
- **Feed:** `GET https://{slug}.teamtailor.com/jobs.rss?offset={n}&per_page=100`: RSS 2.0, newest first, 100 items a page by default. The channel `title` is the company name. Each `item` has `title`, `description` (entity-escaped HTML, the full ad), `pubDate` (RFC 822), `link` (`/jobs/{id}-{title-slug}`, on the company's own domain when it has one), `guid` (a UUID), `remoteStatus` (`none`, `hybrid` or `fully`), and in the `tt:` namespace (`https://teamtailor.com/locations`) `tt:department`, `tt:role`, `tt:division` and `tt:locations/tt:location/{tt:name, tt:address, tt:zip, tt:city, tt:country}` (one per office; `tt:name` is the English place name, `tt:city` the address's own spelling). Confirmed 2026-12-11 (fixtures `tests/fixtures/teamtailor/`).
- **Dates:** `pubDate` equals `datePosted` on the job page and isn't bumped for old jobs → `exact`.
- **IDs:** the number in the link. It's numbered per region (North American ids are far lower), so `source_job_id` is `{slug}:{id}`; job ref `teamtailor:{slug}:{id}`.
- **Work style:** `remoteStatus` `fully` → remote, `hybrid` → hybrid, `none` → on-site. A remote place keeps its own wording ("Remote within United States").
- **Pay:** no field; parsed from the description text (origin `parsed`).
- **Errors:** an unknown company is a 404 HTML page. The parser refuses feeds that declare XML entities.
- **Politeness:** 1 request/second per host, concurrency 1 per company. `robots.txt` allows `/jobs.rss` (it disallows `/app/`, `/messages/`, `/jobs/internal/` and similar; checked 2026-12-11). Its `Content-Signal` line is about AI training and search, not a personal job search.
- **URL parsing:** any `{slug}.teamtailor.com` or `{slug}.na.teamtailor.com` link is that company's site (`www`, `app`, `api`, `support`, `partner(s)`, `docs`, `status`, `blog` and similar are Teamtailor's own); `/jobs/{id}-…` is a job.

### Jobvite: careers site pages (public, phase 2)
- **Careers site:** `https://jobs.jobvite.com/{slug}/jobs` (older links: `/careers/{slug}/…`). Jobvite's XML job feed is opt-in for job-board partners and its JSON API needs a company's key, so neither is used; the careers site is public HTML.
- **List:** `GET https://jobs.jobvite.com/{slug}/jobs` → one HTML page with every open job, grouped under `<h3>` department headings in `table.jv-job-list` rows: `td.jv-job-list-name > a[href=/{slug}/job/{id}]` (the title) and `td.jv-job-list-location` ("Newark, New Jersey", "Remote, United States", "Hybrid Remote, El Segundo, California" or "2 Locations"). The header's `.jv-logo` says "{Company} Careers". Some sites add "Featured jobs" links (repeats, ignored). Real boards of up to 52 jobs had no paging (checked 2026-12-11); a `.jv-pagination` element marks the board incomplete, unless its text says the page has every job ("1-18 of 18").
- **Welcome page instead of a list (P-175, seen 2026-12-23):** a company can make `/{slug}/jobs` a page about itself. When it lists no jobs, `GET https://jobs.jobvite.com/{slug}/search` is read too: the same classes, but each row is one `<a href=/{slug}/job/{id}>` around the title and the location, with no department headings.
- **Job page:** `GET https://jobs.jobvite.com/{slug}/job/{id}` has a schema.org `JobPosting`: `datePosted` (YYYY-MM-DD), `jobLocation[]` (every place), `jobLocationType: TELECOMMUTE` for remote jobs, `employmentType`, `baseSalary` (often present with empty values), `hiringOrganization.name`, `identifier` (the job id) and the HTML `description`. Confirmed 2026-12-11 (fixtures `tests/fixtures/jobvite/`).
- **Dates:** `datePosted` is the job's own posting date (a dozen real jobs on two boards ranged from July to the day of the check, so it isn't refreshed) → `exact`. Jobs whose page isn't read have no date.
- **Job pages:** like BambooHR and Workday, only for titles matching the profiles, at most `max_details` per refresh; the list itself is one request, so liveness sees the whole board.
- **Work style:** "Remote, …" or `TELECOMMUTE` → remote; "Hybrid Remote, …" → hybrid (only the list line says so).
- **Pay:** `baseSalary` with numbers → `structured`; empty values are ignored.
- **Errors:** an unknown company redirects (302) to `search.jobvite.com/?invalid=1` → not found. `jobs.jobvite.com` has no `robots.txt` (404, checked 2026-12-11).
- **Politeness:** 1 request/second, one at a time on `jobs.jobvite.com`.
- **URL parsing:** `jobs.jobvite.com/{slug}/…` and `/careers/{slug}/…` are that company's site (slug lowercased); `/{slug}/job/{id}` is a job; job ref `jobvite:{slug}:{id}`.

### Generic careers pages: schema.org `JobPosting` JSON-LD (SHOULD)
- **Fetch:** the careers page and each job URL linked from it (same registrable domain only, ≤ 50 job pages per company per run, single jobs before lists and filters, 1 request/second). Checking a company reads the careers page only and counts its job links. Parse `<script type="application/ld+json">` blocks, including `@graph` arrays, and keep `@type` == `JobPosting`.
- **Fields:** `title`, `datePosted` (→ `exact`), `validThrough` (→ `valid_through`; in the past → closed; a bare date counts to the end of that day, D-111), `hiringOrganization.name`, `jobLocation[].address.{addressLocality, addressRegion, addressCountry}`, `jobLocationType` (`TELECOMMUTE` → remote), `employmentType`, `baseSalary.value.{minValue,maxValue,unitText}`, `description` (HTML), `url`/`identifier`.
- **Job id:** the careers page's host without `www.`, then the posting's `identifier` (`acme.com:1001`), since two companies can use the same number (P-063, migration 0007).
- **Use when:** detection finds no known ATS. This is also the fallback for many custom careers sites.

### ATS detection order (`ingest/detect.py`)
1. URL pattern match (the patterns above).
2. Fetch the page (SSRF-guarded) and look for ATS hosts in `href`/`src`/`iframe` attributes and inline config (`boards.greenhouse.io`, `jobs.lever.co`, `jobs.ashbyhq.com`, `myworkdayjobs.com`, `smartrecruiters.com`, `apply.workable.com`, `*.bamboohr.com`, `*.teamtailor.com`, `jobs.jobvite.com`).
3. JSON-LD `JobPosting` present → `jsonld`.
4. Nothing found, or only a board that looks like another company's → follow the page's own careers links (`ingest/careers_links.py`, D-117): links whose words or address are only careers-type words ("Careers", "Open roles", "Join us", `/careers/jobs`) plus the company's name, lists of jobs first, on the same site or a domain with the company's name in it. At most 4 pages in 25 s, then one job's own page from the longest list. Steps 1 to 3 run on each. When that job page holds JSON-LD, the page that lists the jobs is what gets watched.
5. Not detected → return `unknown`, with a suggestion to paste the "View all jobs" link, and the reason (`no_board`, `page_error` for an HTTP error, `unreachable` for no address or a failed connection) that decides whether the board finder is offered (D-096).
6. Confirm with one live API call and report the job count. A board found in the page (step 2) whose slug and name look unlike the page's domain and title gets a warning (`match/board_names.py`).
- **Not yet supported** (show as "detected but unsupported" so the user knows): iCIMS (`*.icims.com`), Recruitee (`*.recruitee.com`), Rippling (`ats.rippling.com`), Paylocity, UKG, Oracle Taleo (`*.taleo.net`), SAP SuccessFactors (`*.successfactors.com`/`.eu`, `*.sapsf.com`/`.eu`), Eightfold (`*.eightfold.ai`).

---

## Tier 1 (official): USAJOBS (SHOULD)
- **Search:** `GET https://data.usajobs.gov/api/search?Keyword=..&LocationName=..&DatePosted=<0-60>&ResultsPerPage=<≤500>&Page=..` (also `JobCategoryCode`, `PositionTitle`, `RemunerationMinimumAmount`, `SortField`).
- **Required headers:** `Host: data.usajobs.gov`, `User-Agent: <registered email>`, `Authorization-Key: <key>`. The key is free on request at developer.usajobs.gov.
- **Fields:** `SearchResult.SearchResultItems[].MatchedObjectDescriptor.{PositionID, PositionTitle, PositionURI, ApplyURI[], PositionLocation[], OrganizationName, DepartmentName, PositionRemuneration[].{MinimumRange, MaximumRange, RateIntervalCode}, PublicationStartDate, ApplicationCloseDate, PositionSchedule[], UserArea.Details}`.
- **Dates:** `PublicationStartDate` → `exact`. `ApplicationCloseDate` → `valid_through`; it names no time zone and is read as Washington time (D-111).
- **Verification:** USAJOBS is the system of record, so its postings count as **verified** (tier 1).
- **Useful series codes (`JobCategoryCode`):** 1082 Writer-Editor, 1035 Public Affairs, 1083 Technical Writing and Editing, 2210 IT Management (incl. INFOSEC), 1560 Data Science.
- **Implementation (M4):** a profile's series codes become one `JobCategoryCode=a;b` query per location (keywords only when it has none), `DatePosted=14`, `ResultsPerPage=100`, up to 3 pages. 401/403 means the key or email was refused. Not yet checked live (no key); the test fixture is synthetic from these docs (docs/DECISIONS.md D-033).
- Ref: <https://developer.usajobs.gov/api-reference/get-api-Search>

---

## Tier 2: Job APIs

### Adzuna (MUST when a key is present)
- **Search:** `GET https://api.adzuna.com/v1/api/jobs/{country}/search/{page}?app_id&app_key&what=..&what_or=..&what_exclude=..&where=..&max_days_old=..&sort_by=date&results_per_page=<≤50>&salary_min=..&full_time=1|part_time=1|contract=1|permanent=1&content-type=application/json`
- **Auth:** free `app_id` + `app_key` from developer.adzuna.com. **The free quota is small and its exact size varies by account.** Default budget: **200 calls/month, 15/day**, configurable. Show the remaining budget.
- **Fields:** `id`, `title`, `company.display_name`, `location.display_name`, `location.area[]`, `description` (**truncated snippet**), `created`, `redirect_url`, `salary_min`, `salary_max`, `salary_is_predicted` ("1" → predicted), `contract_type`, `contract_time`, `category.label`.
- **Dates:** `created` → `approx`.
- **Notes:** set `provides_full_description=false` (so the short-description score signal is skipped). `redirect_url` goes through Adzuna. For **saved** jobs only, resolve the redirect lazily (SSRF-guarded) to get the employer URL, then run ATS detection.
- **Implementation (M4):** one page (50 results, `sort_by=date`, `max_days_old=14`) per query; titles carry `<strong>` highlights, which are stripped. `location.area` is `[country, state, county, city]`. Budgets are configurable in `config.toml` `[budgets]` and queries rotate across refreshes (D-039). Not yet checked live (no key); the test fixture is synthetic from these docs.
- Ref: <https://developer.adzuna.com/docs/search>

### Remotive (SHOULD)
- **Search:** `GET https://remotive.com/api/remote-jobs?category=<slug>&search=<q>&limit=<n>`. Category slugs (checked 2026-12-09 via `GET https://remotive.com/api/remote-jobs/categories`) include `writing`, `marketing`, `communications`, `devops`, `data`, `software-development`, `customer-service`, `design`, `all-others`.
- **Terms:** the public feed is **delayed 24 h**. Call it **at most 4 times a day** in total. **Link back to Remotive and name it as the source.**
- **Fields (confirmed 2026-12-09):** `id`, `url`, `title`, `company_name`, `company_logo`, `category`, `tags[]`, `job_type` (`full_time`, `contract`, `freelance`...), `publication_date` (ISO without a zone; read as UTC), `candidate_required_location` ("Worldwide", "USA", "USA, Canada"), `salary` (free text, often empty → parsed), `description` (HTML). The response starts with `00-warning` and `0-legal-notice` keys restating the terms.
- Ref: <https://github.com/remotive-com/remote-jobs-api>

### Himalayas (SHOULD)
- **Search (used):** `GET https://himalayas.app/jobs/api/search?q=<q>&sort=recent&country=US&page=<n>`: 20 jobs a page, `totalCount`, no cursor (confirmed 2026-12-09). **Browse:** `GET https://himalayas.app/jobs/api?limit=20&cursor=<nextCursor>`; offset paging there is deprecated (the response's `comments` field says so). Not used (D-037).
- **Terms:** no key; 20 jobs per request; data refreshed about every 24 h; visible link back to himalayas.app required; **don't resubmit their jobs to third-party sites** (EmploymentMaxxing is personal and local, so that's fine, but never export them to other services).
- **Fields (confirmed 2026-12-09):** `title`, `excerpt`, `companyName`, `companySlug`, `companyLogo`, `employmentType` ("Full Time", "Contractor"), `minSalary`, `maxSalary`, `currency`, `salaryPeriod` ("annual"), `seniority[]`, `locationRestrictions[]` (country names; empty = worldwide), `timezoneRestrictions[]`, `categories[]`, `parentCategories[]`, `pubDate` and `expiryDate` (epoch seconds), `applicationLink` (a himalayas.app link with `utm_source=api`), `guid` (the job's himalayas.app URL, used as its id), `description` (HTML).
- Ref: <https://himalayas.app/api>

### Jobicy (SHOULD)
- **Search:** `GET https://jobicy.com/api/v2/remote-jobs?count=<≤50>&geo=usa&industry=<slug>&tag=<q>`. Get the industries and locations lists with `?get=industries` / `?get=locations` (`copywriting` and `marketing` are valid industries).
- **Rate:** about once an hour at most. Default: every 6 h per query.
- **Fields (confirmed 2026-12-09, `apiVersion` 2.4.1):** `id`, `url`, `jobSlug`, `jobTitle` (HTML entities), `companyName`, `companySlug`, `companyLogo`, `jobIndustry[]`, `jobType[]` ("Full-Time"), `jobGeo` ("USA", "Germany, USA", "Anywhere"), `jobLevel`, `jobExcerpt`, `jobDescription` (HTML), `pubDate` (ISO with offset), `expiryDate`, `salaryMin`, `salaryMax`, `salaryCurrency`, `salaryPeriod` ("yearly"). Older responses named the salary fields `annualSalaryMin`/`annualSalaryMax`; both are read. Industries (from `?get=industries`) include `copywriting` (Content & Editorial), `marketing`, `seo`, `cybersecurity`, `data-science`. A `migrationNotice` says this v2 endpoint is legacy and a unified `https://jobicy.com/api/jobs` exists; the connector still uses v2 (it works and is documented here).
- Ref: <https://github.com/Jobicy/remote-jobs-api>

### RemoteOK (COULD)
- `GET https://remoteok.com/api`. Element 0 is a legal/terms notice (`last_updated`, `legal`), so skip it. Attribution (link + name) is required. Fields (confirmed 2026-12-09): `slug`, `id` (string), `epoch`, `date` (ISO), `company`, `company_logo`, `position`, `tags[]`, `location` (often empty = remote anywhere), `salary_min`, `salary_max` (0 = not given), `url`, `apply_url` (usually the employer's page, so it feeds ATS discovery), `description` (HTML). About 100 latest jobs per call; one call per refresh, at most hourly.

### Hacker News "Who is hiring?" (`hackernews`, built 2026-12-21, D-108)
- **Threads:** the `whoishiring` account posts "Ask HN: Who is hiring? (<Month> <Year>)" on the first weekday of each month, next to "Who wants to be hired?" and "Freelancer? Seeking freelancer?" (skip those two). Find the latest with the HN Search API (by Algolia, free, no key): `GET https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=6`, then keep the hit whose `title` starts "Ask HN: Who is hiring?". Hits carry `objectID` (the story id), `created_at`, `num_comments` and `children` (the top-level comment ids).
- **Posts:** `GET https://hn.algolia.com/api/v1/items/<story id>` returns the whole thread in one request (December 2026: 447 KB). Its `children` are the top-level comments, one job post each (229 in December; `num_comments` counts replies too). Each has `id` (stable, use it as the id), `author`, `created_at` (ISO, when the post went up; `approx` unless shown to be the true first-published time, see ROADMAP item 3), `parent_id` (the story), `text` (HTML) and `children` (replies, ignore them). Deleted posts have no `text`.
- **Text:** HTML with entities escaped (`&#x27;`, `&amp;`, and `&#x2F;` even inside `href`, so unescape before reading links). Paragraphs are separated by `<p>`; the first paragraph is the header line HN asks for, "Company | Role | Location | REMOTE/ONSITE | salary | link", in any order and not always complete: 202 of 229 used `|`, 123 said remote. Parse it with heuristics and fall back to the whole first line as the title.
- **Links:** 37 of 229 posts link a supported job board (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Workday), which would feed discovery (FR-303); 80 contain an email address (the poster's), so recorded fixtures must replace them with `example.com` ones and real company names with `acme`/`globex`.
- **Fit:** general tech, founder-written, mostly US and remote. 46 of 229 mention security (9 in the header line); 4 mention writing. Good for the security profiles, little for the copywriter.
- **Limits and terms (verify):** the HN Search API documents a limit of 10,000 requests an hour per IP; one thread a day is plenty (posts trickle in over the first two weeks). The official HN API (`hacker-news.firebaseio.com/v0`) would need one request per comment, so it's the fallback only.
- **As built (D-108, fixtures `hackernews/search_basic` and `thread_basic`, fictional posts in the live shapes):** one target, "latest thread", when a profile reads it (`sources.hackernews`, on unless `false`), at most once a day, two requests. A post is kept only when a header part after the company, or a short body line that isn't a sentence (12 words at most, links not counted, not ending in `.`), names one of those profiles' `title_any` terms; that role (cut at " - ", ": " or a link) is the title. Company: the header's first part without "(YC S22)"-style notes, else "Unknown (Hacker News)". Places: header parts the location parser recognizes, other than the role's own part (a bare "ONSITE" is dropped when it's the only work mode, which goes to `remote_hint`; the mode is read from the non-role parts with the plain words only, since "distributed" and "virtual" also name roles). Pay: the header part with a currency sign or "150k", parsed as text. `direct_url`: the link on the role's line, else the first job-board link, else a link whose path says jobs or careers. `url` is the post on news.ycombinator.com. Replies are dropped from `raw`. Free-form headers give some rough place strings ("3 days hybrid in San Carlos, CA"); the location parser keeps what it can.

### The Muse (COULD, verify first)
- Historically `GET https://www.themuse.com/api/public/jobs?category=..&level=..&location=..&page=..`. Some 2026 reports say the public API was replaced. Check the current state before building. If it's unavailable, document that in DECISIONS and skip it.

---

## Tier 3: RSS feeds

### We Work Remotely (MUST)
- **Feeds:** `https://weworkremotely.com/remote-jobs.rss` (all) and category feeds `https://weworkremotely.com/categories/remote-{slug}-jobs.rss`, where `{slug}` is one of: `sales-and-marketing`, `design`, `programming`, `full-stack-programming`, `back-end-programming`, `front-end-programming`, `devops-sysadmin`, `customer-support`, `product`, `management-and-finance`. "All other" is `https://weworkremotely.com/categories/all-other-remote-jobs.rss`. There's no dedicated copywriting feed: copywriting roles appear under Sales & Marketing and All Other.
- **Terms:** free to use; attribute links back to WWR.
- **Parsing:** item `title` is usually `"Company: Job Title"`. Split on the first `": "`. Also read `link`, `pubDate` (→ `approx`), `description` (HTML), and `region`/`type` extension fields if present.
- **Confirmed 2026-12-09:** items also carry `country`, `state`, `skills`, `category` and `expires_at` (used as `valid_through`), plus a `media:content` logo. `guid` is the listing URL without tracking parameters (used as the id); `link` adds `utm_*`. Descriptions begin with a logo `<img>` and a "Headquarters:" line and end with a "To apply:" link back to WWR. Responses send an `ETag`, so unchanged feeds come back as 304.
- Ref: <https://weworkremotely.com/remote-job-rss-feed>

### ProBlogger Job Board (MUST)
- **Feed:** `https://problogger.com/jobs/wpjobboard/xml/rss/`
- **Items:** `title`, `link`, `guid`, `pubDate` (→ `approx`), `description`, multiple `category` elements (job type such as `Full-time`/`Contract`/`Freelance`, and a writing category such as "Blog / Article Writing" or "Ghostwriting"). The company name is often only in the description. Try "About <Company>" or the first-line heuristics, otherwise use "Unknown (ProBlogger)".
- **Confirmed 2026-12-09:** `description` is a plain-text snippet of about 300 characters in CDATA (not the full ad), so the connector sets `provides_full_description=false`. There is no location element: "remote" is inferred only when the title or snippet says so.
- **Content:** writing, copywriting, editing, content and newsletter roles, many contract/freelance. A core source for the copywriting profile.

### Superpath Jobs (added 2026-12-17, D-099)
- **Feed:** `https://jobs.superpath.co/api/rss.xml`, linked as "RSS feed" from the job board's footer. `robots.txt` allows everything; no terms page exists (research: `docs/research/copywriting-sources.md`). Polite use: one request an hour at most (`min_interval`), one at a time.
- **Items (confirmed 2026-12-17, 161 items from 2026-11-18 to 2026-12-16):** `title` is `"Role @ Company"` (split on the last `" @ "`; "Unknown" or "Unknown (undisclosed in listing)" becomes "Unknown (Superpath)"); `link` is the employer's own posting on 160 of 161 (Ashby, Greenhouse, Workable, Lever, Rippling, SmartRecruiters…), otherwise Superpath's page (`?job=<guid>`); `guid` is Superpath's record id (`rec…`, used as the id); `pubDate` is when Superpath added the job (→ `approx`); one `category` (Writer, Storyteller, Content Leader, SEO & AEO, Audience Builder, Content Engineer; one item had none).
- **Description:** a plain-text summary written by Superpath (not the employer's ad, so `provides_full_description=false`), then `Category:`, `Location:`, `Type:` (full-time, contract, freelance) and, on 85 of 161, `Salary:` lines. Salaries read `135000–185000 USD / Annual` (en dash; USD, CAD, GBP and EUR seen) → structured. Locations read `Hybrid — Munich, Bavaria, Germany` (em dash after the work mode); several places follow one another, each ending with its country, and the region is dropped outside the US because the location parser doesn't know it. One item had only a `Location:` line.
- **Links:** the employer links feed discovery (FR-303): new Ashby, Greenhouse, Lever and SmartRecruiters boards are suggested or watched like any other aggregator's.
- **Content:** hand-picked content marketing jobs (writers, content leads, SEO, social), many in the US, a third remote, with UK and EU jobs too. A core source for the copywriting profile, turned on with `sources.superpath: true`; a profile without the key follows `problogger`.

---

## Tier 4: Scraper plugin (opt-in, see SPEC §11)

### JobSpy (`python-jobspy`)
- `scrape_jobs(site_name=[...], search_term, google_search_term (Google only), location, distance, is_remote, job_type, results_wanted, hours_old, country_indeed, description_format="markdown", linkedin_fetch_description=False)` → DataFrame.
- **Confirmed against 1.5.0 (2026-11-20, pinned in the `scrapers` extra):** `linkedin_fetch_description` is deprecated since 1.2.0 in favour of `fetch_description` (same meaning, all sites); the adapter sends `fetch_description=False`. Per-site failures come back in `DataFrame.attrs["errors"]` instead of only being logged, which is how blocks (429) are detected. The site id for ZipRecruiter is `zip_recruiter`. The adapter asks for `description_format="html"`, which goes through the normal sanitizer (D-062).
- **Columns used:** `site`, `job_url`, `job_url_direct`, `title`, `company`, `location`, `date_posted`, `job_type`, `interval`, `min_amount`, `max_amount`, `currency`, `is_remote`, `description`, `company_url`.
- **Known limits (from JobSpy docs):** LinkedIn usually rate-limits around page 10 from one IP. Results are capped at about 1,000 per search. Indeed allows only one of `hours_old` / (`job_type` + `is_remote`) / `easy_apply`. LinkedIn can't combine `hours_old` with `easy_apply`.
- **Mapping:** `date_posted` → `approx`. `job_url_direct` (or the apply URL) → ATS detection and discovery (FR-303). `min_amount`/`max_amount` + `interval` → structured salary.
- **Requirements:** Python ≥ 3.10; pin the version in `uv.lock`; adapter-only import (no other module imports JobSpy).
- Ref: <https://github.com/speedyapply/JobSpy>

---

## Source → Role Profile coverage (defaults)

| Profile | Highest-yield sources |
|---|---|
| Copywriting & Content | Superpath, ProBlogger, WWR (Sales & Marketing, All Other), Jobicy (`copywriting`), Remotive (writing), Himalayas, Adzuna, USAJOBS (1082/1035/1083), discovered agency/brand ATS boards, JobSpy (opt-in) |
| Marketing & Advertising | WWR (Sales & Marketing), Jobicy (`marketing`), Remotive (marketing), Himalayas, Adzuna, ATS boards, JobSpy |
| Security Eng & Automation | ATS boards (Greenhouse/Lever/Ashby/Workday-heavy), Adzuna, USAJOBS (2210), Himalayas, WWR (DevOps), JobSpy |
| Security Data & ML | ATS boards, Adzuna, USAJOBS (1560/2210), Himalayas, JobSpy |
