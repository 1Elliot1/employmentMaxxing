"""Search UI, job detail, job states, demo loading and the JSON API (FR-102, FR-6xx, FR-701, §6.13)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from employmentmaxxing.db.models import Job, UserJobState
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import insert_seed

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


@pytest.fixture
def seeded_client(ctx: AppContext) -> Iterator[TestClient]:
    with ctx.session_factory() as session:
        insert_seed(session, NOW)
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _card_ids(html: str) -> list[int]:
    return [int(i) for i in re.findall(r'<article class="card[^"]*" id="job-(\d+)"', html)]


def test_search_page_full_and_partial(seeded_client: TestClient) -> None:
    full = seeded_client.get("/search")
    assert full.status_code == 200
    assert '<form id="filters"' in full.text
    assert full.headers["vary"] == "HX-Request"
    partial = seeded_client.get("/search", headers={"HX-Request": "true"})
    assert '<form id="filters"' not in partial.text
    assert _card_ids(partial.text) == _card_ids(full.text)
    restore = seeded_client.get(
        "/search", headers={"HX-Request": "true", "HX-History-Restore-Request": "true"}
    )
    assert '<form id="filters"' in restore.text  # back button gets the whole page


def test_AT_SEARCH_10_url_reproduces_ui_state_and_results(seeded_client: TestClient) -> None:
    """AT-SEARCH-10: loading a results URL renders the same filter state and results."""
    url = (
        "/search?q=copywriter&posted_within=7d&include_estimated_dates=false&remote=remote&remote_scope=us"
        "&salary_min=50000&include_unknown_salary=false&hide=&status=open,stale&sort=score"
        "&title_exclude=senior&location=New York, NY;Remote (US)&employment_type=full_time&seniority=mid"
    )
    first = seeded_client.get(url).text
    second = seeded_client.get(url).text
    assert _card_ids(first) == _card_ids(second)
    assert 'id="q" name="q" type="search" value="copywriter"' in first
    assert '<option value="7d" selected>' in first
    assert '<option value="false" selected>No, exact dates only' in first
    assert 'name="remote" value="remote" checked' in first
    assert '<option value="us" selected>' in first
    assert 'value="50000"' in first
    assert '<option value="score" selected>' in first
    assert 'value="New York, NY; Remote (US)"' in first
    assert 'name="employment_type" value="full_time" checked' in first
    assert 'name="seniority" value="mid" checked' in first
    assert 'name="status" value="stale" checked' in first
    assert 'name="hide" value="dismissed" checked' not in first


def test_cards_show_posted_badge_sources_and_flags(seeded_client: TestClient) -> None:
    """FR-603 / NFR-POL-4: posted badge with mark and tooltip, attribution links, also-on, flags."""
    html = seeded_client.get("/search?posted_within=any&hide=&page_size=100").text
    card = re.search(r'<article class="card[^"]*" id="job-38".*?</article>', html, re.S)
    assert card is not None
    text = card.group(0)
    assert 'class="posted posted--exact"' in text and "Posted 1 day ago" in text
    assert "On company site" in text
    assert 'Source: <a href="https://example.com/greenhouse/38"' in text
    assert "also on:" in text and ">LinkedIn</a>" in text and ">Indeed</a>" in text
    staffing = re.search(r'id="job-26".*?</article>', html, re.S)
    assert staffing is not None and "Staffing agency" in staffing.group(0)
    early = re.search(r'id="job-5".*?</article>', html, re.S)
    assert early is not None and "Early" in early.group(0)
    approx = re.search(r'id="job-8".*?</article>', html, re.S)
    assert approx is not None and "posted--approx" in approx.group(0) and "approximate" in approx.group(0)
    estimated = re.search(r'id="job-18".*?</article>', html, re.S)
    assert estimated is not None and "(est.)" in estimated.group(0)


def test_empty_states(ctx: AppContext) -> None:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        empty = client.get("/search").text
        assert "No jobs yet" in empty and "Load sample data" in empty
    with ctx.session_factory() as session:
        insert_seed(session, NOW)
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        none = client.get("/search?q=nothingmatchesthisword").text
        assert "No jobs match" in none and "Posted within" in none


def test_search_hint_and_pagination_links(seeded_client: TestClient) -> None:
    html = seeded_client.get('/search?q="unclosed&posted_within=any').text
    assert "searched for the words instead" in html
    paged = seeded_client.get("/search?posted_within=any&page_size=10").text
    assert "Page 1 of" in paged
    assert 'hx-get="/search?posted_within=any&amp;page=2&amp;page_size=10"' in paged


def test_job_detail_marks_seen_and_shows_postings(seeded_client: TestClient, ctx: AppContext) -> None:
    """FR-701 / FR-606: the detail page has the description, postings, timeline and company; it marks seen."""
    html = seeded_client.get("/jobs/38").text
    assert '<h1 id="job-title">Copywriter</h1>' in html
    assert "Where it&#39;s posted" in html or "Where it's posted" in html
    for name in ("Greenhouse", "LinkedIn", "Indeed"):
        assert f">{name}</a>" in html
    assert "Apply on company site" in html and 'href="https://example.com/greenhouse/38"' in html
    assert "Not scored yet." in html
    with ctx.session_factory() as session:
        state = session.get(UserJobState, 38)
        assert state is not None and state.state == "seen"
        saved = session.get(UserJobState, 23)
        assert saved is not None and saved.state == "saved"
    seeded_client.get("/jobs/23")
    with ctx.session_factory() as session:
        saved = session.get(UserJobState, 23)
        assert saved is not None and saved.state == "saved"  # opening doesn't override saved
    missing = seeded_client.get("/jobs/99999")
    assert missing.status_code == 404 and "isn&#39;t in your list" in missing.text


def test_AT_SEC_06_descriptions_render_sanitized(seeded_client: TestClient, ctx: AppContext) -> None:
    """AT-SEC-06 (descriptions): even HTML stored unsanitized is sanitized on the way out."""
    with ctx.session_factory() as session, session.begin():
        job = session.get(Job, 1)
        assert job is not None
        job.description_html = (
            '<p>Hi</p><script>alert(1)</script><img src=x onerror=alert(2)><a href="javascript:x">y</a>'
        )
    html = seeded_client.get("/jobs/1").text
    body = html.split('id="desc-heading"', 1)[1].split("</section>", 1)[0]
    assert "<p>Hi</p>" in body
    assert "<script" not in body and "onerror" not in body and "javascript:" not in body


def test_AT_SEC_02_job_state_routes_need_htmx_or_token_and_same_origin(
    seeded_client: TestClient, ctx: AppContext
) -> None:
    """AT-SEC-02 on a real route: foreign origin or no HX-Request -> 403; same-origin HTMX -> 200."""
    assert (
        seeded_client.post("/jobs/5/state", data={"state": "saved"}, headers={"Origin": ORIGIN}).status_code
        == 403
    )
    assert (
        seeded_client.post(
            "/jobs/5/state",
            data={"state": "saved"},
            headers={"HX-Request": "true", "Origin": "http://evil.example"},
        ).status_code
        == 403
    )
    ok = seeded_client.post("/jobs/5/state", data={"state": "saved"}, headers=HTMX)
    assert ok.status_code == 200
    assert "Saved ✓" in ok.text
    dismissed = seeded_client.post(
        "/jobs/5/state", data={"state": "dismissed", "reason": "too_senior"}, headers=HTMX
    )
    assert "Dismissed (Too senior)" in dismissed.text
    with ctx.session_factory() as session:
        row = session.get(UserJobState, 5)
        assert row is not None and (row.state, row.dismissed_reason) == ("dismissed", "too_senior")
    assert 5 not in _card_ids(seeded_client.get("/search").text)  # AT-SEARCH-11 via the UI
    token = seeded_client.cookies["employmentmaxxing_csrf"]
    plain = seeded_client.post(
        "/jobs/5/state",
        data={"state": "seen"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": token},
        follow_redirects=False,
    )
    assert plain.status_code == 303 and plain.headers["location"] == "/jobs/5"
    assert seeded_client.post("/jobs/5/state", data={"state": "bogus"}, headers=HTMX).status_code == 400
    assert seeded_client.post("/jobs/9999/state", data={"state": "saved"}, headers=HTMX).status_code == 404


def test_demo_load_button(ctx: AppContext) -> None:
    """FR-102: "Load sample data" fills an empty database, then redirects to Search."""
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        response = client.post("/demo/load", headers=HTMX)
        assert response.status_code == 204
        assert response.headers["hx-redirect"] == "/search?sort=newest"  # every sample job (P-019)
        assert len(_card_ids(client.get("/search?sort=newest").text)) == 25
        plain = client.post(
            "/demo/load",
            headers={"Origin": ORIGIN, "X-CSRF-Token": client.cookies["employmentmaxxing_csrf"]},
            follow_redirects=False,
        )
        assert plain.status_code == 303
    with ctx.session_factory() as session:
        assert len(session.scalars(select(Job.id)).all()) >= 300


def test_api_jobs_and_job_detail(seeded_client: TestClient) -> None:
    """§6.13: GET /api/jobs takes the FR-602 params; GET /api/jobs/{id} returns postings and events."""
    data = seeded_client.get("/api/jobs?posted_within=any&remote=hybrid&page_size=5").json()
    assert data["total"] >= 1 and data["page_size"] == 5
    assert all("Hybrid" in " ".join(card["locations"]) for card in data["results"])
    first = data["results"][0]
    assert {"id", "title", "company", "posted", "sources", "verified", "flags", "state"} <= set(first)
    assert data["query"] == "posted_within=any&remote=hybrid&page_size=5"
    job = seeded_client.get("/api/jobs/38").json()
    assert job["title"] == "Copywriter"
    assert {p["source"] for p in job["postings"]} == {"greenhouse", "linkedin", "indeed"}
    assert job["apply_url"] == "https://example.com/greenhouse/38"
    assert seeded_client.get("/api/jobs/9999").status_code == 404
    hinted = seeded_client.get('/api/jobs?q="broken').json()
    assert hinted["hint"]


def test_api_state_changes(seeded_client: TestClient) -> None:
    ok = seeded_client.post("/api/jobs/5/state", json={"state": "dismissed", "reason": "pay"}, headers=HTMX)
    assert ok.json() == {"job_id": 5, "state": "dismissed", "reason": "pay"}
    odd_reason = seeded_client.post(
        "/api/jobs/5/state", json={"state": "dismissed", "reason": "meh"}, headers=HTMX
    )
    assert odd_reason.json()["reason"] is None
    assert seeded_client.post("/api/jobs/5/state", json={"state": "bogus"}, headers=HTMX).status_code == 400
    assert seeded_client.post("/api/jobs/999/state", json={"state": "saved"}, headers=HTMX).status_code == 404
    assert (
        seeded_client.post(
            "/api/jobs/5/state", json={"state": "saved"}, headers={"Origin": ORIGIN}
        ).status_code
        == 403
    )


def test_company_blocklist_setting_hides_companies(seeded_client: TestClient, ctx: AppContext) -> None:
    from employmentmaxxing.db.models import Setting

    with ctx.session_factory() as session, session.begin():
        session.add(Setting(key="company_blocklist", value=["Globex"]))
    data = seeded_client.get("/api/jobs?posted_within=any&page_size=100").json()
    assert not [c for c in data["results"] if c["company"].startswith("Globex")]


def test_broken_profiles_file_shows_a_message(seeded_client: TestClient, ctx: AppContext) -> None:
    ctx.paths.role_profiles_path.write_text("profiles: [\n  - id: x\n", encoding="utf-8")
    html = seeded_client.get("/search").text
    assert "role profiles file has a problem" in html
    assert "not valid YAML" in html
