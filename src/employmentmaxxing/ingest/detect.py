"""ATS detection (FR-301): which job board is behind a careers URL?

Order: (1) URL patterns; (2) fetch the page (SSRF-guarded) and look for ATS links, embeds and
inline config; (3) schema.org JobPosting JSON-LD; (4) known-but-unsupported ATSs; (5) the same on the
careers pages it links to, a few pages at most, so a company's website is enough (ROADMAP item 1);
else unknown. `confirm()` then makes one API call to the board and counts its jobs.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from employmentmaxxing.clock import Clock
from employmentmaxxing.connectors.base import FetchContext, FetchTarget
from employmentmaxxing.connectors.registry import REGISTRY, get_connector
from employmentmaxxing.errors import BlockedURL, LookupFailed, NotFound, RateLimited, SourceError
from employmentmaxxing.ingest.budget import Budget
from employmentmaxxing.ingest.careers_links import careers_links, job_pages, link_key
from employmentmaxxing.ingest.html_scan import PageScan, hiring_company, job_postings, scan_page
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.ssrf import FetchedPage, Resolver, default_resolver, safe_fetch
from employmentmaxxing.logging import get_logger
from employmentmaxxing.match.ats_urls import UNSUPPORTED_NAMES, parse_ats_board_url, unsupported_ats
from employmentmaxxing.match.board_names import looks_like, site_names, slug_names

log = get_logger(__name__)

UNKNOWN_HINT = (
    "No supported job board was found there. Try pasting the address of its careers page, or that "
    'page\'s "View all jobs" link.'
)
FOLLOWED_HINT = (
    "No supported job board was found there, or on the careers pages it links to. Try pasting the "
    '"View all jobs" link.'
)

MAX_FOLLOWED = 4  # careers pages opened after the first page, at most (and then one job's page)
FOLLOW_SECONDS = 25.0  # and for how long, in all

# Why detection found no board (`Detection.reason`). The board finder can still help after the first
# three: it can build likely board links from the company's name (P-021). The rest it can't help with.
NO_BOARD = "no_board"  # the page opened and showed no supported board
PAGE_ERROR = "page_error"  # the page answered with an HTTP error (403, 404, 429...)
UNREACHABLE = "unreachable"  # the host has no address, or the connection failed


@dataclass(frozen=True)
class Detection:
    """What detection found. `ats_type` is a connector id, "unsupported:<name>" or "unknown"."""

    ats_type: str
    slug: str | None = None
    board_url: str | None = None
    confidence: str = "none"  # url | page | jsonld | none
    meta: dict[str, Any] = field(default_factory=dict)
    sample_job_count: int | None = None
    message: str = ""
    reason: str = ""  # NO_BOARD, PAGE_ERROR or UNREACHABLE when nothing was found; else empty
    page_title: str = ""  # the careers page's title, when the board was found on it
    company: str = ""  # the employer the page's own job data names, when every job there agrees
    found_on: str = ""  # the careers page it was found on, when that isn't the page that was asked for

    @property
    def supported(self) -> bool:
        """True when a connector can fetch this board."""
        return self.ats_type in REGISTRY and bool(self.slug)

    def as_dict(self) -> dict[str, Any]:
        """FR-301 result shape: ats_type, slug, board_url, confidence, sample_job_count (+ message)."""
        return {
            "ats_type": self.ats_type,
            "slug": self.slug,
            "board_url": self.board_url,
            "confidence": self.confidence,
            "sample_job_count": self.sample_job_count,
            "meta": self.meta,
            "message": self.message,
        }


def normalize_input(url: str) -> str:
    """Accept "boards.greenhouse.io/acme" as well as full URLs."""
    text = url.strip()
    if text and "://" not in text:
        text = "https://" + text
    return text


NOT_AN_ADDRESS = "That doesn't look like a web address. Paste the full link, like https://acme.com/careers."


def looks_like_address(url: str) -> bool:
    """True for something with a host name such as `acme.com` (no spaces). Checked before any
    network lookup, so typing a company name gets a plain hint instead of a DNS error (P-014)."""
    text = url.strip()
    if not text or any(ch.isspace() for ch in text):
        return False
    try:
        parts = urlsplit(normalize_input(text))
        host = parts.hostname or ""
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and "." in host.strip(".")


def detect_url(url: str) -> Detection | None:
    """Step 1 only: recognize the URL itself. Pure, no network."""
    board = parse_ats_board_url(url)
    if board is not None:
        return Detection(board.ats, board.slug, board.board_url, "url", dict(board.meta))
    unsupported = unsupported_ats(url)
    if unsupported is not None:
        return Detection(
            f"unsupported:{unsupported}",
            confidence="url",
            message=f"That job board runs on {UNSUPPORTED_NAMES.get(unsupported, unsupported)}, which "
            "isn't supported yet.",
        )
    return None


@dataclass(frozen=True)
class _Look:
    """What one page showed: a result (None: no board), and whether it's surely this company's."""

    page: FetchedPage
    scan: PageScan
    found: Detection | None = None
    sure: bool = False


def _look(page: FetchedPage, start: str) -> _Look:
    """Read one page. `start` is the address the user gave: its name is what a board is compared with."""
    scan = scan_page(page.text, page.url)
    addresses = [page.url, *scan.urls]  # a careers address that redirects to the board counts too
    boards = {(b.ats, b.slug): b for b in map(parse_ats_board_url, addresses) if b is not None}
    if boards:
        names = site_names(start, scan.title)
        own = next((b for b in boards.values() if looks_like(slug_names(b.slug), names)), None)
        board = own or next(iter(boards.values()))
        found = Detection(
            board.ats, board.slug, board.board_url, "page", dict(board.meta), page_title=scan.title
        )
        return _Look(page, scan, found, own is not None)
    postings = job_postings(scan)
    if postings:
        meta = {"careers_url": page.url}
        employers = {hiring_company(posting) for posting in postings}
        found = Detection(
            "jsonld",
            page.url,
            page.url,
            "jsonld",
            meta,
            sample_job_count=len(postings),
            company=employers.pop() if len(employers) == 1 else "",
        )
        return _Look(page, scan, found, True)
    name = next(filter(None, map(unsupported_ats, addresses)), None)
    if name is not None:
        label = UNSUPPORTED_NAMES.get(name, name)
        message = f"This page uses {label}, which isn't supported yet."
        found = Detection(f"unsupported:{name}", confidence="page", message=message)
        return _Look(page, scan, found, True)
    return _Look(page, scan)


async def detect(url: str, http: HttpClient, *, resolver: Resolver = default_resolver) -> Detection:
    """Full detection. Never raises for bad input: problems come back in `message`."""
    if not looks_like_address(url):
        return Detection("unknown", message=NOT_AN_ADDRESS)
    target = normalize_input(url)
    found = detect_url(target)
    if found is not None:
        return found
    try:
        page = await safe_fetch(http, target, resolver=resolver)
    except LookupFailed as exc:
        return Detection("unknown", message=f"Couldn't open that address: {exc}.", reason=UNREACHABLE)
    except BlockedURL as exc:
        return Detection("unknown", message=f"Couldn't open that address: {exc}.")
    except SourceError as exc:
        return Detection("unknown", message=f"Couldn't open that address: {exc}.", reason=UNREACHABLE)
    if page.status >= 400:
        return Detection(
            "unknown", message=f"That page answered with an error (HTTP {page.status}).", reason=PAGE_ERROR
        )
    first = await asyncio.to_thread(_look, page, target)  # a huge page mustn't freeze the app (P-127)
    if first.found is not None and first.sure:
        return first.found
    return await _follow(first, target, http, resolver)


async def _follow(first: _Look, start: str, http: HttpClient, resolver: Resolver) -> Detection:
    """Look on the careers pages the site links to, likeliest first and deeper before wider, then on
    one job's own page, which often names the board when the list of jobs doesn't.

    A board that may be another company's (P-038) doesn't end the search: it's used, with the usual
    warning, only when nothing better turns up.
    """
    looks = [first]
    seen = {link_key(start), link_key(first.page.url)}

    async def look_at(link: str) -> _Look | None:
        seen.add(link_key(link))
        try:
            page = await safe_fetch(http, link, resolver=resolver)
        except (BlockedURL, SourceError) as exc:
            log.info("couldn't open a careers link (%s)", type(exc).__name__)
            return None
        seen.add(link_key(page.url))
        return await asyncio.to_thread(_look, page, start) if page.status < 400 else None

    try:
        async with asyncio.timeout(FOLLOW_SECONDS):
            queue = careers_links(first.scan, first.page.url, start)
            opened = 0
            while queue and opened < MAX_FOLLOWED:
                link = queue.pop(0)
                if link_key(link) in seen:
                    continue
                opened += 1
                look = await look_at(link)
                if look is None:
                    continue
                found = look.found if look.sure else None
                # A system without support ends the search too, unless some board was found already.
                if found is not None and (found.supported or not any(one.found for one in looks)):
                    return replace(found, found_on=look.page.url)
                looks.append(look)
                queue = careers_links(look.scan, look.page.url, start) + queue
            listing = max(reversed(looks), key=lambda one: len(job_pages(one.scan, one.page.url)))
            jobs = [j for j in job_pages(listing.scan, listing.page.url) if link_key(j) not in seen]
            job = await look_at(jobs[len(jobs) // 2]) if jobs else None
            # A system without support isn't an answer here: "job" links can lead to other pages too.
            if job is not None and job.found is not None and job.found.supported:
                if job.sure:
                    return _from_job_page(job.found, job.page.url, listing)
                looks.append(job)
    except TimeoutError:
        log.info("stopped following careers links after %s s", FOLLOW_SECONDS)
    for look in looks:
        if look.found is not None:
            return look.found if look is first else replace(look.found, found_on=look.page.url)
    message = FOLLOWED_HINT if len(looks) > 1 else UNKNOWN_HINT
    return Detection("unknown", message=message, reason=NO_BOARD)


def _from_job_page(found: Detection, job_url: str, listing: _Look) -> Detection:
    """What one job's page showed. When it's the job's own data, the page that lists the jobs is what
    gets watched, not that job."""
    if found.ats_type != "jsonld":
        return replace(found, found_on=job_url)
    url = listing.page.url
    count = len(job_pages(listing.scan, url))
    return replace(
        found, slug=url, board_url=url, meta={"careers_url": url}, sample_job_count=count, found_on=url
    )


async def confirm(
    detection: Detection, http: HttpClient, clock: Clock, *, resolver: Resolver | None = None
) -> tuple[int, str | None]:
    """One fetch of the board's first page: (job count, company name if the board says it).

    Raises NotFound when the board doesn't exist, SourceError/RateLimited for other failures.
    """
    connector = get_connector(detection.ats_type)
    target = FetchTarget.board(str(detection.slug), meta=detection.meta)
    budget = Budget(connector.id)
    ctx = FetchContext(
        http=http.for_source(connector.id, connector.policy, budget),
        budget=budget,
        clock=clock,
        logger=log,
        window_start=clock.now() - timedelta(days=30),
        max_pages=1,
        max_details=0,
        resolver=resolver,
    )
    count, name = 0, None
    async for raw in connector.fetch(target, ctx):
        count += 1
        if name is None:
            company = raw.data.get("company_name") or raw.data.get("_company_hint")
            if isinstance(raw.data.get("company"), dict):
                company = raw.data["company"].get("name") or company
            # A connector without a name to go on repeats the slug: leave that to the caller's tidier name.
            name = str(company) if company and str(company) != detection.slug else None
    if name is None:  # an empty board, or one whose jobs don't name the company (Ashby: P-040)
        try:
            name = await connector.board_name(target, ctx)
        except NotFound:
            if count == 0:
                raise  # an empty list that proves nothing, and no such company (SmartRecruiters: P-041)
            log.info("couldn't read the board's name (NotFound)")
        except (SourceError, RateLimited) as exc:
            log.info("couldn't read the board's name (%s)", type(exc).__name__)
    return max(count, ctx.board_total or 0), name
