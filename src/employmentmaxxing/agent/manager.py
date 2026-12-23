"""Running the board finder: one run at a time, on its own thread, for the page to poll (D-094).

`run_once` is the whole run (spend record, caps from Settings, the agent loop); the CLI calls it
directly. `BoardFinderManager` runs it in the background for the web page, AT-AGENT-10. Both
refuse to start unless the finder is turned on and an API key is saved (AT-AGENT-01).
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from employmentmaxxing.agent.board_finder import (
    API_BASE_URL,
    FinderResult,
    Limits,
    MessagesClient,
    find_board,
)
from employmentmaxxing.agent.pricing import MODELS, Usage
from employmentmaxxing.agent.spend import finish_run, month_spent_micro_usd, record_usage, start_run
from employmentmaxxing.agent.tools import ToolBox
from employmentmaxxing.errors import InvalidInput
from employmentmaxxing.ingest.detect import NOT_AN_ADDRESS, looks_like_address, normalize_input
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.ssrf import Resolver, default_resolver
from employmentmaxxing.logging import get_logger
from employmentmaxxing.runtime import AppContext

log = get_logger(__name__)

API_KEY = "ANTHROPIC_API_KEY"
CUSTOM_HEADERS = "ANTHROPIC_CUSTOM_HEADERS"
REQUEST_TIMEOUT_S = 120.0
MAX_URL_CHARS = 500

ClientFactory = Callable[[str], MessagesClient]


class SdkMessages:
    """The Anthropic SDK's async Messages API behind the loop's one-method interface."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def create(self, **kwargs: Any) -> Any:
        """Send one request (`client.beta.messages.create`)."""
        return await self._client.beta.messages.create(**kwargs)

    async def aclose(self) -> None:
        """Close the client's connections."""
        await self._client.close()


def make_client(api_key: str, http_client: Any = None) -> SdkMessages:
    """The SDK's async client, built with an explicit key and base URL so nothing in the
    environment (ANTHROPIC_BASE_URL, another key, a saved profile) can change where it goes or who
    pays. No automatic retries: a call that times out may still be billed, so the run stops there."""
    from anthropic import AsyncAnthropic  # loaded only when a run starts; most users never need it

    # P-140: headers named here would be sent in place of ours, the key included. The SDK reads them
    # only while it's being built.
    extra = os.environ.pop(CUSTOM_HEADERS, None)
    try:
        return SdkMessages(
            AsyncAnthropic(
                api_key=api_key,
                base_url=API_BASE_URL,
                max_retries=0,
                timeout=REQUEST_TIMEOUT_S,
                http_client=http_client,
            )
        )
    finally:
        if extra is not None:
            os.environ[CUSTOM_HEADERS] = extra


def finder_ready(ctx: AppContext) -> bool:
    """True when the finder is turned on and an API key is saved."""
    return ctx.settings.board_finder_enabled and bool(ctx.secrets.get(API_KEY))


def limits_for(ctx: AppContext) -> Limits:
    """The caps from Settings (the run cap is never above the month's)."""
    month = ctx.settings.board_finder_monthly_cents * 10_000
    run = min(ctx.settings.board_finder_run_cents * 10_000, month)
    return Limits(run_cap_micro_usd=run, month_cap_micro_usd=month)


def clean_start_url(text: str) -> str:
    """The careers-page address to start from, or InvalidInput with a plain message."""
    url = normalize_input(text)
    if len(url) > MAX_URL_CHARS or not looks_like_address(url):
        raise InvalidInput(NOT_AN_ADDRESS, "url")
    return url


async def run_once(
    ctx: AppContext,
    url: str,
    *,
    http: HttpClient,
    client_factory: ClientFactory = make_client,
    resolver: Resolver = default_resolver,
    on_progress: Callable[[ToolBox, Usage], None] | None = None,
    start_note: str | None = None,
) -> FinderResult:
    """One whole run: refuse unless ready, record it, run the agent within the caps, record the end.
    `start_note` says why detection failed (a key of `board_finder.START_NOTES`)."""
    if not finder_ready(ctx):
        raise InvalidInput("Turn on the Claude board finder and save an API key in Settings first.", "url")
    start = clean_start_url(url)
    model = (
        ctx.settings.board_finder_model if ctx.settings.board_finder_model in MODELS else "claude-opus-5-5"
    )
    toolbox = ToolBox(start, http, ctx.clock, resolver=resolver)
    run_id = start_run(ctx, start, model)
    usage_so_far = Usage()

    def record(usage: Usage, calls: int) -> None:
        nonlocal usage_so_far
        usage_so_far = usage
        record_usage(ctx, run_id, usage, calls)
        if on_progress is not None:
            on_progress(toolbox, usage)

    def step() -> None:
        if on_progress is not None:
            on_progress(toolbox, usage_so_far)

    outcome, board_url = "api_error", None
    client: MessagesClient | None = None
    try:
        client = client_factory(ctx.secrets[API_KEY])
        result = await find_board(
            start,
            client=client,
            model=model,
            toolbox=toolbox,
            limits=limits_for(ctx),
            month_spent=lambda: month_spent_micro_usd(ctx),
            record=record,
            on_step=step,
            start_note=start_note,
        )
        outcome = result.outcome
        board_url = result.board.detection.board_url if result.board else None
        return result
    finally:
        finish_run(ctx, run_id, outcome, board_url)
        closer = getattr(client, "aclose", None) if client is not None else None
        if closer is not None:
            await closer()
        log.info(
            "board finder run finished",
            extra={"outcome": outcome, "model": model, "cost_micro_usd": usage_so_far.cost_micro_usd},
        )


@dataclass
class FinderState:
    """What the page shows while a run goes and after it ends."""

    running: bool = False
    url: str = ""
    steps: list[str] = field(default_factory=list)
    cost_micro_usd: int = 0
    result: FinderResult | None = None
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class BoardFinderManager:
    """Runs one board search at a time on its own thread and keeps its progress for polling."""

    def __init__(
        self,
        ctx: AppContext,
        http_factory: Callable[[], HttpClient],
        resolver: Resolver | None = None,
        client_factory: ClientFactory = make_client,
    ) -> None:
        self.ctx = ctx
        self.http_factory = http_factory
        self.resolver = resolver or default_resolver
        self.client_factory = client_factory
        self._lock = threading.Lock()
        self._state = FinderState()
        self._thread: threading.Thread | None = None

    def start(self, url: str, start_note: str | None = None) -> bool:
        """Begin a run for this careers page. False when one is already running. Raises
        InvalidInput when the finder isn't ready or the address isn't one. `start_note` says why
        detection failed; only the keys of `board_finder.START_NOTES` have any effect."""
        if not finder_ready(self.ctx):
            raise InvalidInput(
                "Turn on the Claude board finder and save an API key in Settings first.", "url"
            )
        start = clean_start_url(url)
        with self._lock:
            if self._state.running:
                return False
            self._state = FinderState(running=True, url=start, started_at=self.ctx.clock.now())
            self._thread = threading.Thread(
                target=self._run,
                args=(start, start_note),
                name="employmentmaxxing-board-finder",
                daemon=True,
            )
            self._thread.start()
        return True

    def snapshot(self) -> FinderState:
        """A copy of the current state."""
        with self._lock:
            return replace(self._state, steps=list(self._state.steps))

    def is_running(self) -> bool:
        """True while a run is going."""
        with self._lock:
            return self._state.running

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the current run is done (tests). True when nothing is running any more."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return not self.is_running()

    def _progress(self, toolbox: ToolBox, usage: Usage) -> None:
        with self._lock:
            self._state.steps = list(toolbox.steps)
            self._state.cost_micro_usd = usage.cost_micro_usd

    def _run(self, url: str, start_note: str | None = None) -> None:
        result: FinderResult | None = None
        error: str | None = None
        try:
            result = asyncio.run(self._search(url, start_note))
        except InvalidInput as exc:
            error = str(exc)
        except Exception as exc:  # the thread must always report back, whatever went wrong
            log.exception("board finder failed")
            error = f"The search stopped: {type(exc).__name__}. Details are in the log."
        with self._lock:
            self._state.running = False
            self._state.finished_at = self.ctx.clock.now()
            self._state.result = result
            self._state.error = error
            if result is not None:
                self._state.steps = list(result.steps)
                self._state.cost_micro_usd = result.usage.cost_micro_usd

    async def _search(self, url: str, start_note: str | None = None) -> FinderResult:
        http = self.http_factory()
        try:
            return await run_once(
                self.ctx,
                url,
                http=http,
                client_factory=self.client_factory,
                resolver=self.resolver,
                on_progress=self._progress,
                start_note=start_note,
            )
        finally:
            await http.aclose()
