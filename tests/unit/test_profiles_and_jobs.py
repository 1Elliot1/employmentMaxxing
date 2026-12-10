"""Role profile loading (FR-103) and job state rules (FR-606)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from employmentmaxxing.config import Paths
from employmentmaxxing.errors import ConfigError, NotFound
from employmentmaxxing.profiles import load_profiles, parse_profile, parse_profiles_yaml
from employmentmaxxing.web.cards import _mode_chip, salary_text

NOW = datetime(2026, 12, 9, tzinfo=UTC)


def test_bundled_starter_profiles_load(tmp_path: Path) -> None:
    result = load_profiles(Paths(tmp_path))
    assert result.error is None
    assert not result.is_user_file
    assert [p.id for p in result.profiles] == [
        "copywriting-content",
        "marketing-advertising",
        "security-engineering-automation",
        "security-data-ml",
    ]
    copy = result.get("copywriting-content")
    assert copy is not None
    assert copy.remote == "remote_or_hybrid" and copy.max_years_required == 5
    assert "copywriter" in copy.title_any and "lead_plus" in copy.seniority_exclude
    assert result.get("nope") is None


def test_user_file_wins_and_bad_yaml_never_crashes(tmp_path: Path) -> None:
    paths = Paths(tmp_path)
    paths.role_profiles_path.write_text(
        "profiles:\n  - id: mine\n    name: Mine\n    title_any: [writer]\n", encoding="utf-8"
    )
    result = load_profiles(paths)
    assert result.is_user_file and [p.id for p in result.profiles] == ["mine"]
    paths.role_profiles_path.write_text("profiles: [\n", encoding="utf-8")
    broken = load_profiles(paths)
    assert broken.profiles == () and broken.error is not None and "line" in broken.error
    paths.role_profiles_path.write_text("", encoding="utf-8")
    assert load_profiles(paths).profiles == ()


@pytest.mark.parametrize(
    ("yaml_text", "message"),
    [
        ("just text", "top-level"),
        ("profiles: {a: 1}", "top-level"),
        ("profiles:\n  - 5", "mapping"),
        ("profiles:\n  - id: Bad Id", "lower-case"),
        ("profiles:\n  - id: a\n    title_any: writer", "list"),
        ("profiles:\n  - id: a\n    seniority_exclude: [boss]", "seniority"),
        ("profiles:\n  - id: a\n    employment_types: [gig]", "employment type"),
        ("profiles:\n  - id: a\n    remote: sometimes", "remote must"),
        ("profiles:\n  - id: a\n    remote_scope: mars", "remote_scope"),
        ("profiles:\n  - id: a\n    max_years_required: -1", "whole number"),
        ("profiles:\n  - id: a\n    min_salary: lots", "whole number"),
        ("profiles:\n  - id: a\n    sources: [x]", "sources"),
        ("profiles:\n  - id: a\n  - id: a", "same id"),
    ],
)
def test_invalid_profiles_explain_the_problem(yaml_text: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_profiles_yaml(yaml_text)


def test_profile_defaults() -> None:
    profile = parse_profile({"id": "blank"})
    assert profile.name == "blank" and profile.remote == "any" and profile.enabled


def test_job_state_rules(ctx: object) -> None:
    from employmentmaxxing.db.models import Company, Job, UserJobState
    from employmentmaxxing.jobs import load_detail, mark_seen, set_state
    from employmentmaxxing.runtime import AppContext

    assert isinstance(ctx, AppContext)
    with ctx.session_factory() as session, session.begin():
        company = Company(name="Acme", company_key="acme", created_at=NOW)
        session.add(company)
        session.flush()
        job = Job(
            company_id=company.id,
            title="Writer",
            best_posted_at=NOW,
            first_seen_at=NOW,
            last_seen_at=NOW,
            updated_at=NOW,
        )
        session.add(job)
        session.flush()
        job_id = job.id
        mark_seen(session, job_id, NOW)
        assert session.get(UserJobState, job_id).state == "seen"  # type: ignore[union-attr]
        set_state(session, job_id, "new", NOW)
        mark_seen(session, job_id, NOW)
        assert session.get(UserJobState, job_id).state == "seen"  # type: ignore[union-attr]
        set_state(session, job_id, "saved", NOW, reason="pay")
        assert session.get(UserJobState, job_id).dismissed_reason is None  # type: ignore[union-attr]
        with pytest.raises(ValueError, match="unknown state"):
            set_state(session, job_id, "bogus", NOW)
        with pytest.raises(NotFound):
            set_state(session, 9999, "saved", NOW)
        detail = load_detail(session, job_id)
        assert detail.board_url is None and detail.apply_url is None
        company.ats_type, company.ats_slug = "lever", "acme"
        assert load_detail(session, job_id).board_url == "https://jobs.lever.co/acme"
        company.ats_type, company.ats_slug, company.board_url = "icims", "acme", "https://example.com/jobs"
        assert load_detail(session, job_id).board_url == "https://example.com/jobs"
        with pytest.raises(NotFound):
            load_detail(session, 9999)


def test_card_helpers() -> None:
    from employmentmaxxing.db.models import Job

    job = Job(salary_min=None, salary_max=None)
    assert salary_text(job) is None
    job = Job(salary_min=28.5, salary_max=None, salary_period="hour", salary_currency="USD")
    assert salary_text(job) == "$28.50 an hour"
    job = Job(salary_min=40000, salary_max=45000, salary_period="year", salary_currency="GBP")
    assert salary_text(job) == "40k\u201345k GBP a year"
    job = Job(salary_min=500, salary_max=1500, salary_period="week", salary_currency="USD")
    assert salary_text(job) == "$500\u2013$1.5k a week"
    assert _mode_chip("remote", ["Remote (US)"]) == ""
    assert _mode_chip("hybrid", ["New York, NY"]) == "Hybrid"
