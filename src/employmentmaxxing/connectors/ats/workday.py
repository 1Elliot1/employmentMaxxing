"""Workday CXS connector (undocumented endpoint; docs/SOURCES.md -> "Workday").

POST `/wday/cxs/{tenant}/{site}/jobs` pages with offset/limit (total on the first page). Big
tenants are searched with the profiles' terms (one series per term, merged by `externalPath`),
pages are capped, and details are fetched only for profile-matching titles. Dates are relative
text ("Posted 5 Days Ago"), so they're approx or a lower bound, never exact. Politeness: one
request per second, one company at a time. Workday often answers with a check that only lets web
browsers in. The app doesn't try to get round it: it stops there, keeps what it was given, and asks
again a day later (D-121).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import quote

from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    RawPosting,
    RemoteType,
)
from employmentmaxxing.errors import BudgetExhausted, NotFound, RateLimited, SourceError
from employmentmaxxing.normalize.countries import is_iso_code, join_place
from employmentmaxxing.normalize.dates import parse_workday_posted

PAGE_SIZE = 20
_REMOTE = {
    "remote": RemoteType.REMOTE,
    "hybrid": RemoteType.HYBRID,
    "flexible": RemoteType.HYBRID,
    "on-site": RemoteType.ONSITE,
}


def tenant_meta(target_meta: Mapping[str, Any], slug: str | None) -> tuple[str, str, str]:
    """(tenant, wd_host, site) from the company's ats_meta (slug "tenant/site" as a fallback)."""
    tenant = str(target_meta.get("tenant") or (slug or "").split("/")[0])
    site = str(target_meta.get("site") or ([*(slug or "").split("/"), ""])[1])
    wd_host = str(target_meta.get("wd_host") or "")
    if not (tenant and site and wd_host):
        raise SourceError("workday: the company needs a tenant, wd host and site (add it by URL)")
    return tenant, wd_host, site


def base_url(tenant: str, wd_host: str) -> str:
    """https://{tenant}.{wd}.myworkdayjobs.com"""
    return f"https://{tenant}.{wd_host}.myworkdayjobs.com"


class WorkdayConnector(BaseConnector):
    """Company boards on Workday."""

    id = "workday"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Workday",
        attribution_url="https://www.workday.com",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        good_for="Large employers on Workday. Workday often turns programs away, so expect some of their "
        "jobs, not all. Dates are approximate (Workday shows 'Posted 5 Days Ago').",
        hosts=("*.myworkdayjobs.com",),
        one_board_at_a_time=True,
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public board page."""
        try:
            tenant, wd_host, site = tenant_meta(meta, slug)
        except SourceError:
            return None
        return f"{base_url(tenant, wd_host)}/{quote(site)}"

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Search the board once per term (or once with no term); details for matching titles."""
        tenant, wd_host, site = tenant_meta(target.meta, target.slug)
        root = f"{base_url(tenant, wd_host)}/wday/cxs/{quote(tenant)}/{quote(site)}"
        seen: set[str] = set()
        details = 0
        if ctx.search_terms:
            ctx.complete = False  # keyword searches don't cover the whole board
        for term in ctx.search_terms or ("",):
            offset = 0
            for _page in range(ctx.max_pages):
                body = {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": term}
                response = await ctx.http.request("POST", f"{root}/jobs", json=body)
                if response.status_code == 404:
                    raise NotFound(f"workday: no site {site!r} for tenant {tenant!r}")
                if response.status_code != 200:
                    raise SourceError(f"workday: HTTP {response.status_code} for {tenant}/{site}")
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise SourceError("workday: response was not valid JSON") from exc
                postings = payload.get("jobPostings") if isinstance(payload, dict) else None
                if not isinstance(postings, list):
                    raise SourceError("workday: response has no 'jobPostings' list")
                for item in postings:
                    path = item.get("externalPath") if isinstance(item, dict) else None
                    if not path or path in seen:
                        continue
                    seen.add(path)
                    data: dict[str, Any] = {
                        **item,
                        "_tenant": tenant,
                        "_wd_host": wd_host,
                        "_site": site,
                        "_company_hint": target.company_name or tenant,
                    }
                    if details < ctx.max_details and ctx.wants_detail(str(item.get("title", ""))):
                        data["_detail"] = await _detail(ctx, f"{root}{path}")
                        details += 1
                    yield RawPosting(data=data, url=f"{root}/jobs")
                offset += len(postings)
                if offset == len(postings) and not term:
                    ctx.board_total = int(payload.get("total") or 0)
                if not postings or offset >= int(payload.get("total") or 0):
                    break
            else:
                ctx.complete = False  # stopped at the page cap

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Workday posting (with its detail, when fetched)."""
        item = raw.data
        detail = item.get("_detail") or {}
        tenant, wd_host, site = str(item["_tenant"]), str(item["_wd_host"]), str(item["_site"])
        path = str(item["externalPath"])
        url = f"{base_url(tenant, wd_host)}/{site}{path}"
        posted_text = item.get("postedOn") or detail.get("postedOn")
        parsed = parse_workday_posted(posted_text, fetched_at)
        locations = [_place(str(detail["location"]))] if detail.get("location") else []
        locations += [_place(str(x)) for x in detail.get("additionalLocations") or []]
        listed = str(item.get("locationsText") or "")
        if not locations and listed and not listed.rstrip("s").endswith(" Location"):
            locations = [_place(listed)]
        remote = _REMOTE.get(str(detail.get("remoteType") or "").lower())
        return NormalizedPosting(
            source=self.id,
            source_job_id=f"{tenant}:{path}",
            title=str(item.get("title") or detail.get("title") or "").strip(),
            company_name=str(
                (detail.get("hiringOrganization") or {}).get("name") or item.get("_company_hint") or tenant
            ),
            url=url,
            apply_url=str(detail.get("externalUrl") or url),
            direct_url=url,
            locations_raw=tuple(locations),
            remote_hint=remote,
            employment_type_raw=detail.get("timeType"),
            posted_claim_at=parsed[0] if parsed else None,
            posted_confidence=parsed[1] if parsed else None,
            posted_claim_text=str(posted_text) if parsed else None,
            description_html=str(detail.get("jobDescription") or ""),
            raw={k: v for k, v in item.items() if not k.startswith("_") or k == "_detail"},
        )


def _place(text: str) -> str:
    """Workday often writes places country-first ("US, CA, Santa Clara"); turn them around."""
    parts = [part.strip() for part in text.replace(" - ", ", ").split(",") if part.strip()]
    if len(parts) == 3 and is_iso_code(parts[0]):
        return join_place(parts[2], parts[1], parts[0])  # "CA, ON, Toronto" is in Canada (P-147)
    if len(parts) >= 2 and len(parts[0]) == 2 and parts[0].isupper():
        return ", ".join(reversed(parts))
    return text


async def _detail(ctx: FetchContext, url: str) -> dict[str, Any]:
    try:
        response = await ctx.http.request("GET", url)
    except (RateLimited, BudgetExhausted):
        raise
    except SourceError:
        return {}
    if response.status_code != 200:
        return {}
    try:
        body = response.json()
    except ValueError:
        return {}
    info = body.get("jobPostingInfo") if isinstance(body, dict) else None
    if not isinstance(info, dict):
        return {}
    organization = body.get("hiringOrganization")
    return {**info, "hiringOrganization": organization} if isinstance(organization, dict) else info
