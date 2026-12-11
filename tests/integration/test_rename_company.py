"""Rename a company (ROADMAP C1): the Companies page name, and with "also update existing jobs"
the jobs' names (search), tracker snapshots and the digest. Tested with a watched Oracle company,
whose board reports no company name, so the board's short code becomes the name."""

from __future__ import annotations

import copy
from datetime import UTC, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.companies import rename_company
from employmentmaxxing.db.models import Application, Company, Job
from employmentmaxxing.domain import NormalizedPosting
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.ingest.store import Ingestor
from employmentmaxxing.notify.digest import build_digest
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.search.filters import parse_filters
from employmentmaxxing.search.service import run_search
from employmentmaxxing.tracker.service import TrackerConfig, track_job
from emx_testing import FakeTime, Router, fixture_body, insert_job, run_refresh, status_response, watch

HOST = "acme.fa.oraclecloud.com"
META = {"host": HOST, "site": "CX_1001", "lang": "en"}
ROOT = f"https://{HOST}/hcmRestApi/resources/latest"
LIST = f"{ROOT}/recruitingCEJobRequisitions"
DETAIL = f"{ROOT}/recruitingCEJobRequisitionDetails"
NEW_NAME = "Acme Inc"


def _jobs() -> list[dict[str, Any]]:
    jobs: list[dict[str, Any]] = fixture_body("oracle", "board_basic")["items"][0]["requisitionList"]
    return jobs


def _board(count: int) -> Router:
    """The recorded Oracle board, cut to its first `count` jobs; no job details."""
    body: dict[str, Any] = copy.deepcopy(fixture_body("oracle", "board_basic"))
    body["items"][0]["requisitionList"] = _jobs()[:count]
    body["items"][0]["TotalJobsCount"] = count
    return Router().add(LIST, status_response(200, body=body)).add(DETAIL, status_response(404))


def _watched_oracle(ctx: AppContext) -> int:
    """A watched Oracle board named by its short code, refreshed once with two jobs."""
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")
    watch(ctx, "oracle", "acme/CX_1001", "acme", meta=META)
    (run,) = run_refresh(ctx, _board(2), FakeTime()).runs
    assert (run.status, run.new) == ("ok", 2)
    with ctx.session_factory() as session:
        company = session.scalars(select(Company).where(Company.ats_type == "oracle")).one()
        return company.id


def _job_names(ctx: AppContext, company_id: int) -> list[str]:
    with ctx.session_factory() as session:
        return [j.company_name for j in session.scalars(select(Job).where(Job.company_id == company_id))]


def _search_total(ctx: AppContext, q: str) -> int:
    with ctx.session_factory() as session:
        filters = parse_filters({"q": [q], "posted_within": ["any"]})
        return run_search(session, filters, now=ctx.clock.now(), tz=UTC).total


def test_rename_with_jobs_updates_search_tracker_and_digest(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """Rename + "also update existing jobs": jobs, search, the tracker copy of the job and both
    parts of the digest use the new name. A name typed in the tracker, an application without a
    job and another company's jobs are left alone. The next refresh keeps the new name."""
    company_id = _watched_oracle(ctx)
    assert _job_names(ctx, company_id) == ["acme", "acme"]
    now = ctx.clock.now()
    config = TrackerConfig.from_context(ctx)
    with ctx.session_factory() as session, session.begin():
        first, second = session.scalars(select(Job.id).where(Job.company_id == company_id).order_by(Job.id))
        applied = track_job(session, first, "applied", now, config)
        applied.next_action_due = now.date()  # due today, so the digest lists it
        typed = track_job(session, second, "saved", now, config)
        typed.snapshot = {**typed.snapshot, "company": "Acme Houston office"}
        manual = Application(
            status="applied",
            snapshot={"title": "Writer", "company": "acme"},
            notes="",
            tags=[],
            created_at=now,
            updated_at=now,
        )
        session.add(manual)
        session.flush()
        ids = {"applied": applied.id, "typed": typed.id, "manual": manual.id}
        for job in session.scalars(select(Job).where(Job.company_id == company_id)):
            job.score = 80
        create_saved(
            session, "Acme", f'q=company:"{NEW_NAME}"&posted_within=any', now - timedelta(days=5), True
        )
    with ctx.session_factory() as session:
        other = insert_job(session, source="remotive", posted=now, now=now, company="Globex").id
    assert _search_total(ctx, f'company:"{NEW_NAME}"') == 0

    with ctx.session_factory() as session, session.begin():
        result = rename_company(session, company_id, "  Acme \n Inc ", update_jobs=True)
        assert (result.old_name, result.jobs_updated, result.applications_updated) == ("acme", 2, 1)

    with ctx.session_factory() as session:
        company = session.get(Company, company_id)
        assert company is not None and (company.name, company.company_key) == (NEW_NAME, "acme")
        snapshots = {key: session.get(Application, app_id) for key, app_id in ids.items()}
        assert {key: app.snapshot["company"] for key, app in snapshots.items() if app} == {
            "applied": NEW_NAME,
            "typed": "Acme Houston office",
            "manual": "acme",
        }
        assert session.get(Job, other).company_name == "Globex"  # type: ignore[union-attr]
        digest = build_digest(
            session, ctx.settings, now=now, tz=UTC, profiles=None, since=now - timedelta(days=1)
        )
    assert _job_names(ctx, company_id) == [NEW_NAME, NEW_NAME]
    # The search index follows the rename. Search leaves out the applied job (it lives in the
    # Tracker now), so the saved one is the match.
    assert _search_total(ctx, f'company:"{NEW_NAME}"') == 1
    assert _search_total(ctx, "company:acme") == 1
    (section,) = digest.sections
    assert [j.company for j in section.jobs] == [NEW_NAME]
    assert [(f.application_id, f.company) for f in digest.follow_ups] == [(ids["applied"], NEW_NAME)]

    frozen_clock.advance(timedelta(hours=1))
    (run,) = run_refresh(ctx, _board(3), FakeTime()).runs
    assert (run.status, run.new) == ("ok", 1)
    assert _job_names(ctx, company_id) == [NEW_NAME] * 3  # the board passes the new name on
    with ctx.session_factory() as session, session.begin():
        newest = max(session.scalars(select(Job.id).where(Job.company_id == company_id)))
        assert track_job(session, newest, "saved", ctx.clock.now(), config).snapshot["company"] == NEW_NAME


def test_rename_alone_keeps_job_names_until_the_board_refreshes(
    ctx: AppContext, frozen_clock: FrozenClock
) -> None:
    """Without "also update existing jobs" only the company changes. Its tracker copy stays as it
    was, even after the next refresh gives the board's jobs the new name; `refresh --company`
    finds the company by its new name."""
    company_id = _watched_oracle(ctx)
    with ctx.session_factory() as session, session.begin():
        first = min(session.scalars(select(Job.id).where(Job.company_id == company_id)))
        app_id = track_job(session, first, "applied", ctx.clock.now(), TrackerConfig.from_context(ctx)).id
        result = rename_company(session, company_id, NEW_NAME, update_jobs=False)
        assert (result.jobs_updated, result.applications_updated) == (0, 0)
    assert _job_names(ctx, company_id) == ["acme", "acme"]
    assert _search_total(ctx, f'company:"{NEW_NAME}"') == 0

    frozen_clock.advance(timedelta(hours=1))
    report = run_refresh(ctx, _board(2), FakeTime(), company=NEW_NAME)
    assert [(r.source, r.status) for r in report.runs] == [("oracle", "ok")]
    assert _job_names(ctx, company_id) == [NEW_NAME, NEW_NAME]
    with ctx.session_factory() as session:
        app = session.get(Application, app_id)
        assert app is not None and app.snapshot["company"] == "acme"  # the snapshot is a record


def test_rename_checks_the_name() -> None:
    """Blank and over-long names are refused with a message for the name field; spacing is tidied."""
    from employmentmaxxing.companies import NAME_LIMIT, clean_company_name

    for bad in ("", "   ", "\n\t", None, "x" * (NAME_LIMIT + 1)):
        with pytest.raises(InvalidInput) as problem:
            clean_company_name(bad)
        assert problem.value.field == "name"
    assert clean_company_name(" Example\tHealth \r\n Group ") == "Example Health Group"
    assert clean_company_name("x" * NAME_LIMIT) == "x" * NAME_LIMIT


def test_rename_unknown_company_and_new_key(ctx: AppContext) -> None:
    """An unknown id is NotFound. A different name gets a new matching key, so jobs from other
    sources listed under the new name join this company from now on."""
    now = ctx.clock.now()
    with ctx.session_factory() as session, session.begin():
        with pytest.raises(NotFound):
            rename_company(session, 999, NEW_NAME, update_jobs=True)
        company = Company(
            name="ehjb", company_key="ehjb", ats_type="oracle", ats_slug="ehjb/CX_1", created_at=now
        )
        session.add(company)
        session.flush()
        result = rename_company(session, company.id, "Example Health Group, Inc.", update_jobs=True)
        assert (result.jobs_updated, result.applications_updated) == (0, 0)
        assert company.company_key == "example health group"
        company_id = company.id
    posting = NormalizedPosting(
        source="remotive",
        source_job_id="r-1",
        title="Senior Copywriter",
        company_name="Example Health Group",
        url="https://example.com/remotive/r-1",
    )
    with ctx.session_factory() as session, session.begin():
        Ingestor(session, now).ingest("remotive", None, [posting])
    with ctx.session_factory() as session:
        job = session.scalars(select(Job)).one()
        assert (job.company_id, job.company_name) == (company_id, "Example Health Group")
