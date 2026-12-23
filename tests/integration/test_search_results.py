"""Jobs that Search hid, misplaced or marked down (P-112, P-113, P-146, P-147, P-151, P-153, P-154)."""

from __future__ import annotations

from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.db.models import Job, Posting
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.normalize.locations import (
    job_remote_scope,
    job_remote_type,
    location_text,
    parse_locations,
)
from employmentmaxxing.notify.digest import build_digest
from employmentmaxxing.pay import places
from employmentmaxxing.profiles import ProfilesResult, RoleProfile, load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.scoring.service import rescore_jobs
from employmentmaxxing.scoring.weights import load_weights
from employmentmaxxing.search.filters import parse_filters
from employmentmaxxing.search.service import run_search
from employmentmaxxing.settings_store import company_blocklist, save_company_blocklist
from emx_testing import GH, Router, board, gh_job, insert_job, run_refresh, watch


def _add(ctx: AppContext, place: str, **fields: Any) -> int:
    """A job in a place written as a source would."""
    pay = {key: fields.pop(key) for key in list(fields) if key.startswith("salary_")}
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        job = insert_job(session, source="remotive", posted=now - timedelta(days=1), now=now, **fields)
        locations = parse_locations([place])
        job.locations = [location.as_dict() for location in locations]
        job.location_text = location_text(locations)
        job.remote_type, job.remote_scope = job_remote_type(locations), job_remote_scope(locations)
        for key, value in pay.items():
            setattr(job, key, value)
        session.commit()
        return int(job.id)


def _found(ctx: AppContext, profiles: ProfilesResult | None = None, **params: str) -> set[int]:
    filters = parse_filters({key: [value] for key, value in params.items()})
    with ctx.session_factory() as session:
        result = run_search(
            session,
            filters,
            now=ctx.clock.now(),
            tz=UTC,
            profiles=profiles,
            blocklist=company_blocklist(session),
        )
        return {job.id for job in result.jobs}


@pytest.mark.parametrize(
    ("written", "wanted"),
    [
        ("Portland, OR", "Portland, OR"),
        ("Portland, OR, USA", "OR"),
        ("Indianapolis, IN", "Indiana"),
        ("Tulsa, OK", "Tulsa, OK"),
        ("California, United States", "CA"),
        ("Texas, US", "Texas"),
        ("London, GB", "London, United Kingdom"),
        ("London, UK", "London, GB"),
        ("Toronto, ON, CA", "Canada"),
        ("Berlin, BE, DE", "Berlin, DE"),  # as the app itself writes it
        ("Kiel, Germany", "Kiel, de"),
        ("Wilmington, DE", "Wilmington, DE"),
        ("Cambridge, MA", "Boston, MA"),
        ("Cambridge", "Boston, MA"),
        ("Cambridge, US", "Boston, MA"),
    ],
)
def test_a_place_is_found_however_it_was_written(ctx: AppContext, written: str, wanted: str) -> None:
    job = _add(ctx, written)
    assert _found(ctx, location=wanted) == {job}


@pytest.mark.parametrize(
    ("written", "wanted"),
    [
        ("Cambridge, UK", "Boston, MA"),  # P-153
        ("Cambridge, GB", "Boston, MA"),
        ("Toronto, ON, CA", "CA"),  # P-147: California
        ("Berlin, BE, DE", "Delaware"),
        ("London, OH", "London, GB"),
    ],
)
def test_a_place_abroad_is_not_taken_for_one_in_the_us(ctx: AppContext, written: str, wanted: str) -> None:
    _add(ctx, written)
    assert _found(ctx, location=wanted) == set()


def test_a_remote_job_abroad_is_left_out_of_us_searches(ctx: AppContext) -> None:
    abroad, home = _add(ctx, "Remote, Toronto, ON, CA"), _add(ctx, "Remote, Portland, OR")
    assert _found(ctx, remote="remote", remote_scope="us") == {home}
    assert _found(ctx, remote="remote") == {abroad, home}


def test_pay_ranges_leave_out_cambridge_england(ctx: AppContext) -> None:
    """P-153: a job page compares pay with the job's metro, and "Cambridge, UK" got Boston's."""
    abroad, home = _add(ctx, "Cambridge, UK"), _add(ctx, "Cambridge, MA")
    with ctx.session_factory() as session:
        jobs = {job.id: job for job in session.scalars(select(Job))}
        assert places(jobs[home]) == ["Boston, MA"]
        assert places(jobs[abroad]) == []


def _profiles(**fields: Any) -> ProfilesResult:
    profile = RoleProfile(id="mine", name="Mine", title_any=("copywriter",), remote="any", **fields)
    return ProfilesResult(profiles=(profile,), path=Path("role_profiles.yaml"), is_user_file=True)


def test_a_profile_minimum_salary_hides_jobs_that_pay_less(ctx: AppContext) -> None:
    """P-112: the field was stored and shown, and did nothing."""
    usd = {"salary_currency": "USD", "salary_origin": "structured"}
    low = _add(ctx, "Remote", salary_annual_max=70_000.0, **usd)
    high = _add(ctx, "Remote", salary_annual_max=130_000.0, **usd)
    unstated = _add(ctx, "Remote")
    euros = _add(ctx, "Remote", salary_annual_max=60_000.0, salary_currency="EUR", salary_origin="parsed")
    everything = {low, high, unstated, euros}
    assert _found(ctx, _profiles(), profile="mine") == everything
    assert _found(ctx, _profiles(min_salary=100_000), profile="mine") == everything - {low}
    assert _found(ctx, _profiles(min_salary=130_000), profile="mine") == everything - {low}
    # The search's own filter still decides for itself about jobs without a listed salary.
    strict = {"profile": "mine", "salary_min": "90000", "include_unknown_salary": "false"}
    assert _found(ctx, _profiles(min_salary=100_000), **strict) == {high}


def test_a_profile_minimum_salary_counts_in_saved_searches_and_the_email(ctx: AppContext) -> None:
    ctx.paths.role_profiles_path.write_text(
        "version: 1\nprofiles:\n  - {id: mine, name: Mine, title_any: [copywriter], remote: any, "
        "min_salary: 100000}\n",
        encoding="utf-8",
    )
    pay = {"salary_currency": "USD", "salary_origin": "structured"}
    _add(ctx, "Remote", salary_annual_max=70_000.0, **pay)
    high = _add(ctx, "Remote", salary_annual_max=130_000.0, **pay)
    assert _emailed(ctx, "profile=mine") == {high}


def _emailed(ctx: AppContext, query: str) -> set[int]:
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        for job in session.scalars(select(Job)):
            job.score = 90
        create_saved(session, "Mine", query, now - timedelta(days=5), notify=True)
        session.flush()
        digest = build_digest(
            session,
            ctx.settings,
            now=now,
            tz=UTC,
            profiles=load_profiles(ctx.paths),
            since=now - timedelta(days=5),
        )
        return {line.id for section in digest.sections for line in section.jobs}


def test_hidden_companies_stay_out_of_every_search_and_the_email(ctx: AppContext) -> None:
    """P-113: SPEC FR-602's list was read, never written, and the daily email ignored it."""
    names = ("Globex", "Globex, Inc.", "GLOBEX Labs", "Globexa", "Acme")
    jobs = {name: _add(ctx, "Remote", company=name) for name in names}
    with ctx.session_factory() as session, session.begin():
        assert save_company_blocklist(session, [" Globex ", "globex", "", "--"]) == ("Globex",)
    shown = {jobs["Globexa"], jobs["Acme"]}  # whole words: another company's longer name stays
    assert _found(ctx) == shown
    assert _emailed(ctx, "q=title:copywriter") == shown


@pytest.mark.parametrize(
    ("term", "hidden"),
    [
        ("Acme", {"Acme, Inc.", "Acme.com", "The Acme Co"}),
        ("acme inc.", {"Acme, Inc."}),
        ("ACME INC", {"Acme, Inc."}),
        ("acm", set()),
        ("100%", set()),
    ],
)
def test_company_names_match_as_whole_words(ctx: AppContext, term: str, hidden: set[str]) -> None:
    jobs = {
        name: _add(ctx, "Remote", company=name)
        for name in ("Acme, Inc.", "Acme.com", "The Acme Co", "Acmeology")
    }
    found = _found(ctx, company_exclude=term)
    assert {name for name, job in jobs.items() if job not in found} == hidden


def test_the_list_of_hidden_companies_has_limits(ctx: AppContext) -> None:
    with ctx.session_factory() as session:
        for names in ([f"Acme {n}" for n in range(501)], ["x" * 121]):
            with pytest.raises(ConfigError, match="up to 500 companies"):
                save_company_blocklist(session, names)
        assert company_blocklist(session) == ()


def _signals(ctx: AppContext, job_id: int) -> set[str]:
    with ctx.session_factory() as session, session.begin():
        rescore_jobs(session, ctx.clock.now(), load_weights(ctx.paths))
    with ctx.session_factory() as session:
        job = session.get(Job, job_id)
        assert job is not None
        return {line["signal_id"] for line in job.score_breakdown}


def test_a_job_on_the_board_in_another_place_is_not_missing_from_it(ctx: AppContext) -> None:
    """P-151: Remotive's "Senior Copywriter" in "USA" scored 30, "this job isn't on it", while Acme's
    board had that title in New York."""
    now = ctx.clock.now()
    watch(ctx, "greenhouse", "acme", "Acme")
    on_board = gh_job(1, "Senior Copywriter", now - timedelta(days=2))
    run_refresh(ctx, Router().add(GH, board(on_board)))
    with ctx.session_factory() as session:
        company_id = session.scalars(select(Job.company_id)).one()
        rows = {
            title: insert_job(session, source="remotive", posted=now, now=now, title=title)
            for title in ("Senior Copywriter", "Data Engineer")
        }
        for row in rows.values():
            row.company_id = company_id
        ids = {title: int(row.id) for title, row in rows.items()}
        session.commit()
    assert "V2" not in _signals(ctx, ids["Senior Copywriter"])
    assert "V2" in _signals(ctx, ids["Data Engineer"])  # that title really isn't on the board
    with ctx.session_factory() as session, session.begin():
        for posting in session.scalars(select(Posting).where(Posting.source == "greenhouse")):
            posting.closed_at = now  # taken down: now the other listing is contradicted
    assert "V2" in _signals(ctx, ids["Senior Copywriter"])


def test_a_stored_job_is_corrected_when_its_source_is_next_read(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """D-112: a job stored under the last version's rules gets its place and pay worked out again."""
    watch(ctx, "greenhouse", "acme", "Acme")
    item = gh_job(1, "Copywriter", frozen_clock.now(), "Portland, OR")
    item["content"] = "$20,000 signing bonus. Pay range: $130,000.00 - $150,000.00."
    run_refresh(ctx, Router().add(GH, board(item)))
    with ctx.session_factory() as session, session.begin():
        posting = session.scalars(select(Posting)).one()
        posting.content_hash = "2:" + posting.content_hash.partition(":")[2]
        job = session.scalars(select(Job)).one()
        job.locations = [{"city": "Portland", "state": None, "country": None, "remote_type": "onsite"}]
        job.salary_annual_min = job.salary_annual_max = 20_000.0
    frozen_clock.advance(timedelta(days=1))
    run_refresh(ctx, Router().add(GH, board(item)))
    with ctx.session_factory() as session:
        job = session.scalars(select(Job)).one()
        assert (job.locations[0]["state"], job.locations[0]["country"]) == ("OR", "US")
        assert (job.salary_annual_min, job.salary_annual_max) == (130_000, 150_000)
