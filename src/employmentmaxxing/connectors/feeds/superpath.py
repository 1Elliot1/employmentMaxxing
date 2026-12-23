"""Superpath Jobs RSS connector (docs/SOURCES.md -> "Superpath").

Hand-picked content marketing jobs: writers, content leads, SEO, social. Items have `title`
("Role @ Company"), `link` (usually the employer's own posting, sometimes Superpath's page), `guid`
(Superpath's record id), `pubDate` (when Superpath added the job: `approx`), one `category`, and a
plain-text summary written by Superpath that ends with `Category:`, `Location:`, `Type:` and, on
about half, `Salary:` lines. Locations read "Hybrid — Munich, Bavaria, Germany", and several places
are listed one after another, each ending with its country.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from employmentmaxxing.connectors.base import (
    BaseConnector,
    ConnectorPolicy,
    FetchContext,
    FetchTarget,
    NormalizedPosting,
    PostedConfidence,
    RawPosting,
    RemoteType,
)
from employmentmaxxing.connectors.feeds.rss import fetch_feed
from employmentmaxxing.domain import SalaryOrigin
from employmentmaxxing.normalize.countries import country_code
from employmentmaxxing.normalize.dates import parse_rfc2822
from employmentmaxxing.normalize.salary import parse_period
from employmentmaxxing.normalize.text import text_to_html

if TYPE_CHECKING:
    from employmentmaxxing.profiles import RoleProfile

FEED = "https://jobs.superpath.co/api/rss.xml"
HOST = "jobs.superpath.co"
UNKNOWN_COMPANY = "Unknown (Superpath)"
_FIELD = re.compile(r"(?m)^(Category|Location|Type|Salary):[ \t]*(.*?)[ \t]*$")
_DASHES = "\u2014\u2013\u00b7|-"  # em dash (locations), en dash (salaries), middle dot, bar, hyphen
_MODE = re.compile(r"(?i)^(remote|hybrid|onsite|on-site)\b\s*(?:[" + _DASHES + r"]\s*)?(.*)$")
_MODES = {"remote": RemoteType.REMOTE, "hybrid": RemoteType.HYBRID, "onsite": RemoteType.ONSITE}
_SALARY = re.compile(
    r"^(?P<low>\d[\d,.]*)\s*(?:[" + _DASHES + r"]\s*(?P<high>\d[\d,.]*))?\s*(?P<currency>[A-Z]{3})\b"
    r"\s*(?:/\s*(?P<period>.+))?$"
)


def wants_superpath(profiles: Sequence[RoleProfile]) -> bool:
    """A profile sets `sources.superpath: true`, or leaves it out and reads ProBlogger: both are
    writing feeds, and profiles saved before Superpath was added don't have the key (D-099)."""
    for profile in profiles:
        flag = profile.sources.get("superpath")
        if flag is True or (flag is None and profile.sources.get("problogger") is True):
            return True
    return False


def item_fields(text: str) -> dict[str, str]:
    """The labelled lines at the end of a summary: Category, Location, Type, Salary."""
    return {match.group(1): match.group(2) for match in _FIELD.finditer(text)}


def split_title(title: str) -> tuple[str, str]:
    """ "Senior Writer @ Acme" -> ("Senior Writer", "Acme"); an undisclosed company ("Unknown",
    "<UNKNOWN>") is "Unknown (Superpath)", and brackets round a name ("[Stealth Mode Startup]") go."""
    role, sep, company = title.rpartition(" @ ")
    if not sep:
        return title.strip(), UNKNOWN_COMPANY
    company = company.strip().strip("[]<>{}").strip()
    if not company or company.lower().startswith("unknown"):
        company = UNKNOWN_COMPANY
    return role.strip(), company


def split_places(text: str) -> list[str]:
    """ "Munich, Bavaria, Germany, Austin, Texas, United States" -> one string per place.

    Each place ends with its country. Outside the US the middle part is a region the location
    parser doesn't know (Bavaria, England, British Columbia), so it is left out."""
    tokens = [part.strip() for part in text.split(",") if part.strip()]
    places: list[str] = []
    current: list[str] = []
    for index, token in enumerate(tokens):
        current.append(token)
        code = country_code(token)
        following = tokens[index + 1] if index + 1 < len(tokens) else ""
        if code is None or country_code(following) == code:  # "England, United Kingdom" is one country
            continue
        if code != "US" and len(current) == 3:
            current = [current[0], current[2]]
        places.append(", ".join(current))
        current = []
    if current:
        places.append(", ".join(current))
    return places


def parse_locations(value: str) -> tuple[list[str], RemoteType | None]:
    """ "Hybrid — London, England, United Kingdom" -> (["Hybrid - London, United Kingdom"], HYBRID)."""
    value = value.strip()
    match = _MODE.match(value)
    mode = _MODES.get(match.group(1).lower().replace("-", "")) if match else None
    places = split_places(match.group(2) if match else value)
    label = match.group(1).title() if match else ""
    if not places:
        return ([label] if label else []), mode
    return [f"{label} - {place}" if label else place for place in places], mode


def parse_salary(value: str) -> tuple[float, float, str, str | None] | None:
    """ "135000-185000 USD / Annual" (with an en dash) -> (135000.0, 185000.0, "USD", "year")."""
    match = _SALARY.match(value.strip())
    if match is None:
        return None
    try:
        low = float(match.group("low").replace(",", ""))
        high = float((match.group("high") or match.group("low")).replace(",", ""))
    except ValueError:
        return None
    period = parse_period(match.group("period"))
    return min(low, high), max(low, high), match.group("currency"), period.value if period else None


class SuperpathConnector(BaseConnector):
    """Superpath's content marketing job board feed (one feed, every category)."""

    id = "superpath"
    kind = "feed"
    tier = 3
    policy = ConnectorPolicy(
        display_name="Superpath",
        attribution_url="https://jobs.superpath.co",
        per_host_concurrency=1,
        min_spacing_s=1.0,
        min_interval=timedelta(hours=1),
        provides_full_description=False,
        good_for="Hand-picked content marketing jobs (writers, content leads, SEO, social), most "
        "linking to the employer's own posting.",
        hosts=(HOST,),
    )

    def query_targets(self, profiles: Sequence[RoleProfile]) -> list[FetchTarget]:
        """The feed, when a profile asks for it (`sources.superpath`, see `wants_superpath`)."""
        return [FetchTarget.for_query("all jobs")] if wants_superpath(profiles) else []

    async def fetch(self, target: FetchTarget, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        """The whole feed (about four weeks of jobs)."""
        async for raw in fetch_feed(ctx, FEED, self.id):
            yield raw

    def normalize(self, raw: RawPosting, fetched_at: datetime) -> NormalizedPosting:
        """Map one feed item."""
        item = raw.data
        text = str(item.get("description") or "").replace("\r\n", "\n").strip()
        fields = item_fields(text)
        title, company = split_title(str(item.get("title") or ""))
        guid = str(item.get("guid") or "")
        link = str(item.get("link") or "") or (f"https://{HOST}/?job={guid}" if guid else "")
        employer_link = link if urlsplit(link).hostname not in (None, HOST) else None
        locations, mode = parse_locations(fields.get("Location", ""))
        salary = parse_salary(fields.get("Salary", ""))
        categories = [str(c) for c in item.get("categories") or []]
        published = parse_rfc2822(item.get("published"))
        return NormalizedPosting(
            source=self.id,
            source_job_id=guid or link,
            title=title,
            company_name=company,
            url=link,
            apply_url=link,
            direct_url=employer_link,
            locations_raw=tuple(locations),
            remote_hint=mode,
            employment_type_raw=fields.get("Type") or None,
            salary_min=salary[0] if salary else None,
            salary_max=salary[1] if salary else None,
            salary_currency=salary[2] if salary else None,
            salary_period=salary[3] if salary else None,
            salary_origin=SalaryOrigin.STRUCTURED if salary else None,
            posted_claim_at=published,
            posted_confidence=PostedConfidence.APPROX if published else None,
            posted_claim_text=item.get("published") if published else None,
            description_html=text_to_html(text),
            department=categories[0] if categories else (fields.get("Category") or None),
            raw=item,
        )
