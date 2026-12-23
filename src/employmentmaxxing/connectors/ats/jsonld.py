"""Generic careers pages with schema.org JobPosting JSON-LD (docs/SOURCES.md -> "Generic careers pages").

The careers page and job pages it links to (same site only, at most 50 per run, 1 request per
second) are fetched through the SSRF guard, because the URL came from the user. `datePosted` is
exact; `validThrough` becomes `valid_through` (a past date closes the job, M5).

A site numbers its jobs as it likes, so a job's id here is its number with the careers page's host in
front ("careers.acme.com:1001"): two companies' job 1001 are two jobs (P-063).
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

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
from employmentmaxxing.errors import BlockedURL, NotFound, SourceError
from employmentmaxxing.ingest.careers_links import job_pages
from employmentmaxxing.ingest.html_scan import (
    hiring_company,
    job_links,
    job_postings,
    join_link,
    scan_page,
)
from employmentmaxxing.ingest.ssrf import polite_safe_fetch
from employmentmaxxing.normalize.countries import join_place
from employmentmaxxing.normalize.dates import parse_closing, parse_iso
from employmentmaxxing.normalize.posting import is_web_link

MAX_JOB_PAGES = 50


class JsonLdConnector(BaseConnector):
    """Employer careers pages that publish JobPosting structured data."""

    id = "jsonld"
    kind = "ats"
    tier = 1
    policy = ConnectorPolicy(
        display_name="Company careers page",
        attribution_url="https://schema.org/JobPosting",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        good_for="Company sites without a supported ATS that publish job data (schema.org JobPosting).",
    )

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """The careers page itself."""
        return str(meta.get("careers_url") or slug)

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Postings on the careers page, then on same-site job pages it links to."""
        careers_url = str(target.meta.get("careers_url") or target.slug or "")
        if not careers_url:
            raise SourceError("jsonld: target has no careers page URL")
        page = await polite_safe_fetch(ctx.http, careers_url, resolver=ctx.resolver)
        if page.status == 404:
            raise NotFound("jsonld: the careers page is gone (404)")
        if page.status != 200:
            raise SourceError(f"jsonld: HTTP {page.status} for the careers page")
        scan = scan_page(page.text, page.url)
        ours = {"_site": _site(careers_url), "_company_hint": target.company_name}
        seen: set[str] = set()
        for posting in job_postings(scan):
            key = _key(posting, page.url)
            if key not in seen:
                seen.add(key)
                yield RawPosting(data={**posting, "_page_url": page.url, **ours})
        if ctx.max_details == 0:  # only counting: up to 50 more pages, a second apart, can wait (P-077)
            ctx.board_total = len(job_pages(scan, page.url))
            return
        # Lists and filters ("?department=Finance") go last: they took the place of jobs (P-166).
        links = [*job_pages(scan, page.url), *job_links(scan, page.url, MAX_JOB_PAGES)]
        for link in list(dict.fromkeys(links))[:MAX_JOB_PAGES]:
            try:
                job_page = await polite_safe_fetch(ctx.http, link, resolver=ctx.resolver)
            except (SourceError, BlockedURL):
                continue
            if job_page.status != 200:
                continue
            for posting in job_postings(scan_page(job_page.text, job_page.url)):
                key = _key(posting, job_page.url)
                if key not in seen:
                    seen.add(key)
                    yield RawPosting(data={**posting, "_page_url": job_page.url, **ours})

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one JobPosting object."""
        item = raw.data
        page_url = str(item.get("_page_url") or "")
        own = join_link(page_url, str(item.get("url") or "").strip()) or ""  # "/jobs/7" is enough
        url = own if is_web_link(own) else page_url
        posted = parse_iso(_text(item.get("datePosted")))
        salary = salary_of(item.get("baseSalary"))
        remote = "TELECOMMUTE" in str(item.get("jobLocationType") or "").upper()
        employment = item.get("employmentType")
        return NormalizedPosting(
            source=self.id,
            source_job_id=f"{item.get('_site') or _site(page_url)}:{_key(item, page_url)}",
            title=str(item.get("title") or item.get("name") or "").strip(),
            company_name=hiring_company(item) or str(item.get("_company_hint") or ""),
            url=url,
            apply_url=url,
            direct_url=url,
            locations_raw=locations_of(item.get("jobLocation")),
            remote_hint=RemoteType.REMOTE if remote else None,
            employment_type_raw=", ".join(employment) if isinstance(employment, list) else employment,
            posted_claim_at=posted,
            posted_confidence=PostedConfidence.EXACT if posted else None,
            posted_claim_text=_text(item.get("datePosted")) if posted else None,
            valid_through=parse_closing(_text(item.get("validThrough"))),
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            salary_currency=salary.get("currency"),
            salary_period=salary.get("unit"),
            salary_origin=SalaryOrigin.STRUCTURED if salary else None,
            description_html=str(item.get("description") or ""),
            raw={k: v for k, v in item.items() if k != "_company_hint"},
        )


def _text(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _site(careers_url: str) -> str:
    return (urlsplit(careers_url).hostname or "").removeprefix("www.")


def _key(posting: Mapping[str, Any], page_url: str) -> str:
    identifier = posting.get("identifier")
    if isinstance(identifier, dict):
        identifier = identifier.get("value")
    if identifier not in (None, ""):
        return str(identifier)
    basis = f"{posting.get('url') or page_url}|{posting.get('title') or ''}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]


def locations_of(value: Any) -> tuple[str, ...]:
    """A JobPosting's `jobLocation` (one place or a list) -> "City, Region, Country" strings."""
    items = value if isinstance(value, list) else [value]
    places = []
    for item in items:
        address = item.get("address") if isinstance(item, dict) else None
        if isinstance(address, dict):
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            text = join_place(address.get("addressLocality"), address.get("addressRegion"), country)
            if text:
                places.append(text)
    return tuple(dict.fromkeys(places))


def salary_of(value: Any) -> dict[str, Any]:
    """A JobPosting's `baseSalary` -> {min, max, currency, unit}, or {} when it has no numbers."""
    if not isinstance(value, dict):
        return {}
    amount = value.get("value")
    if isinstance(amount, dict):
        low = amount.get("minValue", amount.get("value"))
        high = amount.get("maxValue", amount.get("value"))
        unit = amount.get("unitText") or value.get("unitText")
    else:
        low = high = amount
        unit = value.get("unitText")
    try:
        low_f = float(low) if low is not None else None
        high_f = float(high) if high is not None else None
    except (TypeError, ValueError):
        return {}
    if low_f is None and high_f is None:
        return {}
    return {"min": low_f, "max": high_f, "currency": value.get("currency"), "unit": unit}
