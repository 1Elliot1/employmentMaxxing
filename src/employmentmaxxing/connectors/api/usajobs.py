"""USAJOBS search API connector (docs/SOURCES.md -> "USAJOBS").

The official system of record for US federal jobs, so it ranks as tier 1 (verified). Every request
carries `Host`, a `User-Agent` set to the registered email, and the `Authorization-Key` header.
`PublicationStartDate` is exact; `ApplicationCloseDate` is the closing date.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    PostedConfidence,
    RawPosting,
    RemoteType,
    SalaryOrigin,
)
from employmentmaxxing.connectors.queries import keyword_targets, search_location
from employmentmaxxing.errors import SourceError
from employmentmaxxing.normalize.dates import parse_closing, parse_iso
from employmentmaxxing.normalize.text import text_to_html

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

API = "https://data.usajobs.gov/api/search"
HOST = "data.usajobs.gov"
API_KEY = "USAJOBS_API_KEY"
PAGE_SIZE = 100
MAX_PAGES = 3
EASTERN = ZoneInfo("America/New_York")  # USAJOBS closes its postings on Washington time
MAX_DAYS = 60


class UsaJobsConnector(BaseConnector):
    """Federal jobs by job series (JobCategoryCode) or keyword."""

    id = "usajobs"
    kind = "api"
    tier = 1
    policy = ConnectorPolicy(
        display_name="USAJOBS",
        attribution_url="https://www.usajobs.gov",
        per_host_concurrency=2,
        min_spacing_s=0.25,
        provides_full_description=False,
        good_for="Official US federal jobs (writer-editor, public affairs, IT security). Needs a free key.",
        hosts=(HOST,),
        needs_secrets=(API_KEY,),
        needs_contact_email=True,
        signup_url="https://developer.usajobs.gov/apirequest/",
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """A profile's job series codes are the precise way in; keywords only when it has none."""
        targets: list[FetchTarget] = []
        seen: set[str] = set()
        for profile in profiles:
            raw_codes = profile.sources.get("usajobs_category_codes") or []
            codes = [str(c).strip() for c in raw_codes if str(c).strip()]
            if codes:
                places = list(dict.fromkeys(search_location(loc) for loc in profile.locations)) or [None]
                found = [
                    FetchTarget.for_query(
                        f"series {';'.join(codes)}",
                        location=place,
                        profile_id=profile.id,
                        meta={"codes": ";".join(codes)},
                    )
                    for place in places
                ]
            else:
                found = keyword_targets([profile])
            for target in found:
                if target.key not in seen:
                    seen.add(target.key)
                    targets.append(target)
        return targets

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Page through results posted within the window."""
        key = ctx.secrets.get(API_KEY)
        if not key or not ctx.contact_email:
            raise SourceError("usajobs: add your free API key and your email in Setup")
        headers = {"Host": HOST, "User-Agent": ctx.contact_email, "Authorization-Key": key}
        days = min(MAX_DAYS, max(1, (ctx.clock.now() - ctx.window_start).days))
        params: dict[str, Any] = {"DatePosted": days, "ResultsPerPage": PAGE_SIZE}
        if target.meta.get("codes"):
            params["JobCategoryCode"] = target.meta["codes"]
        elif target.query:
            params["Keyword"] = target.query
        if target.location:
            params["LocationName"] = target.location
        for page in range(1, min(ctx.max_pages, MAX_PAGES) + 1):
            response = await ctx.http.request("GET", API, params={**params, "Page": page}, headers=headers)
            if response.status_code in (401, 403):
                raise SourceError("usajobs: the API key or email was refused; check them in Setup")
            if response.status_code != 200:
                raise SourceError(f"usajobs: HTTP {response.status_code}")
            try:
                result = response.json().get("SearchResult") or {}
            except (ValueError, AttributeError) as exc:
                raise SourceError("usajobs: response was not the expected JSON") from exc
            items = result.get("SearchResultItems")
            if not isinstance(items, list):
                raise SourceError("usajobs: response has no SearchResultItems list")
            for item in items:
                if isinstance(item, dict) and item.get("MatchedObjectDescriptor"):
                    yield RawPosting(data=item, url=API)
            total = int(result.get("SearchResultCountAll") or 0)
            if not items or page * PAGE_SIZE >= total:
                return

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one MatchedObjectDescriptor."""
        item = raw.data
        job = item["MatchedObjectDescriptor"]
        details = (job.get("UserArea") or {}).get("Details") or {}
        remote = details.get("RemoteIndicator") is True
        published = parse_iso(job.get("PublicationStartDate"))
        pay = (job.get("PositionRemuneration") or [{}])[0] or {}
        low, high = _number(pay.get("MinimumRange")), _number(pay.get("MaximumRange"))
        apply = job.get("ApplyURI") or []
        url = str(job.get("PositionURI") or "")
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item.get("MatchedObjectId") or job.get("PositionID")),
            title=str(job.get("PositionTitle") or "").strip(),
            company_name=str(job.get("OrganizationName") or job.get("DepartmentName") or "US Government"),
            url=url,
            apply_url=str(apply[0]) if apply else url,
            direct_url=url,
            locations_raw=tuple(_locations(job, remote)),
            remote_hint=RemoteType.REMOTE if remote else None,
            employment_type_raw=((job.get("PositionSchedule") or [{}])[0] or {}).get("Name"),
            posted_claim_at=published,
            posted_confidence=PostedConfidence.EXACT if published else None,
            posted_claim_text=job.get("PublicationStartDate") if published else None,
            valid_through=parse_closing(job.get("ApplicationCloseDate"), EASTERN),
            salary_min=low,
            salary_max=high,
            salary_currency="USD" if low or high else None,
            salary_period=str(pay.get("RateIntervalCode") or "") or None,
            salary_origin=SalaryOrigin.STRUCTURED if low or high else None,
            description_html=_description(details),
            department=job.get("DepartmentName"),
            raw=item,
        )


def _locations(job: dict[str, Any], remote: bool) -> list[str]:
    places = []
    for place in job.get("PositionLocation") or []:
        name = str((place or {}).get("LocationName") or "").strip()
        if name:
            places.append("Remote - US" if remote and "anywhere" in name.lower() else name)
    if not places and job.get("PositionLocationDisplay"):
        places.append(str(job["PositionLocationDisplay"]))
    return places


def _description(details: dict[str, Any]) -> str:
    parts = [text_to_html(str(details["JobSummary"]))] if details.get("JobSummary") else []
    duties = details.get("MajorDuties") or []
    if isinstance(duties, list) and duties:
        parts.append("<h3>Major duties</h3>" + "".join(text_to_html(str(d)) for d in duties))
    return "".join(parts)


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number or None
