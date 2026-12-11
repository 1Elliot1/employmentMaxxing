"""Oracle Recruiting Cloud connector (undocumented endpoint; docs/SOURCES.md -> "Oracle Recruiting Cloud").

A company's Candidate Experience site (`https://{pod}.fa[.{dc}].oraclecloud.com/hcmUI/
CandidateExperience/{lang}/sites/{site}/jobs`) loads its jobs from the public REST resource
`/hcmRestApi/resources/latest/recruitingCEJobRequisitions` (finder `findReqs`, offset/limit, newest
first) and one job from `recruitingCEJobRequisitionDetails` (finder `ById`). Big tenants are
searched with the profiles' terms, pages are capped, paging stops once a page is older than the
fetch window, and details are fetched only for profile-matching titles. `ExternalPostedStartDate`
(detail) and `PostedDate` (list) are the posting start on the employer's own system: exact.
Recruiter names and emails in the detail are dropped, never stored. Politeness: one request per
second and one at a time per tenant.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from html import escape
from typing import Any
from urllib.parse import quote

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
from employmentmaxxing.errors import BudgetExhausted, NotFound, RateLimited, SourceError
from employmentmaxxing.normalize.dates import parse_iso

PAGE_SIZE = 25
API = "/hcmRestApi/resources/latest"
# Personal or internal-only fields in a job's detail: never kept.
_DROP_FROM_DETAIL = (
    "ExternalContactEmail",
    "ExternalContactName",
    "HiringManager",
    "InternalQualificationsStr",
    "InternalResponsibilitiesStr",
    "media",
)
_DESCRIPTION_FIELDS = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")


def site_meta(target_meta: Mapping[str, Any], slug: str | None) -> tuple[str, str, str]:
    """(host, site, lang) from the company's ats_meta."""
    host = str(target_meta.get("host") or "")
    site = str(target_meta.get("site") or ([*(slug or "").split("/"), ""])[1])
    lang = str(target_meta.get("lang") or "en")
    if not (host and site):
        raise SourceError("oracle: the company needs its Oracle host and site (add it by URL)")
    return host, site, lang


def pod_of(host: str) -> str:
    """The tenant's own label: "acme" in acme.fa.us2.oraclecloud.com."""
    return host.split(".", 1)[0]


def job_page_url(host: str, site: str, lang: str, job_id: str) -> str:
    """The public page of one job."""
    return f"https://{host}/hcmUI/CandidateExperience/{quote(lang)}/sites/{quote(site)}/job/{quote(job_id)}"


def _finder_value(text: str) -> str:
    """Keep a search term from breaking the finder syntax (commas, semicolons, quotes)."""
    return " ".join(text.replace('"', " ").replace(",", " ").replace(";", " ").split())


class OracleConnector(BaseConnector):
    """Company boards on Oracle Recruiting Cloud (Oracle Fusion HCM Candidate Experience)."""

    id = "oracle"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Oracle Recruiting Cloud",
        attribution_url="https://www.oracle.com/human-capital-management/recruiting/",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        good_for="Large employers on Oracle (many banks, insurers and hospitals). Exact posting dates.",
        hosts=("*.oraclecloud.com",),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public board page."""
        try:
            host, site, lang = site_meta(meta, slug)
        except SourceError:
            return None
        return f"https://{host}/hcmUI/CandidateExperience/{quote(lang)}/sites/{quote(site)}/jobs"

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Search the board once per term (or once with no term); details for matching titles."""
        host, site, lang = site_meta(target.meta, target.slug)
        root = f"https://{host}{API}"
        seen: set[str] = set()
        details = 0
        if ctx.search_terms:
            ctx.complete = False  # keyword searches don't cover the whole board
        for term in ctx.search_terms or ("",):
            offset = 0
            for _page in range(ctx.max_pages):
                finder = (
                    f"findReqs;siteNumber={site},limit={PAGE_SIZE},offset={offset},sortBy=POSTING_DATES_DESC"
                )
                keyword = _finder_value(term)
                if keyword:
                    finder += f',keyword="{keyword}"'
                params = {
                    "onlyData": "true",
                    "expand": "requisitionList.secondaryLocations",
                    "finder": finder,
                }
                response = await ctx.http.request("GET", f"{root}/recruitingCEJobRequisitions", params=params)
                if response.status_code == 404:
                    raise NotFound(f"oracle: no recruiting site at {host}")
                if response.status_code != 200:
                    raise SourceError(f"oracle: HTTP {response.status_code} for {host}/{site}")
                search = _first_item(response.json())
                jobs = search.get("requisitionList") if search is not None else None
                if search is None or not isinstance(jobs, list):
                    raise SourceError("oracle: response has no 'requisitionList'")
                total = int(search.get("TotalJobsCount") or 0)
                if offset == 0 and not keyword:
                    ctx.board_total = total
                fresh = 0
                for item in jobs:
                    job_id = str(item.get("Id") or "") if isinstance(item, dict) else ""
                    if not job_id or job_id in seen:
                        continue
                    seen.add(job_id)
                    if not ctx.is_old(parse_iso(item.get("PostedDate"))):
                        fresh += 1
                    data: dict[str, Any] = {
                        **item,
                        "_host": host,
                        "_site": site,
                        "_lang": lang,
                        "_company_hint": target.company_name or pod_of(host),
                    }
                    if details < ctx.max_details and ctx.wants_detail(str(item.get("Title", ""))):
                        data["_detail"] = await _detail(ctx, root, job_id, site)
                        details += 1
                    yield RawPosting(data=data, url=f"{root}/recruitingCEJobRequisitions")
                offset += len(jobs)
                if not jobs or offset >= total:
                    break
                if fresh == 0:
                    ctx.complete = False  # newest first: the rest is older than the fetch window
                    break
            else:
                ctx.complete = False  # stopped at the page cap

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one requisition (with its detail, when fetched)."""
        item = raw.data
        detail = item.get("_detail") or {}
        host, site, lang = str(item["_host"]), str(item["_site"]), str(item.get("_lang") or "en")
        job_id = str(item["Id"])
        url = job_page_url(host, site, lang, job_id)
        posted_text = detail.get("ExternalPostedStartDate") or item.get("PostedDate")
        posted = parse_iso(posted_text)
        locations: list[str] = []
        for place in [
            item.get("PrimaryLocation") or detail.get("PrimaryLocation"),
            *[loc.get("Name") for loc in item.get("secondaryLocations") or [] if isinstance(loc, dict)],
            *[loc.get("Name") for loc in detail.get("secondaryLocations") or [] if isinstance(loc, dict)],
        ]:
            if place and str(place) not in locations:
                locations.append(str(place))
        workplace = " ".join(
            str(x or "")
            for x in (item.get("WorkplaceType"), detail.get("WorkplaceType"), detail.get("WorkplaceTypeCode"))
        ).lower()
        return NormalizedPosting(
            source=self.id,
            source_job_id=f"{pod_of(host)}:{job_id}",
            title=str(item.get("Title") or detail.get("Title") or "").strip(),
            company_name=str(item.get("_company_hint") or detail.get("LegalEmployer") or pod_of(host)),
            url=url,
            apply_url=url,
            direct_url=url,
            locations_raw=tuple(locations),
            remote_hint=_remote(workplace),
            employment_type_raw=detail.get("JobSchedule") or item.get("JobSchedule"),
            posted_claim_at=posted,
            posted_confidence=PostedConfidence.EXACT if posted else None,
            posted_claim_text=str(posted_text) if posted else None,
            valid_through=parse_iso(detail.get("ExternalPostedEndDate") or item.get("PostingEndDate")),
            description_html=_description(item, detail),
            department=detail.get("Department") or item.get("Department"),
            raw={k: v for k, v in item.items() if not k.startswith("_") or k == "_detail"},
        )


def _first_item(body: Any) -> dict[str, Any] | None:
    items = body.get("items") if isinstance(body, dict) else None
    if isinstance(items, list) and items and isinstance(items[0], dict):
        return items[0]
    return None


def _remote(workplace: str) -> RemoteType | None:
    if "remote" in workplace:
        return RemoteType.REMOTE
    if "hybrid" in workplace:
        return RemoteType.HYBRID
    if "on-site" in workplace or "onsite" in workplace or "on_site" in workplace:
        return RemoteType.ONSITE
    return None


def _description(item: Mapping[str, Any], detail: Mapping[str, Any]) -> str:
    """The detail's description sections (HTML), else the list's short summary (plain text)."""
    sections = [str(detail[key]) for key in _DESCRIPTION_FIELDS if detail.get(key)]
    if sections:
        return "\n".join(sections)
    summary = str(item.get("ShortDescriptionStr") or "").strip()
    return f"<p>{escape(summary)}</p>" if summary else ""


async def _detail(ctx: FetchContext, root: str, job_id: str, site: str) -> dict[str, Any]:
    """One job's detail, without personal or internal fields; {} when it can't be read."""
    params = {
        "expand": "all",
        "onlyData": "true",
        "finder": f'ById;Id="{_finder_value(job_id)}",siteNumber={site}',
    }
    try:
        response = await ctx.http.request("GET", f"{root}/recruitingCEJobRequisitionDetails", params=params)
    except (RateLimited, BudgetExhausted):
        raise
    except SourceError:
        return {}
    if response.status_code != 200:
        return {}
    try:
        detail = _first_item(response.json())
    except ValueError:
        return {}
    if detail is None or str(detail.get("Id") or "") != job_id:
        return {}
    return {k: v for k, v in detail.items() if k not in _DROP_FROM_DETAIL}
