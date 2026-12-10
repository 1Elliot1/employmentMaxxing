"""Adzuna search API connector (docs/SOURCES.md -> "Adzuna").

Needs a free `app_id` + `app_key`. The quota is small, so each query costs one call (one page of
the 50 newest results within the window) and the budget defaults to 15/day and 200/month.
Descriptions are truncated snippets. `created` is the board's date (`approx`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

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
from employmentmaxxing.connectors.queries import keyword_targets
from employmentmaxxing.errors import SourceError
from employmentmaxxing.normalize.dates import parse_iso
from employmentmaxxing.normalize.geo import state_code
from employmentmaxxing.normalize.text import html_to_text, text_to_html

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

API = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
COUNTRY = "us"
PAGE_SIZE = 50
APP_ID, APP_KEY = "ADZUNA_APP_ID", "ADZUNA_APP_KEY"


class AdzunaConnector(BaseConnector):
    """Keyword searches against Adzuna's US index (one page per query to save the quota)."""

    id = "adzuna"
    kind = "api"
    tier = 2
    policy = ConnectorPolicy(
        display_name="Adzuna",
        attribution_url="https://www.adzuna.com",
        per_host_concurrency=2,
        min_spacing_s=0.25,
        max_calls_per_day=15,
        max_calls_per_month=200,
        provides_full_description=False,
        good_for="Broad US coverage across every field, including marketing and writing. Needs a free key.",
        hosts=("api.adzuna.com",),
        needs_secrets=(APP_ID, APP_KEY),
        signup_url="https://developer.adzuna.com/signup",
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """FR-205 queries; a profile's `adzuna_category` narrows its searches."""
        targets: list[FetchTarget] = []
        for profile in profiles:
            category = profile.sources.get("adzuna_category")
            meta = {"category": str(category)} if category else None
            for target in keyword_targets([profile], meta=meta):
                if all(t.key != target.key for t in targets):
                    targets.append(target)
        return targets

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """One page of the newest matches within the window."""
        app_id, app_key = ctx.secrets.get(APP_ID), ctx.secrets.get(APP_KEY)
        if not app_id or not app_key:
            raise SourceError("adzuna: add your free app id and key in Setup")
        days = max(1, (ctx.clock.now() - ctx.window_start).days)
        params: dict[str, Any] = {
            "app_id": app_id,
            "app_key": app_key,
            "what": target.query or "",
            "max_days_old": days,
            "sort_by": "date",
            "results_per_page": PAGE_SIZE,
            "content-type": "application/json",
        }
        if target.location:
            params["where"] = target.location
        if target.meta.get("category"):
            params["category"] = target.meta["category"]
        body = await ctx.http.get_json(API.format(country=COUNTRY, page=1), params=params)
        results = body.get("results") if isinstance(body, dict) else None
        if not isinstance(results, list):
            raise SourceError("adzuna: response has no 'results' list")
        for item in results:
            if isinstance(item, dict) and item.get("id") is not None:
                yield RawPosting(data=item, url=str(item.get("redirect_url") or ""))

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one Adzuna result."""
        item = raw.data
        title = html_to_text(str(item.get("title") or "")).strip()  # titles carry <strong> highlights
        created = parse_iso(item.get("created"))
        predicted = str(item.get("salary_is_predicted") or "0") == "1"
        has_salary = item.get("salary_min") is not None or item.get("salary_max") is not None
        location = item.get("location") or {}
        redirect = str(item.get("redirect_url") or "")
        return NormalizedPosting(
            source=self.id,
            source_job_id=str(item["id"]),
            title=title,
            company_name=str((item.get("company") or {}).get("display_name") or "Unknown (Adzuna)"),
            url=redirect,
            apply_url=redirect or None,
            direct_url=None,  # the redirect is resolved lazily, for saved jobs only
            locations_raw=_place(location),
            remote_hint=RemoteType.REMOTE if "remote" in title.lower() else None,
            employment_type_raw=_employment(item),
            posted_claim_at=created,
            posted_confidence=PostedConfidence.APPROX if created else None,
            posted_claim_text=item.get("created") if created else None,
            salary_min=_number(item.get("salary_min")),
            salary_max=_number(item.get("salary_max")),
            salary_currency="USD" if has_salary else None,
            salary_period="year" if has_salary else None,
            salary_origin=(SalaryOrigin.PREDICTED if predicted else SalaryOrigin.STRUCTURED)
            if has_salary
            else None,
            description_html=text_to_html(html_to_text(str(item.get("description") or ""))),
            department=(item.get("category") or {}).get("label"),
            raw=item,
        )


def _place(location: dict[str, Any]) -> tuple[str, ...]:
    """`area` is [country, state, county, city]: "Austin, TX" reads better than the display name."""
    area = [str(a) for a in location.get("area") or [] if a]
    if len(area) >= 3:
        state = state_code(area[1]) or area[1]
        return (f"{area[-1]}, {state}",)
    if len(area) == 2:
        return (f"{area[1]}, {area[0]}",)
    display = str(location.get("display_name") or "").strip()
    return (display,) if display else ()


def _employment(item: Mapping[str, Any]) -> str | None:
    if item.get("contract_type") == "contract":
        return "contract"
    value = item.get("contract_time") or item.get("contract_type")
    return str(value) if value else None


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
