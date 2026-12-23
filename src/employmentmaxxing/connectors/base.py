"""The connector contract (SPEC §4.2).

A connector is one module with one class: it declares its politeness policy, fetches raw items
for a target (a company board or a query), and maps each item to a `NormalizedPosting` with a
pure `normalize()`. The orchestrator enforces the policy; connectors never sleep.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from employmentmaxxing.clock import Clock
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence, RemoteType, SalaryOrigin
from employmentmaxxing.ingest.budget import Budget
from employmentmaxxing.normalize.titles import has_term, normalize_title

if TYPE_CHECKING:
    from employmentmaxxing.ingest.http import SourceHttp
    from employmentmaxxing.profiles import RoleProfile

ConnectorKind = Literal["ats", "api", "feed", "scraper"]

__all__ = [
    "BaseConnector",
    "Budget",
    "ConnectorKind",
    "ConnectorPolicy",
    "FetchContext",
    "FetchTarget",
    "NormalizedPosting",
    "PostedConfidence",
    "RawPosting",
    "RemoteType",
    "SalaryOrigin",
]


@dataclass(frozen=True)
class ConnectorPolicy:
    """Politeness and presentation settings a connector declares (NFR-POL-1, FR-204, FR-1101)."""

    display_name: str
    attribution_url: str
    per_host_concurrency: int = 2
    min_spacing_s: float = 0.25
    max_calls_per_day: int | None = None
    max_calls_per_month: int | None = None
    provides_full_description: bool = True
    default_enabled: bool = True
    good_for: str = ""
    hosts: tuple[str, ...] = ()
    # Shortest gap between two runs of the same target (a source's own rate guidance).
    min_interval: timedelta | None = None
    # Secrets (.env names) the source can't run without, and whether it needs the contact email.
    needs_secrets: tuple[str, ...] = ()
    needs_contact_email: bool = False
    signup_url: str | None = None
    # False when the cap comes from the source's terms (Remotive): settings may lower it, not raise it.
    budget_adjustable: bool = True
    # True when the source often turns programs away: its boards are read one after another, so the
    # first refusal also stops those still waiting (D-121).
    one_board_at_a_time: bool = False


@dataclass(frozen=True)
class FetchTarget:
    """What to fetch: a company board (ATS kinds) or a query (API, feed and scraper kinds)."""

    kind: Literal["board", "query"]
    key: str
    company_id: int | None = None
    company_name: str | None = None
    slug: str | None = None
    meta: Mapping[str, Any] = field(default_factory=dict)
    query: str | None = None
    location: str | None = None
    profile_id: str | None = None

    @classmethod
    def board(
        cls,
        slug: str,
        *,
        company_id: int | None = None,
        company_name: str | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> FetchTarget:
        """A company board target."""
        return cls(
            kind="board",
            key=slug,
            company_id=company_id,
            company_name=company_name,
            slug=slug,
            meta=dict(meta or {}),
        )

    @classmethod
    def for_query(
        cls,
        query: str,
        *,
        location: str | None = None,
        profile_id: str | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> FetchTarget:
        """A keyword query target (`meta` carries source-specific options such as a category)."""
        key = f"{query} @ {location}" if location else query
        return cls(
            kind="query",
            key=key,
            query=query,
            location=location,
            profile_id=profile_id,
            meta=dict(meta or {}),
        )


@dataclass(frozen=True)
class RawPosting:
    """One item exactly as the source returned it."""

    data: Mapping[str, Any]
    url: str | None = None


@dataclass
class FetchContext:
    """Everything a connector may use while fetching. `meta_updates` flows back to the company row."""

    http: SourceHttp
    budget: Budget
    clock: Clock
    logger: logging.Logger
    window_start: datetime
    max_pages: int = 10
    meta_updates: dict[str, Any] = field(default_factory=dict)
    # Normalized title terms from enabled profiles: big boards fetch details only for matches.
    detail_terms: tuple[str, ...] = ()
    # Keyword searches for boards that need one (Workday), from the profiles' search terms.
    search_terms: tuple[str, ...] = ()
    max_details: int = 50
    resolver: Callable[[str, int], Iterable[str]] | None = None
    # Paged sources report the board's full size here (shown when adding a company).
    board_total: int | None = None
    # False when the fetch didn't read the whole board (keyword search, page cap): then a missing
    # job proves nothing, and liveness won't count it as a miss (FR-501).
    complete: bool = True
    # API keys from .env (only the ones this source declared) and the User-Agent contact email.
    secrets: Mapping[str, str] = field(default_factory=dict)
    contact_email: str | None = None

    def is_old(self, posted: datetime | None) -> bool:
        """True when a posting date is before the fetch window (FR-206 early stop)."""
        return posted is not None and posted < self.window_start

    def wants_detail(self, title: str) -> bool:
        """Fetch this job's detail page? Yes when no profile terms are set, else only on a title match."""
        if not self.detail_terms:
            return True
        normalized = normalize_title(title)
        return any(has_term(normalized, term) for term in self.detail_terms)


class BaseConnector(ABC):
    """Base class for every connector. Subclasses set `id`, `kind`, `tier` and `policy`."""

    id: ClassVar[str]
    kind: ClassVar[ConnectorKind]
    tier: ClassVar[int]  # 1=ATS/official, 2=API, 3=feed, 4=scraper
    policy: ClassVar[ConnectorPolicy]

    @abstractmethod
    def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """Yield raw items for one target. Implement as an `async def` generator."""

    @abstractmethod
    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one raw item to a NormalizedPosting. Pure: no I/O."""

    def board_url(self, slug: str, meta: Mapping[str, Any]) -> str | None:
        """The public board link for a company (shown on the company card)."""
        return None

    async def board_name(self, target: FetchTarget, ctx: FetchContext) -> str | None:
        """The company's name as its board shows it, for boards whose job data leaves it out (one
        request at most). Checking a board calls this only when the jobs didn't name the company.
        Raise NotFound when the answer proves there is no such board: checking an empty board then
        fails, for systems whose job list can't tell an empty board from a missing one."""
        return None

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """Keyword targets for API, feed and scraper sources (FR-205). ATS boards return none."""
        return []
