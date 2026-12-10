---
name: record-test-fixture
description: Record a real HTTP response from a job source (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Workday, Adzuna, USAJOBS, Remotive, Himalayas, Jobicy, RemoteOK, WWR/ProBlogger RSS, careers pages) into a scrubbed, trimmed, anonymized test fixture under tests/fixtures/<source>/, and scan fixtures for leaked secrets or personal data. Use it whenever a connector needs fixtures, when a live source stops matching its fixture or docs/SOURCES.md, when a contract test needs a new edge case, or before committing anything in tests/fixtures. Also use it to investigate "the API changed" or "parsing broke" reports.
---

# Record a test fixture

EmploymentMaxxing's tests never touch the network (pytest-socket blocks it), so every connector is tested against **recorded fixtures**. Good fixtures are:
- **Real in shape.** Recorded from the live endpoint, so field names and nesting are true. SOURCES.md marks fields "(verify)" exactly because they need this.
- **Safe.** No API keys, no recruiter emails or phone numbers.
- **Small.** A handful of items, not a 5,000-job Workday tenant.
- **Fictional in identity.** Real company names and slugs are replaced with `acme`/`globex`/`initech`/`umbrella`, so tests never depend on a real company's board staying up, and the repo isn't a scrape archive.

## Record one

```bash
uv run python .claude/skills/record-test-fixture/scripts/record_fixture.py \
  --source greenhouse --case board_basic \
  --url "https://boards-api.greenhouse.io/v1/boards/<real-token>/jobs?content=true" \
  --max-items 5 \
  --replace "<real-token>=acme" --replace "<Real Company Name>=Acme Inc"
```

- Secrets go in through **environment variables**, never on the command line, so they never land in shell history or the fixture: `--env-param app_key=ADZUNA_APP_KEY --env-param app_id=ADZUNA_APP_ID` (query params) or `--env-header "Authorization-Key=USAJOBS_API_KEY"` (headers). The recorder fills in the values at request time and writes `<redacted>` in `_meta`.
- POST endpoints (Workday CXS): `--method POST --json-body '{"appliedFacets":{},"limit":20,"offset":0,"searchText":"writer"}'`.
- RSS/HTML are detected from the content type and stored as text (`"body_format": "xml"` / `"html"`).
- `--max-items N` trims the largest JSON array (or RSS `<item>`s) to N. Keep **one** untrimmed small fixture per source if pagination totals matter (`meta.total`, `totalFound`). Otherwise the trimmed fixture's counts will disagree. The recorder adds `_meta.trimmed_from` to show what it did.
- Output: `tests/fixtures/<source>/<case>.json`, with a `_meta` block (URL template with secrets redacted, method, recorded_at, status, trimmed_from, replacements applied) and `status`, `headers` (only content-type/etag/last-modified/retry-after), `body`.
- After writing, the recorder runs the scrubber. If anything secret-looking survives, it **deletes the file and exits non-zero**.

### Finding a real board to record from
Use a company you find through normal browsing or a job listing that links to its ATS. Confirm it with `employmentmaxxing detect <url>` once M3 exists. Don't guess slugs: guessed slugs 404, and they waste the request budget. Record the real slug **only** in your shell command, never in a committed file.

## Synthetic fixtures (for edge cases)
Some cases can't be recorded on demand: a 429 with `Retry-After`, a job vanishing between two fetches, a repost under a new ID, the NY-style "NOT FOR A CURRENT VACANCY" disclosure, malformed dates, XSS payloads in descriptions. **Build these by hand from a recorded fixture** (copy it, edit it, and set `"_meta": {"synthetic": true, "derived_from": "<case>.json", "why": "..."}`). Deriving from a real fixture keeps the shape honest.

Name cases for what they test: `board_basic`, `board_paginated_p1`/`_p2`, `board_job_removed`, `job_repost_new_id`, `rate_limited_429`, `description_xss`, `empty_board`, `not_found_404`.

## Scan before committing
```bash
uv run python .claude/skills/record-test-fixture/scripts/scrub_check.py tests/fixtures
```
The milestone gate runs this too (Q7). It flags key-like query params and headers, long token-looking values next to secret-ish keys, real-looking emails (example.com/.org/.net are allowed), US phone numbers, and the test canary string `CANARY-SECRET`. Fix the fixture rather than allow-listing it. If a finding is genuinely a false positive, add its exact string to `tests/fixtures/.scrub-allow` with a comment explaining why.

## When a live source no longer matches
1. Re-record into a **new** case name (`board_basic_2027_01`) and diff it against the old one.
2. Update the connector mapping and `docs/SOURCES.md` (remove "(verify)" once confirmed, or correct the field).
3. Add a `docs/DECISIONS.md` entry ("Lever moved salary to `salaryDescription`…").
4. Keep the old fixture if the connector still has to handle the old shape; otherwise delete it in the same change.
5. Log the observation in `docs/LIVE_CHECK.md` if it came up during a live check.
