"""Add many companies at once: paste careers links, one per line (FR-301 in bulk).

Each link goes through the same steps as adding one company (detect the board, confirm it with one
request, save and watch it), one link after another so job boards aren't hammered. A link whose
board is already watched is reported without any request. From the web page the work runs on its
own thread, like a refresh, and the page polls for progress; when the list is done the new companies'
boards are fetched at once (P-046). The CLI runs it directly.
"""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import datetime

from sqlalchemy import select

from employmentmaxxing.companies import add_company
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import Company
from employmentmaxxing.ingest.detect import detect_url, normalize_input
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.ssrf import Resolver, default_resolver
from employmentmaxxing.logging import get_logger
from employmentmaxxing.runtime import AppContext

log = get_logger(__name__)

MAX_LINKS = 100
# A web address in a line: "https://..." or a bare "acme.com/careers" (text around it is ignored).
_LINK = re.compile(r"https?://\S+|(?<![@\w.-])(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?", re.IGNORECASE)

STATUS_LABELS = {
    "waiting": "Waiting",
    "checking": "Checking...",
    "added": "Watching",
    "already": "Already watched",
    "unsupported": "Not supported yet",
    "failed": "Not added",
}


@dataclass(frozen=True)
class ParsedLinks:
    """The links found in pasted text, in order and without repeats, plus lines that weren't links."""

    urls: list[str]
    problems: list[str]


def parse_links(text: str) -> ParsedLinks:
    """One link per line. Blank lines and lines starting with # are skipped; repeats are dropped."""
    urls: list[str] = []
    problems: list[str] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _LINK.search(line)
        if match is None:
            problems.append(f'Line {number}: "{line[:60]}" doesn\'t look like a web address.')
            continue
        url = match.group(0).rstrip(".,;:)]>\"'")
        key = normalize_input(url).lower().rstrip("/")
        if key in seen:
            continue
        if len(urls) >= MAX_LINKS:
            problems.append(
                f"Only the first {MAX_LINKS} links are checked; line {number} and later were skipped."
            )
            break
        seen.add(key)
        urls.append(url)
    return ParsedLinks(urls, problems)


@dataclass
class BulkItem:
    """One link and what happened to it."""

    url: str
    status: str = "waiting"  # waiting | checking | added | already | unsupported | failed
    message: str = ""
    company: str | None = None
    source: str | None = None  # the board's display name, e.g. "Greenhouse"
    jobs: int | None = None
    warning: str | None = None  # P-038: the board's name doesn't look like the careers page's
    company_id: int | None = None

    @property
    def label(self) -> str:
        """The status in words."""
        return STATUS_LABELS.get(self.status, self.status)


def _already_watched(ctx: AppContext, url: str) -> BulkItem | None:
    """A link to a board that is already watched, recognised from the address alone."""
    found = detect_url(normalize_input(url))
    if found is None or not found.supported:
        return None
    with ctx.session_factory() as session:
        company = session.scalar(
            select(Company).where(Company.ats_type == found.ats_type, Company.ats_slug == found.slug)
        )
        if company is None or not company.watched:
            return None
        name = company.name
    display = REGISTRY[found.ats_type].policy.display_name
    return BulkItem(url, "already", f"{name} on {display} is already watched.", name, display)


async def add_one(
    ctx: AppContext, url: str, http: HttpClient, *, resolver: Resolver = default_resolver
) -> BulkItem:
    """Add one link from a list. Never raises: whatever happens is reported on the item."""
    known = _already_watched(ctx, url)
    if known is not None:
        return known
    try:
        result = await add_company(ctx, url, http, resolver=resolver)
    except Exception:  # one bad link must not stop the rest of the list
        log.exception("bulk add: unexpected error for one link")
        return BulkItem(url, "failed", "Something went wrong checking this link. Details are in the log.")
    detection = result.detection
    source = REGISTRY[detection.ats_type].policy.display_name if detection.supported else None
    if result.ok:
        return BulkItem(
            url,
            "added",
            result.message,
            result.company_name,
            source,
            result.job_count,
            result.name_warning,
            result.company_id,
        )
    if detection.ats_type.startswith("unsupported:"):
        return BulkItem(url, "unsupported", result.message)
    return BulkItem(url, "failed", result.message, source=source)


@dataclass
class BulkState:
    """Progress of the current (or last) list."""

    running: bool = False
    items: list[BulkItem] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    fetch: str | None = None  # P-046: "started" or "queued" once the new companies' jobs were asked for

    def count(self, *statuses: str) -> int:
        """How many links ended in any of these statuses."""
        return sum(1 for item in self.items if item.status in statuses)

    @property
    def done(self) -> int:
        """Links finished so far."""
        return sum(1 for item in self.items if item.status not in ("waiting", "checking"))


class BulkAddManager:
    """Runs one list at a time on its own thread and keeps its progress for the page to poll."""

    def __init__(
        self,
        ctx: AppContext,
        http_factory: Callable[[], HttpClient],
        resolver: Resolver | None = None,
        *,
        on_added: Callable[[Collection[int]], bool] | None = None,
    ) -> None:
        self.ctx = ctx
        self.http_factory = http_factory
        self.resolver = resolver or default_resolver
        # P-046: called with the new companies when a list is done; True if their boards are being
        # fetched now, False if that waits for the refresh that's running (RefreshManager.fetch_companies).
        self.on_added = on_added
        self._lock = threading.Lock()
        self._state = BulkState()
        self._thread: threading.Thread | None = None

    def start(self, parsed: ParsedLinks) -> bool:
        """Begin checking these links. False when a list is already being checked."""
        with self._lock:
            if self._state.running:
                return False
            self._state = BulkState(
                running=bool(parsed.urls),
                items=[BulkItem(url) for url in parsed.urls],
                problems=list(parsed.problems),
                started_at=self.ctx.clock.now(),
            )
            if not parsed.urls:
                self._state.finished_at = self._state.started_at
                return True
            self._thread = threading.Thread(
                target=self._run, args=(list(parsed.urls),), name="employmentmaxxing-bulk-add", daemon=True
            )
            self._thread.start()
        return True

    def snapshot(self) -> BulkState:
        """A copy of the current state."""
        with self._lock:
            state = self._state
            return replace(
                state, items=[replace(item) for item in state.items], problems=list(state.problems)
            )

    def is_running(self) -> bool:
        """True while a list is being checked."""
        with self._lock:
            return self._state.running

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the current list is done (tests). True when nothing is running any more."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return not self.is_running()

    def _run(self, urls: list[str]) -> None:
        error: str | None = None
        try:
            asyncio.run(self._add_all(urls))
        except Exception as exc:  # the thread must always report back, whatever went wrong
            log.exception("bulk add failed")
            error = f"Checking stopped early: {type(exc).__name__}. Details are in the log."
        fetch = self._fetch_added()
        with self._lock:
            self._state.fetch = fetch
            for item in self._state.items:
                if item.status in ("waiting", "checking"):
                    item.status, item.message = "failed", "Not checked."
            self._state.running = False
            self._state.finished_at = self.ctx.clock.now()
            self._state.error = error

    def _fetch_added(self) -> str | None:
        """Ask for the new companies' jobs now, so they don't wait for the next refresh (P-046). Not
        for those whose site is turning the app away: nobody could count their jobs (D-121)."""
        with self._lock:
            added = [item for item in self._state.items if item.jobs is not None]
            ids = [item.company_id for item in added if item.company_id is not None]
        if not ids or self.on_added is None:
            return None
        try:
            return "started" if self.on_added(ids) else "queued"
        except Exception:  # the list itself is done; the next refresh still gets their jobs
            log.exception("bulk add: couldn't start fetching the new companies' jobs")
            return None

    async def _add_all(self, urls: list[str]) -> None:
        http = self.http_factory()
        try:
            for index, url in enumerate(urls):
                with self._lock:
                    self._state.items[index].status = "checking"
                item = await add_one(self.ctx, url, http, resolver=self.resolver)
                with self._lock:
                    self._state.items[index] = item
        finally:
            await http.aclose()
