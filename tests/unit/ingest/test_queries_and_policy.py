"""FR-205 query generation and the per-source policy helpers (FR-204, NFR-POL)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from employmentmaxxing.config import ConfigError, Settings, parse_settings
from employmentmaxxing.connectors.api.adzuna import AdzunaConnector
from employmentmaxxing.connectors.api.remotive import RemotiveConnector
from employmentmaxxing.connectors.api.usajobs import UsaJobsConnector
from employmentmaxxing.connectors.ats.greenhouse import GreenhouseConnector
from employmentmaxxing.connectors.queries import (
    any_profile_flag,
    keyword_targets,
    profile_terms,
    search_location,
    source_values,
    wants_us,
)
from employmentmaxxing.ingest.policy import (
    describe_interval,
    effective_budget,
    is_budgeted,
    missing_requirements,
    rotate,
    source_secrets,
)
from employmentmaxxing.profiles import parse_profile


def profile(**fields: object) -> object:
    return parse_profile({"id": str(fields.pop("id", "p")), "name": "P", **fields})


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("Remote (US)", None),
        ("Remote", None),
        ("Anywhere", None),
        ("Worldwide", None),
        ("New York, NY", "New York, NY"),
        ("Hybrid - Boston, MA", "Boston, MA"),
        ("Chicago, IL (Hybrid)", "Chicago, IL"),
        ("Onsite Austin, TX", "Austin, TX"),
        ("", None),
    ],
)
def test_search_location(location: str, expected: str | None) -> None:
    assert search_location(location) == expected


def test_FR_205_terms_times_locations_deduplicated() -> None:
    """api_queries x locations, case-insensitive dedupe; remote-only places become one nationwide query."""
    first = profile(
        id="a",
        locations=["Remote (US)", "New York, NY", "Remote"],
        sources={"api_queries": ["copywriter", "Copywriter", "content writer"]},
    )
    second = profile(id="b", locations=["new york, ny"], sources={"api_queries": ["COPYWRITER", "editor"]})
    keys = [t.key for t in keyword_targets([first, second])]
    assert keys == [
        "copywriter",
        "copywriter @ New York, NY",
        "content writer",
        "content writer @ New York, NY",
        "editor @ new york, ny",
    ]
    targets = keyword_targets([first, second])
    assert {t.profile_id for t in targets} == {"a", "b"} and targets[-1].profile_id == "b"
    assert [t.key for t in keyword_targets([first], use_locations=False)] == ["copywriter", "content writer"]


def test_FR_205_title_terms_fallback_and_source_keys() -> None:
    """Without api_queries: the first 5 title_any terms; a source key wins over api_queries."""
    titles = profile(title_any=["a", "b", "c", "d", "e", "f"])
    assert profile_terms(titles) == ["a", "b", "c", "d", "e"]
    keyed = profile(title_any=["x"], sources={"api_queries": ["q"], "himalayas_queries": "h"})
    assert profile_terms(keyed, "himalayas_queries") == ["h"]
    assert profile_terms(keyed, "jobicy_tags") == ["q"]
    assert [t.query for t in keyword_targets([titles])] == ["a", "b", "c", "d", "e"]
    assert keyword_targets([titles], meta={"k": 1})[0].meta == {"k": 1}


def test_source_values_flags_and_scope() -> None:
    a = profile(
        id="a", remote_scope="us", sources={"wwr_categories": ["design", "all-other"], "problogger": True}
    )
    b = profile(id="b", remote_scope="any", sources={"wwr_categories": ["design", "product"], "x": 3})
    assert source_values([a, b], "wwr_categories") == ["design", "all-other", "product"]
    assert source_values([b], "x") == [] and source_values([a], "missing") == []
    assert any_profile_flag([a, b], "problogger") and not any_profile_flag([b], "problogger")
    assert wants_us([a]) and not wants_us([a, b]) and not wants_us([])


def test_usajobs_targets_use_series_codes_per_location() -> None:
    p = profile(
        locations=["Remote (US)", "Washington, DC"], sources={"usajobs_category_codes": ["1082", 1035]}
    )
    targets = UsaJobsConnector().query_targets([p, p])
    assert [(t.key, t.meta.get("codes")) for t in targets] == [
        ("series 1082;1035", "1082;1035"),
        ("series 1082;1035 @ Washington, DC", "1082;1035"),
    ]


def test_adzuna_targets_carry_categories() -> None:
    a = profile(id="a", title_any=["writer"], sources={"adzuna_category": "pr-jobs"})
    b = profile(id="b", title_any=["writer", "editor"])
    targets = AdzunaConnector().query_targets([a, b])
    assert [(t.key, dict(t.meta)) for t in targets] == [("writer", {"category": "pr-jobs"}), ("editor", {})]


def test_policy_helpers() -> None:
    """Budgets: overrides raise Adzuna's cap but only lower Remotive's (its terms); secrets are scoped."""
    plain = Settings()
    assert effective_budget(AdzunaConnector, plain) == (15, 200)
    assert effective_budget(AdzunaConnector, Settings(budgets={"adzuna_per_day": 40})) == (40, 200)
    assert effective_budget(RemotiveConnector, Settings(budgets={"remotive_per_day": 40})) == (4, None)
    assert effective_budget(RemotiveConnector, Settings(budgets={"remotive_per_day": 2})) == (2, None)
    assert effective_budget(GreenhouseConnector, Settings(budgets={"greenhouse_per_day": 9})) == (9, None)
    assert is_budgeted(AdzunaConnector, plain) and not is_budgeted(GreenhouseConnector, plain)
    assert missing_requirements(AdzunaConnector, {"ADZUNA_APP_ID": "x"}, None) == ["Adzuna app key"]
    assert missing_requirements(UsaJobsConnector, {"USAJOBS_API_KEY": "k"}, None) == ["your contact email"]
    assert missing_requirements(GreenhouseConnector, {}, None) == []
    secrets = {"ADZUNA_APP_ID": "i", "ADZUNA_APP_KEY": "k", "USAJOBS_API_KEY": "u", "SMTP_PASSWORD": "p"}
    assert source_secrets(AdzunaConnector, secrets) == {"ADZUNA_APP_ID": "i", "ADZUNA_APP_KEY": "k"}
    assert source_secrets(GreenhouseConnector, secrets) == {}
    assert rotate([1, 2, 3, 4], 1) == [2, 3, 4, 1] and rotate([], 3) == []
    assert describe_interval(timedelta(hours=6)) == "6 hours"
    assert describe_interval(timedelta(hours=1)) == "1 hour"
    assert describe_interval(timedelta(minutes=45)) == "45 minutes"


@pytest.mark.parametrize(
    "budgets",
    [{"adzuna": 3}, {"adzuna_per_day": -1}, {"adzuna_per_day": "3"}, {"adzuna_per_day": True}, "nope"],
)
def test_budget_settings_are_validated(budgets: object) -> None:
    with pytest.raises(ConfigError, match="budgets"):
        parse_settings({"budgets": budgets})
    assert parse_settings({"budgets": {"adzuna_per_month": 100}}).budgets == {"adzuna_per_month": 100}
