"""Every connector EmploymentMaxxing knows. Adding a source = one module + one line here."""

from __future__ import annotations

from employmentmaxxing.connectors.api.adzuna import AdzunaConnector
from employmentmaxxing.connectors.api.hackernews import HackerNewsConnector
from employmentmaxxing.connectors.api.himalayas import HimalayasConnector
from employmentmaxxing.connectors.api.jobicy import JobicyConnector
from employmentmaxxing.connectors.api.remoteok import RemoteOkConnector
from employmentmaxxing.connectors.api.remotive import RemotiveConnector
from employmentmaxxing.connectors.api.usajobs import UsaJobsConnector
from employmentmaxxing.connectors.ats.ashby import AshbyConnector
from employmentmaxxing.connectors.ats.bamboohr import BambooHrConnector
from employmentmaxxing.connectors.ats.greenhouse import GreenhouseConnector
from employmentmaxxing.connectors.ats.jobvite import JobviteConnector
from employmentmaxxing.connectors.ats.jsonld import JsonLdConnector
from employmentmaxxing.connectors.ats.lever import LeverConnector
from employmentmaxxing.connectors.ats.oracle import OracleConnector
from employmentmaxxing.connectors.ats.smartrecruiters import SmartRecruitersConnector
from employmentmaxxing.connectors.ats.teamtailor import TeamtailorConnector
from employmentmaxxing.connectors.ats.workable import WorkableConnector
from employmentmaxxing.connectors.ats.workday import WorkdayConnector
from employmentmaxxing.connectors.base import BaseConnector
from employmentmaxxing.connectors.feeds.problogger import ProBloggerConnector
from employmentmaxxing.connectors.feeds.superpath import SuperpathConnector
from employmentmaxxing.connectors.feeds.wwr import WeWorkRemotelyConnector
from employmentmaxxing.connectors.plugins.jobspy_adapter import SCRAPER_CONNECTORS
from employmentmaxxing.errors import NotFound

REGISTRY: dict[str, type[BaseConnector]] = {
    GreenhouseConnector.id: GreenhouseConnector,
    LeverConnector.id: LeverConnector,
    AshbyConnector.id: AshbyConnector,
    SmartRecruitersConnector.id: SmartRecruitersConnector,
    WorkableConnector.id: WorkableConnector,
    WorkdayConnector.id: WorkdayConnector,
    OracleConnector.id: OracleConnector,
    BambooHrConnector.id: BambooHrConnector,
    TeamtailorConnector.id: TeamtailorConnector,
    JobviteConnector.id: JobviteConnector,
    JsonLdConnector.id: JsonLdConnector,
    UsaJobsConnector.id: UsaJobsConnector,
    AdzunaConnector.id: AdzunaConnector,
    RemotiveConnector.id: RemotiveConnector,
    HimalayasConnector.id: HimalayasConnector,
    JobicyConnector.id: JobicyConnector,
    RemoteOkConnector.id: RemoteOkConnector,
    HackerNewsConnector.id: HackerNewsConnector,
    WeWorkRemotelyConnector.id: WeWorkRemotelyConnector,
    ProBloggerConnector.id: ProBloggerConnector,
    SuperpathConnector.id: SuperpathConnector,
    # The scraper plugin's sites: registered always, off by default, and inert until the optional
    # package is installed and the user has acknowledged the notice (SPEC section 11).
    **{cls.id: cls for cls in SCRAPER_CONNECTORS},
}

LOWEST_TIER = 4
# Tiers of sources whose connectors may not be registered yet (demo data, the scraper's sites).
KNOWN_TIERS: dict[str, int] = {
    "smartrecruiters": 1,
    "workable": 1,
    "workday": 1,
    "oracle": 1,
    "bamboohr": 1,
    "teamtailor": 1,
    "jobvite": 1,
    "jsonld": 1,
    "usajobs": 1,
    "adzuna": 2,
    "remotive": 2,
    "himalayas": 2,
    "jobicy": 2,
    "remoteok": 2,
    "hackernews": 2,
    "wwr": 3,
    "problogger": 3,
    "superpath": 3,
}


def get_connector(source_id: str) -> BaseConnector:
    """A fresh connector instance by id."""
    try:
        return REGISTRY[source_id]()
    except KeyError as exc:
        raise NotFound(f"no connector named {source_id!r}") from exc


def connector_ids() -> list[str]:
    """Registered ids in registration order."""
    return list(REGISTRY)


def tier_of(source_id: str) -> int:
    """Canonical-priority tier of a source (unknown sources rank lowest)."""
    cls = REGISTRY.get(source_id)
    return cls.tier if cls is not None else KNOWN_TIERS.get(source_id, LOWEST_TIER)


def ats_connector_ids() -> list[str]:
    """Connectors that fetch company boards."""
    return [cid for cid, cls in REGISTRY.items() if cls.kind == "ats"]
