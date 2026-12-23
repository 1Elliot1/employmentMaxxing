"""Web layer: health API, status page, error pages and request hardening (NFR-SEC-2..4)."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from employmentmaxxing.web.security import CSP, CSRF_COOKIE, allowed_host_headers

ORIGIN = "http://127.0.0.1:8765"
EXPECTED_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
)


def _app_with_test_routes(ctx: AppContext, **kwargs: object) -> FastAPI:
    app = create_app(ctx, **kwargs)  # type: ignore[arg-type]

    @app.post("/api/_echo")
    def echo() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/_boom")
    def boom(request: Request) -> None:
        raise RuntimeError("kaboom with app_key=CANARY-SECRET-xyz")

    @app.get("/api/_boom")
    def api_boom() -> None:
        raise RuntimeError("kaboom")

    return app


@pytest.fixture
def test_client(ctx: AppContext) -> Iterator[TestClient]:
    with TestClient(_app_with_test_routes(ctx), base_url=ORIGIN, raise_server_exceptions=False) as client:
        yield client


def test_AT_PLAT_02_health_endpoint(client: TestClient) -> None:
    """AT-PLAT-02: GET /api/health -> 200 {"status":"ok"}."""
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_home_redirects_to_setup_then_today(client: TestClient, ctx: AppContext) -> None:
    """FR-101: the very first visit opens the setup wizard; afterwards home is Today (ROADMAP 6)."""
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/setup"
    ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")  # set up by hand
    assert client.get("/", follow_redirects=False).headers["location"] == "/today"


def test_status_page_shows_checks_and_counts(client: TestClient, ctx: AppContext) -> None:
    response = client.get("/status")
    assert response.status_code == 200
    html = response.text
    assert "<h1>Status</h1>" in html
    assert "Everything is in place." in html
    assert "migrations current" in html
    assert str(ctx.paths.data_dir) in html
    assert re.search(r"<dt>Jobs</dt><dd>0</dd>", html)
    assert 'href="/settings" aria-current="true">Settings' in html  # Status lives under Settings (D-067)
    # relative time with the absolute time on hover (NFR-UX-1)
    assert '<time datetime="2026-12-09T15:00:00+00:00" title="Dec 9, 2026' in html
    assert ">just now</time>" in html
    # every status label is text, not just color
    assert re.search(r'class="badge badge--ok">OK<', html)


def test_static_assets_are_served(client: TestClient) -> None:
    css = client.get("/static/css/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert client.get("/static/favicon.svg").status_code == 200


def test_every_kind_of_text_box_is_styled() -> None:
    """P-163: email, link, password and time boxes looked different from the rest."""
    from employmentmaxxing.web.app import STATIC_DIR

    templates = STATIC_DIR.parent / "templates"
    pages = "".join(p.read_text(encoding="utf-8") for p in templates.rglob("*.html"))
    used = set(re.findall(r'<input\b[^>]*?\btype="(\w+)"', pages))
    boxes = used - {"hidden", "checkbox", "radio", "file"}
    assert {"text", "email", "password"} <= boxes
    css = (STATIC_DIR / "css" / "app.css").read_text(encoding="utf-8")
    assert [kind for kind in sorted(boxes) if f'input[type="{kind}"]' not in css] == []


def test_static_links_carry_a_content_fingerprint(client: TestClient) -> None:
    """Stylesheet and script links end in ?v=<hash of the file>, so an updated file is fetched
    again instead of a stale cached copy being reused."""
    import hashlib

    from employmentmaxxing.web.app import STATIC_DIR, asset_version

    html = client.get("/status").text
    for path in ("css/app.css", "css/theme-terminal.css", "js/app.js", "vendor/htmx.min.js"):
        digest = hashlib.sha256((STATIC_DIR / path).read_bytes()).hexdigest()[:10]
        assert f"/static/{path}?v={digest}" in html
    assert asset_version("no/such/file.css") == "0"
    assert client.get(f"/static/css/app.css?v={asset_version('css/app.css')}").status_code == 200


def test_AT_SEC_01_csp_header_exact_on_html_and_json(client: TestClient) -> None:
    """AT-SEC-01: the exact NFR-SEC-2 CSP is on every response, with the other security headers."""
    assert CSP == EXPECTED_CSP
    for path in ("/status", "/api/health", "/does-not-exist", "/static/css/app.css"):
        response = client.get(path)
        assert response.headers["content-security-policy"] == EXPECTED_CSP, path
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "same-origin"


def test_AT_SEC_01_rendered_pages_have_no_inline_script_or_handlers(client: TestClient) -> None:
    """AT-SEC-01: rendered HTML has no inline <script>, style attributes or on* handlers."""
    for path in ("/status", "/does-not-exist"):
        html = client.get(path).text
        assert not re.search(r"<script(?![^>]*\bsrc=)", html, re.IGNORECASE), path
        assert not re.search(r"\son[a-z]+\s*=", html, re.IGNORECASE), path
        assert not re.search(r"\sstyle\s*=", html, re.IGNORECASE), path


def test_AT_SEC_02_post_without_htmx_header_or_token_is_rejected(test_client: TestClient) -> None:
    """AT-SEC-02: same-origin POST without HX-Request or a CSRF token -> 403."""
    response = test_client.post("/api/_echo", headers={"Origin": ORIGIN})
    assert response.status_code == 403
    assert "CSRF" in response.text


def test_AT_SEC_02_post_with_foreign_origin_is_rejected(test_client: TestClient) -> None:
    """AT-SEC-02: a foreign Origin -> 403 even with HX-Request, and a missing Origin/Referer -> 403."""
    for headers in (
        {"Origin": "http://evil.example", "HX-Request": "true"},
        {"Origin": "null", "HX-Request": "true"},
        {"Referer": "http://evil.example/page", "HX-Request": "true"},
        {"HX-Request": "true"},
    ):
        response = test_client.post("/api/_echo", headers=headers)
        assert response.status_code == 403, headers
    for method in ("put", "patch", "delete"):
        assert (
            test_client.request(method, "/api/_echo", headers={"Origin": "http://evil.example"}).status_code
            == 403
        )


def test_AT_SEC_02_same_origin_htmx_post_is_allowed(test_client: TestClient) -> None:
    """AT-SEC-02: a same-origin HTMX POST -> 2xx (Origin or, failing that, Referer)."""
    ok = test_client.post("/api/_echo", headers={"Origin": ORIGIN, "HX-Request": "true"})
    assert ok.status_code == 200
    assert ok.json() == {"ok": True}
    via_referer = test_client.post(
        "/api/_echo", headers={"Referer": f"{ORIGIN}/status", "HX-Request": "true"}
    )
    assert via_referer.status_code == 200


def test_AT_SEC_02_csrf_token_must_match_cookie(test_client: TestClient) -> None:
    """AT-SEC-02: the non-HTMX path needs X-CSRF-Token equal to the SameSite=Strict cookie."""
    page = test_client.get("/status")
    set_cookie = page.headers["set-cookie"]
    assert set_cookie.startswith(f"{CSRF_COOKIE}=")
    assert "HttpOnly" in set_cookie
    assert "SameSite=Strict" in set_cookie
    token = test_client.cookies[CSRF_COOKIE]
    assert f'"X-CSRF-Token": "{token}"' in page.text  # base.html hands it to HTMX
    good = test_client.post("/api/_echo", headers={"Origin": ORIGIN, "X-CSRF-Token": token})
    assert good.status_code == 200
    bad = test_client.post("/api/_echo", headers={"Origin": ORIGIN, "X-CSRF-Token": "forged"})
    assert bad.status_code == 403
    assert "set-cookie" not in test_client.get("/api/health").headers  # cookie is only issued once


def test_AT_SEC_03_foreign_host_header_is_rejected(client: TestClient) -> None:
    """AT-SEC-03: Host: evil.example -> 400 (DNS-rebinding guard), including the wrong port."""
    for host in ("evil.example", "evil.example:8765", "127.0.0.1:9999", "localhost", ""):
        response = client.get("/api/health", headers={"Host": host})
        assert response.status_code == 400, host
        assert response.headers["content-security-policy"] == EXPECTED_CSP
    assert client.get("/api/health", headers={"Host": "localhost:8765"}).status_code == 200


def test_allowed_host_headers() -> None:
    assert allowed_host_headers(8765, "127.0.0.1") == {"127.0.0.1:8765", "localhost:8765"}
    assert "[::1]:8765" in allowed_host_headers(8765, "::1")
    assert "192.168.1.5:9000" in allowed_host_headers(9000, "192.168.1.5")
    assert "0.0.0.0:8765" not in allowed_host_headers(8765, "0.0.0.0")
    assert {"127.0.0.1", "localhost"} <= allowed_host_headers(80, "127.0.0.1")
    assert "box.local:8765" in allowed_host_headers(8765, "127.0.0.1", [" Box.local:8765 ", ""])


def test_404_is_a_friendly_page_for_html_and_json_for_api(client: TestClient) -> None:
    page = client.get("/nope")
    assert page.status_code == 404
    assert "Page not found" in page.text
    api = client.get("/api/nope")
    assert api.status_code == 404
    assert api.json() == {"detail": "Not Found"}


def test_500_page_is_friendly_with_redacted_details(test_client: TestClient) -> None:
    """NFR-UX-2 + NFR-SEC-6: plain message, a details expander, no secrets, security headers kept."""
    response = test_client.get("/_boom")
    assert response.status_code == 500
    assert "Something went wrong" in response.text
    assert "<details>" in response.text
    assert "RuntimeError" in response.text
    assert "CANARY-SECRET-xyz" not in response.text
    assert response.headers["content-security-policy"] == EXPECTED_CSP
    api = test_client.get("/api/_boom")
    assert api.status_code == 500
    assert api.json() == {"detail": "Internal error"}


def test_500_page_hides_tracebacks_when_exposed(ctx: AppContext) -> None:
    app = _app_with_test_routes(ctx, host="0.0.0.0", port=8765)
    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        response = client.get("/_boom")
    assert response.status_code == 500
    assert "<details>" not in response.text
    assert "RuntimeError" not in response.text
    assert "reachable from other computers" in response.text


def test_no_api_docs_endpoints(client: TestClient) -> None:
    """Swagger UI needs inline scripts and CDN assets, which the CSP forbids; it is disabled."""
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
