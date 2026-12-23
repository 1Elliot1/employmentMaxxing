"""SmartRecruiters Posting API connector (docs/SOURCES.md -> "SmartRecruiters").

The list endpoint pages with offset/limit/totalFound. Descriptions live on the detail endpoint,
fetched only for titles that match an enabled profile (cost control). `releasedDate` is exact.
The list answers "0 jobs" for any name, even one no company has, so checking an empty board asks the
public careers page whether the company exists (`board_name`, P-041).
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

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
from employmentmaxxing.normalize.countries import join_place
from employmentmaxxing.normalize.dates import parse_iso

API = "https://api.smartrecruiters.com/v1/companies/{company}/postings"
CAREERS = "https://careers.smartrecruiters.com/{company}"
# Where the careers page sends a name no company has: SmartRecruiters' own job search (P-041).
NO_SUCH_COMPANY = "jobs.smartrecruiters.com"
PAGE_SIZE = 100
NAME_CHARS = 120
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")


class SmartRecruitersConnector(BaseConnector):
    """Company boards on SmartRecruiters (company ids are case-sensitive)."""

    id = "smartrecruiters"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="SmartRecruiters",
        attribution_url="https://www.smartrecruiters.com",
        per_host_concurrency=2,
        min_spacing_s=0.25,
        good_for="Large employers and agencies on SmartRecruiters, with exact release dates.",
        hosts=("api.smartrecruiters.com", "careers.smartrecruiters.com"),
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """Public board page."""
        return f"https://jobs.smartrecruiters.com/{quote(slug)}"

    async def board_name(self, target: FetchTarget, ctx: FetchContext) -> str | None:
        """For an empty list only: a list with jobs proves the company exists, and its jobs name it.
        The public careers page tells a company with no open jobs from a name no company has (P-041):
        the second redirects to SmartRecruiters' own job search (NotFound), the first shows "Careers
        at <Name>". A redirect anywhere else is the company's own careers site, so the company exists."""
        if not target.slug or ctx.board_total:
            return None
        url = CAREERS.format(company=quote(target.slug, safe=""))
        response = await ctx.http.request("GET", url)
        if 300 <= response.status_code < 400:
            location = urlsplit(urljoin(url, response.headers.get("location", "")))
            if location.hostname == NO_SUCH_COMPANY and location.path in ("", "/"):
                raise NotFound(f"smartrecruiters: no company named {target.slug!r}")
            return None
        if response.status_code != 200:
            return None
        return careers_page_name(response.text)

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Page through the list; fetch details for profile-matching titles."""
        if not target.slug:
            raise SourceError("smartrecruiters: target has no company id")
        url = API.format(company=quote(target.slug, safe=""))
        offset, details = 0, 0
        for _page in range(ctx.max_pages):
            response = await ctx.http.request("GET", url, params={"limit": PAGE_SIZE, "offset": offset})
            if response.status_code == 404:
                raise NotFound(f"smartrecruiters: no company named {target.slug!r}")
            if response.status_code != 200:
                raise SourceError(f"smartrecruiters: HTTP {response.status_code} for {target.slug!r}")
            try:
                body = response.json()
            except ValueError as exc:
                raise SourceError("smartrecruiters: response was not valid JSON") from exc
            content = body.get("content") if isinstance(body, dict) else None
            if not isinstance(content, list):
                raise SourceError("smartrecruiters: response has no 'content' list")
            for item in content:
                if not isinstance(item, dict) or "id" not in item:
                    continue
                data: dict[str, Any] = {
                    **item,
                    "_company_slug": target.slug,
                    "_company_hint": target.company_name,
                }
                if details < ctx.max_details and ctx.wants_detail(str(item.get("name", ""))):
                    data["_detail"] = await _detail(ctx, f"{url}/{quote(str(item['id']), safe='')}")
                    details += 1
                yield RawPosting(data=data, url=url)
            offset += len(content)
            total = int(body.get("totalFound") or 0)
            ctx.board_total = total
            if not content or offset >= total:
                return
        ctx.complete = False  # stopped at the page cap before the end of the board

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one SmartRecruiters posting (with its detail, when fetched)."""
        item = raw.data
        detail = item.get("_detail") or {}
        location = item.get("location") or {}
        place = location.get("fullLocation") or join_place(
            location.get("city"), location.get("region"), location.get("country")
        )
        released = parse_iso(item.get("releasedDate"))
        company = item.get("company") or {}
        slug = str(item.get("_company_slug") or company.get("identifier") or "")
        url = str(detail.get("postingUrl") or f"https://jobs.smartrecruiters.com/{slug}/{item['id']}")
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=str(item.get("name") or "").strip(),
            company_name=str(company.get("name") or item.get("_company_hint") or slug),
            url=url,
            apply_url=detail.get("applyUrl") or url,
            direct_url=url,
            locations_raw=(place,) if place else (),
            remote_hint=RemoteType.REMOTE
            if location.get("remote") is True
            else (RemoteType.HYBRID if location.get("hybrid") is True else None),
            employment_type_raw=(item.get("typeOfEmployment") or {}).get("label"),
            posted_claim_at=released,
            posted_confidence=PostedConfidence.EXACT if released else None,
            posted_claim_text=item.get("releasedDate") if released else None,
            description_html=_description(detail),
            department=(item.get("department") or {}).get("label"),
            raw={k: v for k, v in item.items() if not k.startswith("_company")},
        )


def careers_page_name(page: str) -> str | None:
    """The company's name from a SmartRecruiters careers page title: "Careers at Acme" -> "Acme"."""
    match = _TITLE.search(page)
    title = " ".join(html.unescape(match.group(1)).split()) if match else ""
    name = title.removeprefix("Careers at ").strip() if title.startswith("Careers at ") else ""
    return name[:NAME_CHARS] or None


async def _detail(ctx: FetchContext, url: str) -> dict[str, Any]:
    """The detail document, or {} if it can't be read (the list entry is still useful)."""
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
    return body if isinstance(body, dict) else {}


def _description(detail: Mapping[str, Any]) -> str:
    sections = ((detail.get("jobAd") or {}).get("sections")) or {}
    parts = []
    for key in _SECTIONS:
        section = sections.get(key) or {}
        if section.get("text"):
            title = section.get("title")
            parts.append((f"<h3>{html.escape(str(title))}</h3>" if title else "") + str(section["text"]))
    return "".join(parts)
