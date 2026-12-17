"""Patch round 4 (docs/PROBLEMS.md P-026 and P-034), checked over HTTP. P-018 (doctor's reachability
check) is tested in tests/integration/test_cli.py and tests/unit/test_reachability.py."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from employmentmaxxing.connectors.plugins import scraper_policy
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.ingest.orchestrator import set_source_enabled, source_enabled
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app

ORIGIN = "http://127.0.0.1:8765"
WEB = Path(__file__).resolve().parents[3] / "src" / "employmentmaxxing" / "web"


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _section(page: str, start: str, end: str) -> str:
    return page[page.index(start) : page.index(end, page.index(start))]


def test_P026_company_boards_fold_into_one_line(web: TestClient) -> None:
    """The company-board systems sit in one closed fold with a count; the job sites stay listed."""
    page = web.get("/setup").text
    step = _section(page, 'id="sources"', "</fieldset>")
    fold = _section(step, '<details class="setup-boards">', "</details>")
    boards = [cls for cls in REGISTRY.values() if cls.kind == "ats"]
    sites = [cls for cls in REGISTRY.values() if cls.kind not in {"ats", "scraper"}]
    assert "used for the companies you watch" in fold
    assert f"({len(boards)} of {len(boards)} on)" in fold
    for cls in boards:
        assert f'name="sources" value="{cls.id}"' in fold
        assert cls.policy.good_for not in step  # the technical blurbs are gone
    outside = step.replace(fold, "")
    for cls in sites:
        assert f'name="sources" value="{cls.id}"' in outside
    for jargon in ("true first-published dates", "schema.org JobPosting"):
        assert jargon not in step


def test_P026_the_fold_counts_boards_that_are_off(web: TestClient, ctx: AppContext) -> None:
    with ctx.session_factory() as session:
        set_source_enabled(session, "workday", False)
        session.commit()
    boards = sum(cls.kind == "ats" for cls in REGISTRY.values())
    page = web.get("/setup").text
    enabled = sum(cls.policy.default_enabled for cls in REGISTRY.values() if cls.kind == "ats") - 1
    assert f"({enabled} of {boards} on)" in page
    assert not re.search(r'value="workday" checked', page)


def test_P026_plugin_step_is_short_when_the_plugin_isnt_installed(web: TestClient) -> None:
    """Step 4 stays (FR-101: the toggle, off, with its notice), but the notice is folded away."""
    assert not scraper_policy.installed()
    page = web.get("/setup").text
    step = _section(page, "4. LinkedIn and Indeed", "</fieldset>")
    assert re.search(r'name="scraper" value="on" disabled', step)
    notice = _section(step, '<details class="setup-notice">', "</details>")
    assert "may block your IP address temporarily" in notice
    assert step.count('class="notice"') == 1  # only inside the fold


def test_P026_plugin_step_shows_the_notice_when_installed(
    web: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scraper_policy, "installed", lambda: True)
    page = web.get("/setup").text
    step = _section(page, "4. LinkedIn and Indeed", "</fieldset>")
    assert "setup-notice" not in step
    assert "may block your IP address temporarily" in step
    assert re.search(r'name="scraper" value="on"(?! disabled)', step)


def test_P026_saving_with_the_fold_closed_keeps_the_boards_on(web: TestClient, ctx: AppContext) -> None:
    """A closed <details> still submits its checkboxes: saving Setup doesn't turn the boards off."""
    page = web.get("/setup").text
    ticked = re.findall(r'name="sources" value="([a-z_]+)" checked', page)
    form = {
        "profiles": "copywriting-content",
        "locations": "",
        "remote": "keep",
        "sources": ticked,
        "refresh_interval_hours": "6",
        "contact_email": "",
    }
    response = web.post("/setup", data=form, headers={"HX-Request": "true", "Origin": ORIGIN})
    assert response.status_code == 204, response.text
    with ctx.session_factory() as session:
        for cls in REGISTRY.values():
            if cls.kind == "ats":
                assert source_enabled(session, cls) is cls.policy.default_enabled


def test_P034_saved_searches_stack_on_narrow_screens() -> None:
    """Below 48rem the table becomes one card per search; the Email me cell keeps its label."""
    css = (WEB / "static" / "css" / "tracker.css").read_text(encoding="utf-8")
    block = css[css.index("@media (max-width: 47.99rem)") :]
    assert ".saved-table tr" in block and "display: block" in block
    assert "content: attr(data-label)" in block
    template = (WEB / "templates" / "partials" / "saved_list.html").read_text(encoding="utf-8")
    assert 'class="saved-table__notify" data-label="Email me"' in template
