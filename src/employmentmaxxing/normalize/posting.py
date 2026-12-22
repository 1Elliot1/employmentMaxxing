"""Turn a connector's NormalizedPosting into the derived fields a job row stores."""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from typing import Any

from employmentmaxxing.domain import (
    EmploymentType,
    Location,
    NormalizedPosting,
    RemoteType,
    SalaryInfo,
    SalaryOrigin,
    Seniority,
)
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.normalize.employment import map_employment_type
from employmentmaxxing.normalize.locations import (
    job_remote_scope,
    job_remote_type,
    location_text,
    parse_locations,
    primary_location_key,
)
from employmentmaxxing.normalize.salary import from_structured, parse_salary_text
from employmentmaxxing.normalize.seniority import infer_seniority, parse_years_required
from employmentmaxxing.normalize.staffing import is_staffing
from employmentmaxxing.normalize.text import (
    SanitizedHtml,
    html_to_text,
    looks_like_html,
    repair_text,
    sanitize_html,
    text_to_html,
)
from employmentmaxxing.normalize.titles import normalize_title


@dataclass(frozen=True)
class DerivedFields:
    """Everything normalization adds to a posting before it becomes (part of) a job."""

    title: str
    normalized_title: str
    company_name: str
    company_key: str
    seniority: Seniority
    min_years_required: int | None
    employment_type: EmploymentType
    locations: tuple[Location, ...]
    primary_location_key: str
    remote_type: RemoteType
    remote_scope: str
    location_text: str
    salary: SalaryInfo | None
    description_html: SanitizedHtml
    description_text: str
    is_staffing: bool = False


def storable(posting: NormalizedPosting) -> NormalizedPosting:
    """The posting with any broken characters in its text repaired (P-057)."""
    changes: dict[str, Any] = {}
    for item in fields(posting):
        value = getattr(posting, item.name)
        if isinstance(value, str):
            repaired: Any = repair_text(value)
        elif isinstance(value, tuple):
            repaired = tuple(repair_text(v) if isinstance(v, str) else v for v in value)
        else:
            continue
        if repaired != value:
            changes[item.name] = repaired
    return replace(posting, **changes) if changes else posting


def derive_salary(posting: NormalizedPosting, description_text: str) -> SalaryInfo | None:
    """Structured fields first; then the description; predicted figures keep their label."""
    if posting.salary_min is not None or posting.salary_max is not None:
        info = from_structured(
            posting.salary_min,
            posting.salary_max,
            posting.salary_currency,
            posting.salary_period,
            predicted=posting.salary_origin is SalaryOrigin.PREDICTED,
        )
        if info is not None and posting.salary_origin is SalaryOrigin.PARSED:
            info = replace(info, origin=SalaryOrigin.PARSED)  # a source's free-text salary field
        return info
    return parse_salary_text(description_text)


def derive_fields(posting: NormalizedPosting) -> DerivedFields:
    """FR-401..406 applied to one posting. Pure: no I/O."""
    raw_html = posting.description_html or ""
    html = raw_html if looks_like_html(raw_html) else text_to_html(raw_html)
    clean_html = sanitize_html(html)
    text = html_to_text(clean_html)
    locations = parse_locations(posting.locations_raw, posting.remote_hint)
    title = posting.title.strip()
    company_name = posting.company_name.strip()
    return DerivedFields(
        title=title,
        normalized_title=normalize_title(title),
        company_name=company_name,
        company_key=company_key(company_name),
        seniority=infer_seniority(title),
        min_years_required=parse_years_required(text),
        employment_type=map_employment_type(posting.employment_type_raw, title, text),
        locations=tuple(locations),
        primary_location_key=primary_location_key(locations),
        remote_type=job_remote_type(locations),
        remote_scope=job_remote_scope(locations),
        location_text=location_text(locations),
        salary=derive_salary(posting, text),
        description_html=clean_html,
        description_text=text,
        is_staffing=is_staffing(company_name, text),
    )
