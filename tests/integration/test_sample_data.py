"""Sample data is marked as such and can be removed without touching real data (FR-102)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from typer.testing import CliRunner

from employmentmaxxing.cli import app as cli_app
from employmentmaxxing.db.models import Application, Company, Job, Posting, SavedSearch, Setting
from employmentmaxxing.demo import (
    DEMO_FLAG,
    demo_loaded,
    is_sample_url,
    load_demo,
    remove_demo,
    sample_job_ids,
)
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.tracker.service import TrackerConfig, track_job
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job, watch

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _real_data(ctx: AppContext) -> tuple[int, int, int]:
    """A real job (added before the samples, so its company gets the demo tag), an application
    for it, the user's own saved search and a watched company. Returns (job, application, search)."""
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        job = insert_job(
            session,
            source="lever",
            posted=now - timedelta(days=1),
            now=now,
            title="Real Copywriter",
            company="Umbrella",
            url="https://jobs.lever.co/umbrella/11111111-2222-3333-4444-555555555555",
        )
        application = track_job(session, job.id, "applied", now, TrackerConfig.from_context(ctx))
        saved = create_saved(session, "My writing search", "q=writer", now)
        session.commit()
        ids = (int(job.id), int(application.id), int(saved.id))
    watch(ctx, "greenhouse", "globex", "Globex")
    return ids


def _count(ctx: AppContext, model: type) -> int:
    with ctx.session_factory() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def test_is_sample_url() -> None:
    assert is_sample_url("https://example.com/demo/remotive/12")
    assert not is_sample_url("https://example.com/careers/12")
    assert not is_sample_url("https://jobs.lever.co/umbrella/1")
    assert not is_sample_url(None) and not is_sample_url("")


def test_remove_demo_removes_samples_and_keeps_real_data(ctx: AppContext) -> None:
    """Sample jobs, their applications, the sample saved search and the made-up companies go;
    the real job, its application, the user's saved search and the watched company stay."""
    job_id, application_id, search_id = _real_data(ctx)
    load_demo(ctx)
    with ctx.session_factory() as session:
        samples = sample_job_ids(session)
        assert len(samples) > 100 and job_id not in samples and demo_loaded(session)
    applications_before = _count(ctx, Application)
    assert applications_before > 1

    removed = remove_demo(ctx)

    assert removed.jobs == len(samples)
    assert removed.applications == applications_before - 1
    assert removed.saved_searches == 1 and removed.companies > 0
    with ctx.session_factory() as session:
        assert sample_job_ids(session) == [] and not demo_loaded(session)
        assert session.get(Setting, DEMO_FLAG) is None
        assert [j.id for j in session.scalars(select(Job))] == [job_id]
        assert (
            session.scalar(select(func.count()).select_from(Posting).where(Posting.url.like("%/demo/%"))) == 0
        )
        assert [a.id for a in session.scalars(select(Application))] == [application_id]
        assert [s.id for s in session.scalars(select(SavedSearch))] == [search_id]
        names = set(session.scalars(select(Company.name)))
    assert {"Umbrella", "Globex"} <= names  # the real job's company (tagged demo) and the watched one
    assert len(names) == 2
    assert web_search_count(ctx, '"Real Copywriter"') == 1  # the search index still finds the real job
    assert web_search_count(ctx, "writer") == 1  # and no longer finds the removed samples


def web_search_count(ctx: AppContext, words: str) -> int:
    """Rows the full-text index finds (deleted jobs must be gone from it too)."""
    from sqlalchemy import text

    with ctx.session_factory() as session:
        rows = session.execute(text("SELECT rowid FROM job_fts WHERE job_fts MATCH :q"), {"q": words})
        return len(list(rows))


def test_remove_demo_twice_and_reload(ctx: AppContext) -> None:
    """Removing with nothing loaded is harmless, and the samples can be loaded again."""
    assert remove_demo(ctx).jobs == 0
    first = load_demo(ctx)
    remove_demo(ctx)
    again = load_demo(ctx)
    assert not again.already_loaded and again.jobs == first.jobs


def test_sample_jobs_are_marked_and_offer_no_listing(ctx: AppContext, web: TestClient) -> None:
    """Cards say "Sample", link nowhere, and the job page explains; real jobs keep their links."""
    job_id, _, _ = _real_data(ctx)
    load_demo(ctx)
    with ctx.session_factory() as session:
        sample_id = sample_job_ids(session)[0]
    search = web.get("/search?posted_within=any&page_size=100").text
    assert "example.com/demo" not in search
    sample_card = web.get(f"/jobs/{sample_id}").text
    assert "made-up sample job" in sample_card and "example.com/demo" not in sample_card
    assert 'href="/settings#sample-data"' in sample_card
    real_page = web.get(f"/jobs/{job_id}").text
    assert "jobs.lever.co/umbrella" in real_page and "made-up sample job" not in real_page


def test_settings_remove_sample_data(ctx: AppContext, web: TestClient) -> None:
    """Settings shows the Sample data section only while samples exist, and removes them."""
    _real_data(ctx)
    assert "Sample data" not in web.get("/settings").text
    load_demo(ctx)
    page = web.get("/settings").text
    assert 'id="sample-data"' in page and "Remove sample data" in page
    done = web.post("/settings/remove-sample", headers=HTMX)
    assert done.status_code == 200
    assert (
        "Removed" in done.text
        and "sample jobs" in done.text
        and "Your own data wasn&#39;t touched" in done.text
    )
    assert 'id="sample-data"' not in done.text
    assert _count(ctx, Job) == 1
    refused = web.post("/settings/remove-sample", headers={"HX-Request": "true"})  # no Origin
    assert refused.status_code == 403


def test_cli_demo_remove(ctx: AppContext) -> None:
    load_demo(ctx)
    ctx.close()
    result = CliRunner().invoke(cli_app, ["demo", "--remove", "--data-dir", str(ctx.paths.data_dir)])
    assert result.exit_code == 0, result.output
    assert "Removed" in result.output and "sample jobs" in result.output
