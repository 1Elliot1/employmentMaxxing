"""Background refreshes started from the UI, with live per-source progress (FR-207).

A refresh runs on its own thread with its own event loop, so the web server stays responsive and
nothing depends on the server's loop staying alive. Only one refresh runs at a time (FR-208).
The UI polls `snapshot()` every 2 s.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import datetime

from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.orchestrator import Orchestrator, RunResult
from employmentmaxxing.ingest.ssrf import Resolver
from employmentmaxxing.logging import get_logger
from employmentmaxxing.runtime import AppContext

log = get_logger(__name__)


@dataclass
class SourceProgress:
    """How far one source has got in the current refresh."""

    source: str
    planned: int = 0
    done: int = 0
    ok: int = 0
    failed: int = 0
    skipped: int = 0
    new: int = 0

    @property
    def status(self) -> str:
        """running, ok, partial, failed or skipped."""
        if self.done < self.planned:
            return "running"
        if self.failed and not self.ok:
            return "failed"
        if self.failed:
            return "partial"
        if self.ok:
            return "ok"
        return "skipped"


@dataclass
class RefreshState:
    """A copy of the manager's state, safe to render."""

    running: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    sources: dict[str, SourceProgress] = field(default_factory=dict)
    requested: tuple[str, ...] | None = None
    error: str | None = None

    @property
    def planned(self) -> int:
        """Targets planned across sources."""
        return sum(max(p.planned, p.done) for p in self.sources.values())

    @property
    def done(self) -> int:
        """Targets finished across sources."""
        return sum(p.done for p in self.sources.values())


class RefreshManager:
    """Starts refreshes and records their progress (implements the orchestrator's ProgressListener)."""

    def __init__(
        self,
        ctx: AppContext,
        http_factory: Callable[[], HttpClient],
        resolver: Resolver | None = None,
    ) -> None:
        self.ctx = ctx
        self.http_factory = http_factory
        self.resolver = resolver
        self._lock = threading.Lock()
        self._state = RefreshState()
        self._thread: threading.Thread | None = None

    def start(self, sources: Collection[str] | None = None) -> bool:
        """Begin a refresh (all enabled sources, or just these). False if one is already running."""
        with self._lock:
            if self._state.running:
                return False
            self._state = RefreshState(
                running=True,
                started_at=self.ctx.clock.now(),
                requested=tuple(sources) if sources is not None else None,
            )
            self._thread = threading.Thread(
                target=self._run, args=(sources,), name="employmentmaxxing-refresh", daemon=True
            )
            self._thread.start()
        return True

    def is_running(self) -> bool:
        """True while a refresh runs (the scheduler skips its tick then, FR-208)."""
        with self._lock:
            return self._state.running

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the current refresh ends (tests). True when nothing is running any more."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return not self.snapshot().running

    def snapshot(self) -> RefreshState:
        """A copy of the current state."""
        with self._lock:
            state = self._state
            return replace(state, sources={k: replace(v) for k, v in state.sources.items()})

    # ProgressListener -------------------------------------------------------------------------

    def planned(self, source: str, targets: int) -> None:
        """A source is about to run `targets` targets."""
        with self._lock:
            self._progress(source).planned += targets

    def finished(self, run: RunResult) -> None:
        """One target finished."""
        with self._lock:
            progress = self._progress(run.source)
            progress.done += 1
            progress.new += run.new
            if run.status in ("ok", "partial"):
                progress.ok += 1
            elif run.status == "skipped":
                progress.skipped += 1
            else:
                progress.failed += 1

    # internals --------------------------------------------------------------------------------

    def _progress(self, source: str) -> SourceProgress:
        return self._state.sources.setdefault(source, SourceProgress(source))

    def _run(self, sources: Collection[str] | None) -> None:
        error: str | None = None
        try:
            asyncio.run(self._refresh(sources))
        except Exception as exc:  # the thread must always report back, whatever went wrong
            log.exception("refresh failed")
            error = f"The refresh stopped early: {type(exc).__name__}. Details are in the log."
        with self._lock:
            self._state.running = False
            self._state.finished_at = self.ctx.clock.now()
            self._state.error = error

    async def _refresh(self, sources: Collection[str] | None) -> None:
        http = self.http_factory()
        try:
            orchestrator = Orchestrator(self.ctx, http, resolver=self.resolver, listener=self)
            await orchestrator.refresh(sources=sources)
        finally:
            await http.aclose()
