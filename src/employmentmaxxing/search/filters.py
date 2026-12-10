"""Search filters (FR-602). Parameter names are normative: the URL fully reflects the filter state.

Rules for parsing query parameters:
- A parameter that's absent takes its default. One that's present but empty means "none"
  (e.g. `hide=` shows dismissed and applied jobs too). Forms send a hidden empty value first,
  so "all boxes unticked" is distinguishable from "not sent".
- Multi-valued parameters accept repeats (`remote=remote&remote=hybrid`) and commas.
- Bad values never raise: they are dropped and reported in `warnings`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import date
from urllib.parse import urlencode

from employmentmaxxing.domain import EmploymentType, Seniority

POSTED_WITHIN_DAYS: dict[str, int | None] = {"1d": 1, "3d": 3, "7d": 7, "14d": 14, "30d": 30, "any": None}
SORTS = ("newest", "score", "relevance", "salary")
REMOTE_TYPES = ("remote", "hybrid", "onsite")
REMOTE_SCOPES = ("any", "us", "worldwide")
STATUSES = ("open", "stale", "closed")
HIDE_VALUES = ("dismissed", "applied", "saved", "seen")
EMPLOYMENT_TYPES = tuple(t.value for t in EmploymentType if t is not EmploymentType.UNKNOWN)
SENIORITIES = tuple(s.value for s in Seniority)
MAX_PAGE_SIZE = 100
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

ParamSource = Mapping[str, Sequence[str]]


@dataclass(frozen=True)
class SearchFilters:
    """Every FR-602 filter with its default."""

    q: str = ""
    posted_within: str = "14d"
    posted_from: date | None = None
    posted_to: date | None = None
    include_estimated_dates: bool = True
    profile: str | None = None
    title_include: tuple[str, ...] = ()
    title_exclude: tuple[str, ...] = ()
    company_include: tuple[str, ...] = ()
    company_exclude: tuple[str, ...] = ()
    location: tuple[str, ...] = ()
    remote: tuple[str, ...] = ()
    remote_scope: str = "any"
    employment_type: tuple[str, ...] = ()
    seniority: tuple[str, ...] = ()
    max_years_required: int | None = None
    salary_min: int | None = None
    include_unknown_salary: bool = True
    sources: tuple[str, ...] = ()
    verified_only: bool = False
    min_score: int = 0
    status: tuple[str, ...] = ("open",)
    hide: tuple[str, ...] = ("dismissed", "applied")
    hide_staffing: bool = False
    sort: str = "newest"
    page: int = 1
    page_size: int = 25
    warnings: tuple[str, ...] = field(default=(), compare=False)

    @property
    def offset(self) -> int:
        """Rows to skip for this page."""
        return (self.page - 1) * self.page_size

    def with_page(self, page: int) -> SearchFilters:
        """The same filters on another page."""
        return replace(self, page=max(page, 1))

    def to_params(self) -> list[tuple[str, str]]:
        """Non-default filters as query parameters, in a stable order."""
        defaults = SearchFilters()
        params: list[tuple[str, str]] = []
        for spec in fields(self):
            if spec.name == "warnings":
                continue
            value = getattr(self, spec.name)
            if value == getattr(defaults, spec.name):
                continue
            if isinstance(value, tuple):
                params.append((spec.name, _SEPARATORS.get(spec.name, ",").join(value)))
            elif isinstance(value, bool):
                params.append((spec.name, "true" if value else "false"))
            elif value is None:
                params.append((spec.name, ""))
            elif isinstance(value, date):
                params.append((spec.name, value.isoformat()))
            else:
                params.append((spec.name, str(value)))
        return params

    def query_string(self, **overrides: object) -> str:
        """URL query for these filters (e.g. `query_string(page=2)`)."""
        filters = replace(self, **overrides) if overrides else self  # type: ignore[arg-type]
        return urlencode(filters.to_params())

    def is_default(self) -> bool:
        """True when nothing differs from the defaults."""
        return not self.to_params()


# Locations contain commas ("New York, NY"), so that list is separated by semicolons.
_SEPARATORS = {"location": ";"}


def _values(params: ParamSource, name: str) -> list[str] | None:
    if name not in params:
        return None
    separator = _SEPARATORS.get(name, ",")
    items: list[str] = []
    for raw in params[name]:
        items.extend(part.strip() for part in str(raw).split(separator))
    return [item for item in items if item]


def _choices(
    params: ParamSource, name: str, allowed: Iterable[str], default: tuple[str, ...], warnings: list[str]
) -> tuple[str, ...]:
    values = _values(params, name)
    if values is None:
        return default
    allowed_set = set(allowed)
    kept = tuple(dict.fromkeys(v for v in (x.lower() for x in values) if v in allowed_set))
    if len(kept) != len(set(values)):
        warnings.append(f"Ignored unknown {name} value(s).")
    return kept


def _free_list(params: ParamSource, name: str) -> tuple[str, ...]:
    values = _values(params, name)
    return tuple(dict.fromkeys(values)) if values else ()


def _single(params: ParamSource, name: str) -> str | None:
    values = params.get(name)
    if not values:
        return None
    return str(values[-1]).strip()


def _bool(params: ParamSource, name: str, default: bool, warnings: list[str]) -> bool:
    raw = _single(params, name)
    if raw is None or raw == "":
        return default
    if raw.lower() in _TRUE:
        return True
    if raw.lower() in _FALSE:
        return False
    warnings.append(f"Ignored {name}={raw!r}.")
    return default


def _int(
    params: ParamSource, name: str, default: int | None, warnings: list[str], low: int = 0, high: int = 10**9
) -> int | None:
    raw = _single(params, name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        warnings.append(f"Ignored {name}={raw!r}: not a whole number.")
        return default
    return min(max(value, low), high)


def _date(params: ParamSource, name: str, warnings: list[str]) -> date | None:
    raw = _single(params, name)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        warnings.append(f"Ignored {name}={raw!r}: use a date like 2026-12-01.")
        return None


def parse_filters(params: ParamSource) -> SearchFilters:
    """Build filters from query parameters. Never raises."""
    warnings: list[str] = []
    posted_within = (_single(params, "posted_within") or "14d").lower()
    if posted_within not in POSTED_WITHIN_DAYS:
        warnings.append(f"Ignored posted_within={posted_within!r}.")
        posted_within = "14d"
    remote = _choices(params, "remote", (*REMOTE_TYPES, "any"), (), warnings)
    if "any" in remote:
        remote = ()
    scope = (_single(params, "remote_scope") or "any").lower()
    if scope not in REMOTE_SCOPES:
        warnings.append(f"Ignored remote_scope={scope!r}.")
        scope = "any"
    sort = (_single(params, "sort") or "newest").lower()
    if sort not in SORTS:
        warnings.append(f"Ignored sort={sort!r}.")
        sort = "newest"
    posted_from = _date(params, "posted_from", warnings)
    posted_to = _date(params, "posted_to", warnings)
    if posted_from and posted_to and posted_from > posted_to:
        posted_from, posted_to = posted_to, posted_from
    profile = _single(params, "profile") or None
    return SearchFilters(
        q=(_single(params, "q") or "")[:500],
        posted_within=posted_within,
        posted_from=posted_from,
        posted_to=posted_to,
        include_estimated_dates=_bool(params, "include_estimated_dates", True, warnings),
        profile=profile,
        title_include=_free_list(params, "title_include"),
        title_exclude=_free_list(params, "title_exclude"),
        company_include=_free_list(params, "company_include"),
        company_exclude=_free_list(params, "company_exclude"),
        location=_free_list(params, "location"),
        remote=remote,
        remote_scope=scope,
        employment_type=_choices(params, "employment_type", EMPLOYMENT_TYPES, (), warnings),
        seniority=_choices(params, "seniority", SENIORITIES, (), warnings),
        max_years_required=_int(params, "max_years_required", None, warnings, 0, 60),
        salary_min=_int(params, "salary_min", None, warnings, 0, 10_000_000),
        include_unknown_salary=_bool(params, "include_unknown_salary", True, warnings),
        sources=_free_list(params, "sources"),
        verified_only=_bool(params, "verified_only", False, warnings),
        min_score=_int(params, "min_score", 0, warnings, 0, 100) or 0,
        status=_choices(params, "status", STATUSES, ("open",), warnings),
        hide=_choices(params, "hide", HIDE_VALUES, ("dismissed", "applied"), warnings),
        hide_staffing=_bool(params, "hide_staffing", False, warnings),
        sort=sort,
        page=_int(params, "page", 1, warnings, 1, 100_000) or 1,
        page_size=_int(params, "page_size", 25, warnings, 1, MAX_PAGE_SIZE) or 25,
        warnings=tuple(warnings),
    )
