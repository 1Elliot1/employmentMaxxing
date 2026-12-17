"""ATS detection (FR-301): which job board is behind a careers URL?

Order: (1) URL patterns; (2) fetch the page (SSRF-guarded) and look for ATS links, embeds and
inline config; (3) schema.org JobPosting JSON-LD; (4) known-but-unsupported ATSs; else unknown.
`confirm()` then makes one API call to the board and counts its jobs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from employmentmaxxing.clock import Clock
from employmentmaxxing.connectors.base import FetchContext, FetchTarget
from employmentmaxxing.connectors.registry import REGISTRY, get_connector
from employmentmaxxing.errors import BlockedURL, LookupFailed, NotFound, RateLimited, SourceError
from employmentmaxxing.ingest.budget import Budget
from employmentmaxxing.ingest.html_scan import job_postings, scan_page
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.ssrf import Resolver, default_resolver, safe_fetch
from employmentmaxxing.logging import get_logger
from employmentmaxxing.match.ats_urls import UNSUPPORTED_NAMES, parse_ats_board_url, unsupported_ats

log = get_logger(__name__)

UNKNOWN_HINT = 'No supported job board was found there. Try pasting the page\'s "View all jobs" link.'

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
    scan = scan_page(page.text, page.url)
    for candidate in scan.urls:
        board = parse_ats_board_url(candidate)
        if board is not None:
            return Detection(
                board.ats, board.slug, board.board_url, "page", dict(board.meta), page_title=scan.title
            )
    postings = job_postings(scan)
    if postings:
        return Detection(
            "jsonld",
            slug=page.url,
            board_url=page.url,
            confidence="jsonld",
            meta={"careers_url": page.url},
            sample_job_count=len(postings),
        )
    for candidate in scan.urls:
        name = unsupported_ats(candidate)
        if name is not None:
            return Detection(
                f"unsupported:{name}",
                confidence="page",
                message=f"This page uses {UNSUPPORTED_NAMES.get(name, name)}, which isn't supported yet.",
            )
    return Detection("unknown", message=UNKNOWN_HINT, reason=NO_BOARD)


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
