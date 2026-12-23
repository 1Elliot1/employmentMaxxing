"""Setup wizard (FR-101, FR-104) and role-profile editor (FR-103) over HTTP."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from employmentmaxxing.config import load_secrets, load_settings
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.ingest.orchestrator import source_enabled
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import insert_seed

ORIGIN = "http://127.0.0.1:8765"
HTMX = {"HX-Request": "true", "Origin": ORIGIN}
KEY = "adzuna-canary-key-12345"


@pytest.fixture
def client(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(create_app(ctx), base_url=ORIGIN) as test_client:
        yield test_client


def wizard(**overrides: Any) -> dict[str, Any]:
    form: dict[str, Any] = {
        "profiles": ["copywriting-content"],
        "locations": "Remote (US)\nNew York, NY",
        "remote": "remote_or_hybrid",
        "sources": ["greenhouse", "remotive", "wwr", "adzuna"],
        "ADZUNA_APP_ID": "app-id-1",
        "ADZUNA_APP_KEY": KEY,
        "USAJOBS_API_KEY": "",
        "refresh_interval_hours": "12",
        "contact_email": "me@example.com",
    }
    form.update(overrides)
    return form


# ---------------------------------------------------------------- wizard


def test_wizard_first_run_page(client: TestClient) -> None:
    """FR-101: profiles, locations, sources + key fields + signup links, scraper notice, cadence, email."""
    page = client.get("/setup").text
    assert "Welcome! Let's set up your job search" in page
    for name in (
        "Copywriting &amp; Content",
        "Marketing &amp; Advertising",
        "Security Engineering &amp; Automation",
    ):
        assert name in page
    assert "A blank profile I&#39;ll fill in" in page
    for cls in REGISTRY.values():
        listed = f'name="sources" value="{cls.id}"' in page
        assert listed is (cls.kind != "scraper")  # the plugin's sites have their own question (step 4)
    assert 'type="password"' in page and "data-toggle-secret" in page and "Not set." in page
    assert (
        "https://developer.adzuna.com/signup" in page and "https://developer.usajobs.gov/apirequest/" in page
    )
    assert "may block your IP address temporarily" in page
    assert re.search(r'name="scraper" value="on" disabled', page)
    assert '<option value="6" selected>6 hours</option>' in page
    assert 'name="contact_email"' in page


def test_wizard_saves_everything(client: TestClient, ctx: AppContext) -> None:
    """FR-101/104: profiles, config, secrets and source switches are written and applied live."""
    response = client.post("/setup", data=wizard(), headers=HTMX)
    assert response.status_code == 204
    assert response.headers["hx-redirect"] == "/search?welcome=1&profile=copywriting-content"
    profiles = load_profiles(ctx.paths)
    assert profiles.is_user_file and [p.id for p in profiles.profiles] == ["copywriting-content"]
    chosen = profiles.profiles[0]
    assert chosen.enabled and chosen.locations == ("Remote (US)", "New York, NY")
    assert chosen.remote == "remote_or_hybrid" and "copywriter" in chosen.title_any
    settings = load_settings(ctx.paths)
    assert (settings.contact_email, settings.refresh_interval_hours) == ("me@example.com", 12)
    assert "# Secrets (API keys, SMTP password) never go in this file" in ctx.paths.config_path.read_text()
    assert load_secrets(ctx.paths) == {"ADZUNA_APP_ID": "app-id-1", "ADZUNA_APP_KEY": KEY}
    assert (
        KEY not in ctx.paths.config_path.read_text() and KEY not in ctx.paths.role_profiles_path.read_text()
    )
    with ctx.session_factory() as session:
        enabled = {cid for cid, cls in REGISTRY.items() if source_enabled(session, cls)}
    assert enabled == {"greenhouse", "remotive", "wwr", "adzuna"}
    assert ctx.secrets["ADZUNA_APP_KEY"] == KEY and ctx.contact_email == "me@example.com"
    assert "me@example.com" in ctx.user_agent
    again = client.get("/setup").text
    assert KEY not in again and "A key is saved. Leave this empty to keep it." in again
    assert "Welcome!" not in again and "(yours)" in again
    assert client.get("/", follow_redirects=False).headers["location"] == "/today"
    sources = client.get("/sources").text
    assert "Needs Adzuna" not in sources


def test_wizard_keeps_and_removes_keys(client: TestClient, ctx: AppContext) -> None:
    client.post("/setup", data=wizard(), headers=HTMX)
    client.post("/setup", data=wizard(ADZUNA_APP_ID="", ADZUNA_APP_KEY=""), headers=HTMX)
    assert load_secrets(ctx.paths)["ADZUNA_APP_KEY"] == KEY  # empty fields keep saved keys
    client.post(
        "/setup", data=wizard(ADZUNA_APP_ID="", ADZUNA_APP_KEY="", remove_ADZUNA_APP_KEY="1"), headers=HTMX
    )
    assert load_secrets(ctx.paths) == {"ADZUNA_APP_ID": "app-id-1"} and "ADZUNA_APP_KEY" not in ctx.secrets


def test_wizard_unchecking_a_profile_turns_it_off(client: TestClient, ctx: AppContext) -> None:
    client.post(
        "/setup", data=wizard(profiles=["copywriting-content", "marketing-advertising"]), headers=HTMX
    )
    client.post(
        "/setup", data=wizard(profiles=["marketing-advertising", "my-profile"], locations=""), headers=HTMX
    )
    profiles = {p.id: p for p in load_profiles(ctx.paths).profiles}
    assert not profiles["copywriting-content"].enabled and profiles["marketing-advertising"].enabled
    assert profiles["marketing-advertising"].locations == ("Remote (US)", "New York, NY")  # kept
    assert profiles["my-profile"].enabled and profiles["my-profile"].title_any == ()


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"profiles": []}, "Pick at least one role profile"),
        ({"contact_email": "not-an-email"}, "Your email doesn&#39;t look like an email address"),
        ({"ADZUNA_APP_KEY": "has spaces in it"}, "ADZUNA_APP_KEY contains spaces"),
        ({"remote": "teleport"}, "Pick a remote preference"),
        ({"refresh_interval_hours": "soon"}, "Pick how often to refresh"),
    ],
)
def test_wizard_errors_change_nothing(
    client: TestClient, ctx: AppContext, overrides: dict[str, Any], message: str
) -> None:
    response = client.post("/setup", data=wizard(**overrides), headers=HTMX)
    assert response.status_code == 200 and message in response.text and 'id="setup-form"' in response.text
    assert "<html" not in response.text  # just the form, swapped in place
    assert not ctx.paths.role_profiles_path.exists() and not ctx.paths.secrets_path.exists()
    plain = client.post(
        "/setup", data=wizard(**overrides), headers={"Origin": ORIGIN, "X-CSRF-Token": _token(client)}
    )
    assert plain.status_code == 400 and "<html" in plain.text


def _token(client: TestClient) -> str:
    match = re.search(r'"X-CSRF-Token": "([^"]+)"', client.get("/setup").text)
    assert match
    return match.group(1)


@pytest.mark.parametrize(
    "broken", [b"version: 1\nprofiles:\n  - id: mine\n    title_any: [writer\n", b"profiles: []\n# caf\xe9\n"]
)
def test_P097_setup_never_replaces_a_profiles_file_it_cant_read(
    client: TestClient, ctx: AppContext, broken: bytes
) -> None:
    """A bracket left open (or a file saved in another encoding) used to be replaced by the ticked
    starters. Setup now says so, links to the editor, and saves nothing until it's fixed."""
    ctx.paths.role_profiles_path.write_bytes(broken)
    page = client.get("/setup")
    assert page.status_code == 200
    assert "Your profiles file has a problem" in page.text and 'href="/profiles/yaml"' in page.text
    saved = client.post("/setup", data=wizard(), headers=HTMX)
    assert "Nothing was saved" in saved.text and "HX-Redirect" not in saved.headers
    assert ctx.paths.role_profiles_path.read_bytes() == broken
    assert not ctx.paths.secrets_path.exists() and not ctx.paths.config_path.exists()
    editor = client.get("/profiles/yaml")  # where the link goes, whatever is wrong with the file
    assert editor.status_code == 200 and "profiles:" in editor.text
    fixed = "version: 1\nprofiles:\n  - id: mine\n    name: Mine\n    title_any: [writer]\n"
    assert client.post("/profiles/yaml", data={"text": fixed}, headers=HTMX).status_code == 204
    assert "has a problem" not in client.get("/setup").text
    assert client.post("/setup", data=wizard(), headers=HTMX).status_code == 204
    assert {"mine", "copywriting-content"} <= {p.id for p in load_profiles(ctx.paths).profiles}


def test_wizard_plain_post_redirects(client: TestClient) -> None:
    response = client.post(
        "/setup",
        data=wizard(),
        headers={"Origin": ORIGIN, "X-CSRF-Token": _token(client)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/search?welcome=1&profile=copywriting-content"


# ---------------------------------------------------------------- profile editor


def test_profiles_page_shows_starters_then_own(client: TestClient, ctx: AppContext) -> None:
    page = client.get("/profiles").text
    assert "built-in starter profiles" in page and "Copywriting &amp; Content" in page
    assert 'href="/search?profile=copywriting-content"' in page
    client.post("/setup", data=wizard(), headers=HTMX)
    page = client.get("/profiles").text
    assert "built-in starter" not in page and "Marketing &amp; Advertising" not in page


def edit_form(ctx: AppContext, profile_id: str, **changes: Any) -> dict[str, Any]:
    """The editor's fields for an existing profile, with changes."""
    profile = load_profiles(ctx.paths).get(profile_id)
    assert profile is not None
    form: dict[str, Any] = {
        "name": profile.name,
        "enabled": "on" if profile.enabled else "",
        "title_any": "\n".join(profile.title_any),
        "title_exclude": "\n".join(profile.title_exclude),
        "keywords_any": "\n".join(profile.keywords_any),
        "keywords_exclude": "\n".join(profile.keywords_exclude),
        "locations": "\n".join(profile.locations),
        "seniority_exclude": list(profile.seniority_exclude),
        "employment_types": list(profile.employment_types),
        "max_years_required": "" if profile.max_years_required is None else str(profile.max_years_required),
        "min_salary": "" if profile.min_salary is None else str(profile.min_salary),
        "remote": profile.remote,
        "remote_scope": profile.remote_scope,
        "sources.api_queries": "\n".join(profile.sources.get("api_queries") or []),
        "sources.problogger": "on" if profile.sources.get("problogger") else "",
    }
    form.update(changes)
    return form


def _api_ids(client: TestClient, query: str) -> set[int]:
    ids: set[int] = set()
    page = 1
    while True:
        body = client.get(f"/api/jobs?{query}&page_size=100&page={page}").json()
        ids |= {card["id"] for card in body["results"]}
        if page >= body["pages"]:
            return ids
        page += 1


def test_AT_SEARCH_08_live_profile_edits_change_results(client: TestClient, ctx: AppContext) -> None:
    """AT-SEARCH-08 with live profiles: an edit saved in the editor changes `profile=` results at once."""
    with ctx.session_factory() as session:
        insert_seed(session, ctx.clock.now())
    before = _api_ids(client, "profile=copywriting-content&posted_within=any")
    editors = {9, 10, 32, 112}  # "Zephyrword Editor", "Associate Editor", "Copy Editor", "Editor"
    assert editors <= before
    form = edit_form(ctx, "copywriting-content")
    form["title_exclude"] += "\neditor"
    saved = client.post("/profiles/copywriting-content", data=form, headers=HTMX)
    assert saved.status_code == 204 and saved.headers["hx-redirect"] == "/profiles"
    after = _api_ids(client, "profile=copywriting-content&posted_within=any")
    assert before - after == editors and after < before
    stored = load_profiles(ctx.paths).get("copywriting-content")
    assert stored is not None and "editor" in stored.title_exclude
    assert stored.sources.get("wwr_categories") == ["sales-and-marketing", "all-other"]  # untouched keys kept


def test_profile_editor_form_and_errors(client: TestClient, ctx: AppContext) -> None:
    page = client.get("/profiles/security-engineering-automation").text
    assert 'name="title_any"' in page and "detection engineer" in page and 'value="lead_plus" checked' in page
    assert client.get("/profiles/nope").status_code == 404
    bad = edit_form(ctx, "copywriting-content", max_years_required="five", name="")
    response = client.post("/profiles/copywriting-content", data=bad, headers=HTMX)
    assert response.status_code == 200 and "Most years of experience must be a whole number" in response.text
    assert "Give the profile a name." in response.text and not ctx.paths.role_profiles_path.exists()
    weird = edit_form(ctx, "copywriting-content", remote="teleport")
    assert (
        "remote must be one of" in client.post("/profiles/copywriting-content", data=weird, headers=HTMX).text
    )
    assert client.post("/profiles/nope", data=bad, headers=HTMX).status_code == 404


def test_new_toggle_and_delete_profiles(client: TestClient, ctx: AppContext) -> None:
    form = {
        "name": "Grant Writing",
        "enabled": "on",
        "title_any": "grant writer\ngrants",
        "remote": "any",
        "remote_scope": "us",
    }
    assert client.get("/profiles/new").status_code == 200
    assert client.post("/profiles/new", data=form, headers=HTMX).status_code == 204
    created = load_profiles(ctx.paths).get("grant-writing")
    assert (
        created is not None
        and created.title_any == ("grant writer", "grants")
        and created.remote_scope == "us"
    )
    duplicate = client.post("/profiles/new", data={**form, "id": "grant-writing"}, headers=HTMX)
    assert "already a profile" in duplicate.text
    assert client.post("/profiles/grant-writing/toggle", headers=HTMX).headers["hx-refresh"] == "true"
    assert load_profiles(ctx.paths).get("grant-writing").enabled is False  # type: ignore[union-attr]
    assert client.post("/profiles/grant-writing/delete", headers=HTMX).status_code == 204
    assert load_profiles(ctx.paths).get("grant-writing") is None
    assert client.post("/profiles/grant-writing/delete", headers=HTMX).status_code == 404
    assert client.post("/profiles/copywriting-content/explode", headers=HTMX).status_code == 400


def test_yaml_editor_validates_before_saving(client: TestClient, ctx: AppContext) -> None:
    """FR-103: bad YAML gives a clear error and never replaces the file or crashes the app."""
    text = client.get("/profiles/yaml").text
    assert "copywriting-content" in text and "role_profiles.yaml" in text
    good = "profiles:\n  - id: writing\n    name: Writing\n    title_any: [writer]\n"
    assert client.post("/profiles/yaml", data={"text": good}, headers=HTMX).status_code == 204
    broken = client.post("/profiles/yaml", data={"text": "profiles:\n  - id: [unclosed\n"}, headers=HTMX)
    # P-106: HTMX puts only a 200 on the page.
    assert broken.status_code == 200
    assert "Not saved: role_profiles.yaml is not valid YAML (line" in broken.text
    assert yaml.safe_load(ctx.paths.role_profiles_path.read_text())["profiles"][0]["id"] == "writing"
    ctx.paths.role_profiles_path.write_text("profiles: {oops: 1}\n", encoding="utf-8")  # broken by hand
    page = client.get("/profiles").text
    assert "Your profiles file has a problem" in page and "top-level" in page
    assert "profiles: {oops: 1}" in client.get("/profiles/yaml").text
    blocked = client.post("/profiles/new", data={"name": "X"}, headers=HTMX)
    assert "Fix it in the YAML editor first" in blocked.text
    assert client.post("/profiles/writing/toggle", headers=HTMX).status_code == 409
    assert client.get("/search").status_code == 200  # the app still works


def test_profile_form_source_fields(client: TestClient, ctx: AppContext) -> None:
    """Source lists sent by the form replace the old ones; the ProBlogger box can be unticked."""
    form = edit_form(
        ctx, "copywriting-content", **{"sources.wwr_categories": "design\n", "sources.shown": "1"}
    )
    form.pop("sources.problogger")
    assert client.post("/profiles/copywriting-content", data=form, headers=HTMX).status_code == 204
    stored = load_profiles(ctx.paths).get("copywriting-content")
    assert stored is not None and stored.sources["wwr_categories"] == ["design"]
    assert stored.sources["problogger"] is False and stored.sources["jobicy_industries"] == [
        "copywriting",
        "marketing",
    ]
