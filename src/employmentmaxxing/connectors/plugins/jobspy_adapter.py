"""The JobSpy scraper plugin (SPEC section 11, docs/SOURCES.md "JobSpy").

The only module that touches the optional `python-jobspy` package, and only when a site
actually runs, so the app works without it (AT-JSPY-01). Each site is its own connector
(LinkedIn, Indeed, ZipRecruiter, Glassdoor, Google), off by default, tier 4. The hard rules
live in `scraper_policy`; this module applies them to every call:

- `scrape_jobs` gets a fixed set of arguments (`ALLOWED_ARGUMENTS`); nothing that could carry
  a login, cookie or proxy is ever passed (AT-JSPY-03).
- `results_wanted` is at most 50 and never more than what is left of the site's 200-a-day
  budget (AT-JSPY-04).
- A 429 or a block stops the site with a 24-hour cooldown (AT-JSPY-05).
- JobSpy's parameter conflicts are respected: Indeed takes `hours_old` alone (no job type or
  remote flag), LinkedIn never gets `easy_apply`. What can't be asked for is filtered here
  (AT-JSPY-06).
- One query at a time per site.

Board dates are `approx`. Direct and apply links go through ATS detection on ingest (FR-303),
which is how a LinkedIn listing gets confirmed on the employer's own board.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import math
import threading
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar

from employmentmaxxing.connectors.api.common import structured_salary
from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    PostedConfidence,
    RawPosting,
    RemoteType,
)
from employmentmaxxing.connectors.plugins.scraper_policy import (
    BLOCK_COOLDOWN,
    DAILY_RESULTS_CAP,
    FETCH_DESCRIPTION,
    INSTALL_HINT,
    MAX_QUERIES_PER_RUN,
    MAX_RESULTS_PER_QUERY,
    PACKAGE,
    clamp_results,
)
from employmentmaxxing.connectors.queries import keyword_targets, search_location
from employmentmaxxing.errors import BudgetExhausted, RateLimited, SourceError

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

ALLOWED_ARGUMENTS = frozenset(
    {
        "site_name",
        "search_term",
        "google_search_term",
        "location",
        "distance",
        "is_remote",
        "job_type",
        "results_wanted",
        "hours_old",
        "country_indeed",
        "description_format",
        "fetch_description",
        "verbose",
    }
)
JOB_TYPES = ("fulltime", "parttime", "contract", "internship", "temporary")
_PERIODS = {"yearly": "year", "monthly": "month", "weekly": "week", "daily": "day", "hourly": "hour"}
_BLOCK_WORDS = ("429", "too many requests", "blocked", "rate limit", "captcha")
_SITE_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def load_scrape_jobs() -> Callable[..., Any]:
    """`jobspy.scrape_jobs`, or a SourceError explaining how to install the plugin."""
    try:
        module = importlib.import_module(PACKAGE)
    except ImportError:
        raise SourceError(f"the scraper plugin isn't installed ({INSTALL_HINT})") from None
    scrape = getattr(module, "scrape_jobs", None)
    if not callable(scrape):
        raise SourceError("this JobSpy version has no scrape_jobs(); the plugin needs updating")
    return scrape  # type: ignore[no-any-return]


def build_arguments(
    site: str,
    *,
    query: str,
    location: str | None = None,
    remote: bool = False,
    job_type: str | None = None,
    hours_old: int | None = None,
    results_wanted: int = MAX_RESULTS_PER_QUERY,
) -> dict[str, Any]:
    """The `scrape_jobs` arguments for one site and query: a valid combination only."""
    args: dict[str, Any] = {
        "site_name": [site],
        "search_term": query,
        "results_wanted": clamp_results(results_wanted),
        "country_indeed": "usa",
        "description_format": "html",
        "fetch_description": FETCH_DESCRIPTION,
        "verbose": 0,
    }
    if location:
        args["location"] = location
    if job_type not in JOB_TYPES:
        job_type = None
    if site == "indeed":
        # Indeed takes one of: hours_old, or (job_type and/or is_remote). Recency wins.
        if hours_old:
            args["hours_old"] = hours_old
        else:
            if job_type:
                args["job_type"] = job_type
            if remote:
                args["is_remote"] = True
        return args
    if hours_old:
        args["hours_old"] = hours_old
    if job_type:
        args["job_type"] = job_type
    if remote:
        args["is_remote"] = True
    if site == "google":
        place = f" near {location}" if location else (" remote" if remote else "")
        args["google_search_term"] = f"{query} jobs{place}"
    return args


def _lock_for(site: str) -> threading.Lock:
    with _LOCKS_GUARD:
        return _SITE_LOCKS.setdefault(site, threading.Lock())


def _call(site: str, scrape: Callable[..., Any], arguments: Mapping[str, Any]) -> Any:
    with _lock_for(site):  # one query at a time per site
        return scrape(**arguments)


def _looks_blocked(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in _BLOCK_WORDS)


def _plain(value: Any) -> Any:
    """A JSON-safe value: dates as ISO text, NaN/NaT as None."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, datetime | date):
        return value.isoformat()
    if type(value).__name__ in ("NaTType", "NAType"):
        return None
    if isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return str(value)


def rows_and_errors(frame: Any) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Rows (JSON-safe dicts) and per-site errors from what `scrape_jobs` returned."""
    if isinstance(frame, list):
        records = frame
        attrs: Mapping[str, Any] = {}
    else:
        records = frame.to_dict(orient="records")
        attrs = getattr(frame, "attrs", None) or {}
    errors = attrs.get("errors") if isinstance(attrs, Mapping) else None
    rows = [
        {str(k): _plain(v) for k, v in record.items()} for record in records if isinstance(record, Mapping)
    ]
    return rows, {str(k): str(v) for k, v in (errors or {}).items()}


class JobSpySiteConnector(BaseConnector):
    """One JobSpy site. Subclasses set `id`, `site` and `policy`."""

    kind = "scraper"
    tier = 4
    site: ClassVar[str]

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """Profile terms x locations (FR-205), at most 4 queries a run (4 x 50 = the daily cap)."""
        remote_profiles = {
            p.id
            for p in profiles
            if not p.locations or any(search_location(loc) is None for loc in p.locations)
        }
        targets = [
            replace(t, meta={**t.meta, "remote": t.location is None and t.profile_id in remote_profiles})
            for t in keyword_targets(profiles, key="scraper_queries")
        ]
        return targets[:MAX_QUERIES_PER_RUN]

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """One `scrape_jobs` call for one site and query, inside every limit."""
        ctx.complete = False  # a keyword search never sees a whole board
        remaining = ctx.budget.remaining_day
        wanted = clamp_results(
            MAX_RESULTS_PER_QUERY if remaining is None else min(MAX_RESULTS_PER_QUERY, remaining)
        )
        if wanted <= 0:
            raise BudgetExhausted(f"{self.policy.display_name}: {DAILY_RESULTS_CAP} results a day reached")
        scrape = load_scrape_jobs()
        window = ctx.clock.now() - ctx.window_start
        arguments = build_arguments(
            self.site,
            query=target.query or "",
            location=target.location,
            remote=bool(target.meta.get("remote")),
            hours_old=max(1, int(window / timedelta(hours=1))),
            results_wanted=wanted,
        )
        try:
            frame = await asyncio.to_thread(_call, self.site, scrape, arguments)
        except Exception as exc:  # JobSpy raises whatever its HTTP layer raises; contain it here
            message = f"{type(exc).__name__}: {exc}"
            if _looks_blocked(message):
                raise RateLimited(
                    f"{self.policy.display_name} blocked the request; pausing it for 24 hours",
                    retry_after_seconds=BLOCK_COOLDOWN.total_seconds(),
                ) from None
            raise SourceError(f"{self.policy.display_name}: {message}"[:300]) from None
        rows, errors = rows_and_errors(frame)
        error = errors.get(self.site)
        if error and _looks_blocked(error):
            raise RateLimited(
                f"{self.policy.display_name} blocked the request; pausing it for 24 hours",
                retry_after_seconds=BLOCK_COOLDOWN.total_seconds(),
            )
        if error and not rows:
            raise SourceError(f"{self.policy.display_name}: {error}"[:300])
        rows = rows[:wanted]
        if rows:  # everything the site sent counts against its daily cap, kept or not
            ctx.budget.spend(len(rows))
        remote_only = bool(target.meta.get("remote")) and "is_remote" not in arguments
        if remote_only:  # asked for remote but the site couldn't filter (Indeed + hours_old)
            rows = [row for row in rows if row.get("is_remote") is not False]
        for row in rows:
            if row.get("job_url") and row.get("title"):
                yield RawPosting(data=row, url=str(row["job_url"]))

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one JobSpy row."""
        row = raw.data
        url = str(row["job_url"])
        posted = _posted(row.get("date_posted"))
        remote = row.get("is_remote") is True
        location = str(row.get("location") or "").strip()
        places = (
            (f"Remote - {location}" if location else "Remote",)
            if remote
            else ((location,) if location else ())
        )
        job_id = str(row.get("id") or hashlib.sha256(url.encode()).hexdigest()[:20])
        return NormalizedPosting(
            source=self.id,
            source_job_id=job_id,
            title=str(row["title"]).strip(),
            company_name=str(row.get("company") or f"Unknown ({self.policy.display_name})"),
            url=url,
            apply_url=str(row["job_url_direct"]) if row.get("job_url_direct") else None,
            direct_url=str(row["job_url_direct"]) if row.get("job_url_direct") else None,
            locations_raw=places,
            remote_hint=RemoteType.REMOTE if remote else None,
            employment_type_raw=str(row.get("job_type") or "") or None,
            posted_claim_at=posted,
            posted_confidence=PostedConfidence.APPROX if posted else None,
            posted_claim_text=str(row.get("date_posted")) if posted else None,
            description_html=str(row.get("description") or ""),
            raw=row,
            **structured_salary(
                row.get("min_amount"),
                row.get("max_amount"),
                row.get("currency"),
                _PERIODS.get(str(row.get("interval") or "").lower()),
            ),
        )


def _posted(value: Any) -> datetime | None:
    """`date_posted` (a day) as midnight UTC."""
    if not value:
        return None
    try:
        day = date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _policy(name: str, url: str, host: str, good_for: str) -> ConnectorPolicy:
    return ConnectorPolicy(
        display_name=name,
        attribution_url=url,
        per_host_concurrency=1,
        min_spacing_s=1.0,
        max_calls_per_day=DAILY_RESULTS_CAP,  # counted in results, not calls
        budget_adjustable=False,
        provides_full_description=False,
        default_enabled=False,
        good_for=good_for,
        hosts=(host,),
    )


class LinkedInConnector(JobSpySiteConnector):
    """LinkedIn job search, logged out."""

    id = "linkedin"
    site = "linkedin"
    policy = _policy(
        "LinkedIn",
        "https://www.linkedin.com/jobs/",
        "www.linkedin.com",
        "Most corporate roles appear here; descriptions aren't fetched, and links are checked against "
        "employer boards.",
    )


class IndeedConnector(JobSpySiteConnector):
    """Indeed job search."""

    id = "indeed"
    site = "indeed"
    policy = _policy(
        "Indeed",
        "https://www.indeed.com",
        "www.indeed.com",
        "Wide coverage including smaller employers and non-tech roles.",
    )


class ZipRecruiterConnector(JobSpySiteConnector):
    """ZipRecruiter job search."""

    id = "ziprecruiter"
    site = "zip_recruiter"
    policy = _policy(
        "ZipRecruiter",
        "https://www.ziprecruiter.com",
        "www.ziprecruiter.com",
        "US listings, many from staffing agencies.",
    )


class GlassdoorConnector(JobSpySiteConnector):
    """Glassdoor job search."""

    id = "glassdoor"
    site = "glassdoor"
    policy = _policy(
        "Glassdoor",
        "https://www.glassdoor.com",
        "www.glassdoor.com",
        "Listings with company ratings; often blocks automated requests.",
    )


class GoogleJobsConnector(JobSpySiteConnector):
    """Google's job search results."""

    id = "google"
    site = "google"
    policy = _policy(
        "Google Jobs",
        "https://www.google.com/search?q=jobs",
        "www.google.com",
        "Aggregates listings from many boards; useful to find employer pages.",
    )


SCRAPER_CONNECTORS: tuple[type[JobSpySiteConnector], ...] = (
    LinkedInConnector,
    IndeedConnector,
    ZipRecruiterConnector,
    GlassdoorConnector,
    GoogleJobsConnector,
)
