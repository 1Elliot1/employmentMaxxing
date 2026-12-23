"""The Settings list of companies to hide, and clearing the filters on Search (P-111, P-113)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}


@pytest.fixture
def web(ctx: AppContext) -> Iterator[TestClient]:
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        for company in ("Acme", "Globex"):
            insert_job(session, source="remotive", posted=now - timedelta(days=1), now=now, company=company)
    with TestClient(create_app(ctx), base_url=ORIGIN) as client:
        yield client


def _companies(client: TestClient, url: str = "/search") -> set[str]:
    page = client.get(url).text
    return {name for name in ("Acme", "Globex") if re.search(rf"<article(?s:.)*?{name}", page)}


def test_companies_hidden_in_settings_stay_hidden(web: TestClient) -> None:
    assert _companies(web) == {"Acme", "Globex"}
    assert 'href="/settings#hidden-companies">add it in Settings' in web.get("/search").text
    saved = web.post("/settings/hidden-companies", data={"companies": "Globex\r\n\r\nglobex"}, headers=HTMX)
    assert "Saved: 1 company hidden everywhere." in saved.text
    assert ">Globex</textarea>" in saved.text
    for _ in range(2):  # and it is still there on the next visit
        results = web.get("/search", headers={"HX-Request": "true"}).text
        assert "Acme" in results and "Globex" not in results
    assert "Hidden in every search: Globex." in web.get("/search").text
    emptied = web.post("/settings/hidden-companies", data={"companies": ""}, headers=HTMX)
    assert "Saved: no companies hidden everywhere." in emptied.text
    assert "Globex" in web.get("/search", headers={"HX-Request": "true"}).text


def test_too_many_hidden_companies_change_nothing(web: TestClient) -> None:
    web.post("/settings/hidden-companies", data={"companies": "Globex"}, headers=HTMX)
    names = "\n".join(f"Acme {n}" for n in range(501))
    refused = web.post("/settings/hidden-companies", data={"companies": names}, headers=HTMX)
    assert "Nothing was saved: up to 500 companies" in refused.text
    assert ">Globex</textarea>" in refused.text


def test_saving_the_list_needs_the_same_site(web: TestClient) -> None:
    headers = {"HX-Request": "true", "Origin": "https://evil.example"}
    assert (
        web.post("/settings/hidden-companies", data={"companies": "Acme"}, headers=headers).status_code == 403
    )
    assert _companies(web) == {"Acme", "Globex"}


def test_clear_all_filters_also_clears_the_profile(web: TestClient, ctx: AppContext) -> None:
    """P-111: the link went to plain /search, which opens the last profile again (D-093)."""
    ctx.paths.role_profiles_path.write_text(
        "version: 1\nprofiles:\n  - {id: editors, name: Editors, title_any: [editor], remote: any}\n",
        encoding="utf-8",
    )
    page = web.get("/search?profile=editors").text
    assert "No jobs match" in page
    links = re.findall(r'<a href="([^"]+)">Clear all filters</a>', page)
    assert len(links) == 2  # under the filters, and in the empty result
    assert web.get("/search", follow_redirects=False).status_code == 303
    for link in links:
        web.get("/search?profile=editors")
        cleared = web.get(link, follow_redirects=False)
        assert cleared.status_code == 200 and "No jobs match" not in cleared.text
        assert web.get("/search", follow_redirects=False).status_code == 200  # forgotten, not just skipped
