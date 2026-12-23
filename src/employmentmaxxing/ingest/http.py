"""The shared HTTP client for job sources (NFR-POL-1..3, FR-206).

- Per-host concurrency (never above 2) and minimum spacing between request starts.
- Retries: 3 retries after the first try, backing off 1 s, 2 s, 4 s (plus jitter) on 429, 5xx,
  timeouts and connection errors. `Retry-After` up to 10 minutes is honored; longer means
  `RateLimited`, so the orchestrator can set a cooldown and move on.
- A bot check ends it at once (`BotCheck`): no retry, and this client asks that source nothing more.
- Conditional GETs: ETag / Last-Modified are remembered per URL, and a 304 replays the last body.
- Every real request spends one call from the source's budget, retries included.
- Logs carry the URL with secret-looking query parameters redacted. httpx's own logger is muted.
"""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import getproxies

import httpx

from employmentmaxxing.clock import Clock, SystemClock
from employmentmaxxing.errors import BlockedURL, BotCheck, RateLimited, SourceError
from employmentmaxxing.ingest.addresses import PublicOnlyBackend
from employmentmaxxing.ingest.budget import Budget
from employmentmaxxing.logging import get_logger

if TYPE_CHECKING:
    from employmentmaxxing.connectors.base import ConnectorPolicy

log = get_logger(__name__)

MAX_HOST_CONCURRENCY = 2
BACKOFF_SECONDS = (1.0, 2.0, 4.0)
MAX_RETRY_AFTER_SECONDS = 600.0
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
CACHE_ENTRIES = 256
CACHE_MAX_BYTES = 8 * 1024 * 1024
_SECRET_PARAM = re.compile(r"(?i)key|token|secret|auth|app_id|password|signature")

Sleep = Callable[[float], Awaitable[None]]


def is_bot_check(response: httpx.Response) -> bool:
    """Whether the answer is a page that only a web browser gets past. Cloudflare, which guards
    Workday's boards, marks such an answer with this header, whatever its status."""
    return str(response.headers.get("cf-mitigated", "")).strip().lower() == "challenge"


def redact_url(url: str) -> str:
    """The URL with secret-looking query values replaced by `<redacted>` (safe to log)."""
    parts = urlsplit(url)
    if not parts.query:
        return url
    query = [(k, "<redacted>" if _SECRET_PARAM.search(k) else v) for k, v in parse_qsl(parts.query, True)]
    return urlunsplit(parts._replace(query=urlencode(query, safe="<>")))


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Retry-After as seconds: a number of seconds or an HTTP date. Unparseable -> None."""
    if not value:
        return None
    text = value.strip()
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max((when - now).total_seconds(), 0.0)


def public_only_transport() -> httpx.AsyncHTTPTransport:
    """The usual connections, but only ever to addresses on the public internet (NFR-SEC-5, D-119)."""
    transport = httpx.AsyncHTTPTransport()
    pool = transport._pool
    pool._network_backend = PublicOnlyBackend(pool._network_backend)
    return transport


def is_own_address(url: httpx.URL, hosts: Iterable[str]) -> bool:
    """Whether a request goes to one of a source's declared hosts ("*.x.com": any host under x.com)."""
    host = url.host.lower()
    known = any(host.endswith(own[1:]) if own.startswith("*.") else host == own for own in hosts)
    return known and url.scheme == "https" and url.port is None


@dataclass
class HostLimiter:
    """Caps concurrent requests to one host and spaces out their start times."""

    concurrency: int
    spacing: float
    semaphore: asyncio.Semaphore = field(init=False)
    lock: asyncio.Lock = field(init=False, default_factory=asyncio.Lock)
    last_start: float = float("-inf")
    in_flight: int = 0
    max_in_flight: int = 0

    def __post_init__(self) -> None:
        self.concurrency = max(1, min(self.concurrency, MAX_HOST_CONCURRENCY))
        self.semaphore = asyncio.Semaphore(self.concurrency)

    async def acquire(self, sleep: Sleep, monotonic: Callable[[], float]) -> None:
        """Wait for a slot, then for the spacing since the previous start on this host."""
        await self.semaphore.acquire()
        async with self.lock:
            wait = self.last_start + self.spacing - monotonic()
            if wait > 0:
                await sleep(wait)
            self.last_start = monotonic()
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)

    def release(self) -> None:
        """Free the slot."""
        self.in_flight -= 1
        self.semaphore.release()


@dataclass(frozen=True)
class _Cached:
    etag: str | None
    last_modified: str | None
    headers: list[tuple[str, str]]
    content: bytes


class HttpClient:
    """One per process (or per refresh). Wraps httpx.AsyncClient with the politeness rules."""

    def __init__(
        self,
        *,
        user_agent: str,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
        sleep: Sleep = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Clock | None = None,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        if transport is None and not getproxies():  # behind a proxy, the proxy looks names up
            transport = public_only_transport()
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json, application/xml;q=0.9, */*;q=0.8",
            },
        )
        self.sleep = sleep
        self.monotonic = monotonic
        self.clock: Clock = clock or SystemClock()
        self.jitter = jitter
        self.limiters: dict[str, HostLimiter] = {}
        self.refused: set[str] = set()  # sources whose bot check stopped us: not asked again (D-121)
        self._cache: OrderedDict[str, _Cached] = OrderedDict()

    async def aclose(self) -> None:
        """Close connections."""
        await self._client.aclose()

    async def __aenter__(self) -> HttpClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def limiter(self, host: str, concurrency: int, spacing: float) -> HostLimiter:
        """The limiter for `host`, created with the first caller's policy."""
        if host not in self.limiters:
            self.limiters[host] = HostLimiter(concurrency=concurrency, spacing=spacing)
        return self.limiters[host]

    def for_source(self, source: str, policy: ConnectorPolicy, budget: Budget) -> SourceHttp:
        """A view of this client bound to one source's policy and budget."""
        return SourceHttp(self, source, policy, budget)

    def _remember(self, url: str, response: httpx.Response) -> None:
        etag, modified = response.headers.get("etag"), response.headers.get("last-modified")
        if not (etag or modified) or len(response.content) > CACHE_MAX_BYTES:
            return
        self._cache[url] = _Cached(etag, modified, list(response.headers.items()), response.content)
        self._cache.move_to_end(url)
        while len(self._cache) > CACHE_ENTRIES:
            self._cache.popitem(last=False)

    def _conditional_headers(self, url: str) -> dict[str, str]:
        cached = self._cache.get(url)
        if cached is None:
            return {}
        headers = {}
        if cached.etag:
            headers["If-None-Match"] = cached.etag
        if cached.last_modified:
            headers["If-Modified-Since"] = cached.last_modified
        return headers

    def _replay(self, url: str, request: httpx.Request) -> httpx.Response:
        cached = self._cache[url]
        return httpx.Response(200, headers=cached.headers, content=cached.content, request=request)

    def stream(self, method: str, url: str, *, timeout: float) -> AbstractAsyncContextManager[httpx.Response]:
        """Raw streaming request (no retries): used by the SSRF-guarded fetcher."""
        return self._client.stream(method, url, timeout=timeout)

    async def send(self, request: httpx.Request) -> httpx.Response:
        """Send one request (no retries, no limits): used by SourceHttp."""
        return await self._client.send(request)

    def build_request(self, method: str, url: str, **kwargs: Any) -> httpx.Request:
        """Build a request with the shared headers."""
        return self._client.build_request(method, url, **kwargs)


class SourceHttp:
    """The HTTP view a connector sees: retries, rate limits, budget and ETags for one source."""

    def __init__(self, client: HttpClient, source: str, policy: ConnectorPolicy, budget: Budget) -> None:
        self.client = client
        self.source = source
        self.policy = policy
        self.budget = budget
        self.calls = 0

    def _delay(self, attempt: int) -> float:
        return BACKOFF_SECONDS[attempt] * (1 + 0.25 * self.client.jitter())

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
        conditional: bool = True,
    ) -> httpx.Response:
        """Send with retries. Returns any non-retryable response (the caller checks 404 etc.).

        Raises BotCheck (it only lets browsers in), RateLimited (429 beyond limits), SourceError
        (5xx/network after retries) and BudgetExhausted (no calls left; nothing is sent).
        """
        request = self.client.build_request(method, url, params=params, json=json, headers=headers)
        full_url = str(request.url)
        host = request.url.host
        if self.policy.hosts and not is_own_address(request.url, self.policy.hosts):
            # A company's address can come from a setup file somebody else made (P-090).
            raise SourceError(f"{self.source}: {host} isn't an address of {self.policy.display_name}")
        if self.source in self.client.refused:
            raise self._refused()
        cacheable = conditional and method.upper() == "GET"
        attempt = 0
        while True:
            if cacheable:
                request.headers.update(self.client._conditional_headers(full_url))
            self.budget.spend(1)
            limiter = self.client.limiter(host, self.policy.per_host_concurrency, self.policy.min_spacing_s)
            await limiter.acquire(self.client.sleep, self.client.monotonic)
            response: httpx.Response | None = None
            failure: str
            try:
                response = await self.client.send(request)
                failure = f"HTTP {response.status_code}"
            except httpx.TimeoutException:
                failure = "timeout"
            except httpx.TransportError as exc:
                failure = f"connection error ({type(exc).__name__})"
            except BlockedURL as exc:
                raise SourceError(f"{self.source}: {exc}") from exc
            finally:
                limiter.release()
            self.calls += 1
            status = response.status_code if response is not None else None
            log.debug(
                "source request",
                extra={
                    "source": self.source,
                    "method": method,
                    "url": redact_url(full_url),
                    "status": status,
                },
            )
            if response is not None and is_bot_check(response):
                log.warning("source refused programs", extra={"source": self.source, "status": status})
                self.client.refused.add(self.source)
                raise self._refused()
            if response is not None and status == 304 and full_url in self.client._cache:
                return self.client._replay(full_url, request)
            if response is not None and status not in RETRY_STATUSES:
                if cacheable and status == 200:
                    self.client._remember(full_url, response)
                return response
            delay = self._retry_delay(response, attempt, failure)
            log.warning(
                "retrying source request",
                extra={
                    "source": self.source,
                    "url": redact_url(full_url),
                    "reason": failure,
                    "delay_s": delay,
                },
            )
            await self.client.sleep(delay)
            attempt += 1

    def _refused(self) -> BotCheck:
        return BotCheck(f"{self.policy.display_name} turned the app away: it only lets web browsers in")

    def _retry_delay(self, response: httpx.Response | None, attempt: int, failure: str) -> float:
        """How long to wait before the next try, or raise when we should stop."""
        if response is not None and response.status_code == 429:
            retry_after = parse_retry_after(response.headers.get("retry-after"), self.client.clock.now())
            if retry_after is not None and retry_after > MAX_RETRY_AFTER_SECONDS:
                raise RateLimited(f"{self.source}: asked to wait {retry_after:.0f} s", retry_after)
            if attempt >= len(BACKOFF_SECONDS):
                raise RateLimited(f"{self.source}: still rate limited after {attempt + 1} tries", retry_after)
            return retry_after if retry_after is not None else self._delay(attempt)
        if attempt >= len(BACKOFF_SECONDS):
            raise SourceError(f"{self.source}: {failure} after {attempt + 1} tries")
        return self._delay(attempt)

    async def get_json(self, url: str, *, params: Mapping[str, Any] | None = None) -> Any:
        """GET and decode JSON; any status other than 200 raises SourceError."""
        response = await self.request("GET", url, params=params)
        if response.status_code != 200:
            raise SourceError(
                f"{self.source}: HTTP {response.status_code} from {redact_url(str(response.url))}"
            )
        try:
            return response.json()
        except (ValueError, RecursionError) as exc:
            raise SourceError(f"{self.source}: response was not valid JSON") from exc
