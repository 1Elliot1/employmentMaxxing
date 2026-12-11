"""AT-SEC-05: secrets (API keys, the SMTP password) never appear in logs, the database, exports,
backups, error pages or fixtures. Canary values are planted in .env, then everything is scanned."""

from __future__ import annotations

import logging
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.data_admin import create_backup
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.web.app import create_app
from emx_testing import Router, fixture_response, run_refresh, status_response

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
ORIGIN = "http://127.0.0.1:8765"
CANARIES = {
    "ADZUNA_APP_ID": "canaryid7c1",
    "ADZUNA_APP_KEY": "canarykey5d29e",
    "USAJOBS_API_KEY": "canaryusa88f0",
    "SMTP_PASSWORD": "canarymail3b17",
}
PROFILE = """\
profiles:
  - id: writing
    name: Writing
    title_any: [copywriter]
    locations: ["Remote (US)", "Austin, TX"]
    sources:
      api_queries: [copywriter]
"""
ADZUNA = "https://api.adzuna.com/v1/api/jobs/us/search/1"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def canary_ctx(tmp_path: Path) -> Iterator[AppContext]:
    data = tmp_path / "canary-data"
    data.mkdir()
    (data / ".env").write_text("".join(f"{k}={v}\n" for k, v in CANARIES.items()), encoding="utf-8")
    (data / "config.toml").write_text(
        'contact_email = "tester@example.com"\ntimezone = "UTC"\n', encoding="utf-8"
    )
    (data / "role_profiles.yaml").write_text(PROFILE, encoding="utf-8")
    context = open_context(data, clock=FrozenClock(NOW))
    yield context
    context.close()


def _leaks(blob: bytes | str) -> list[str]:
    text = blob.decode("utf-8", "replace") if isinstance(blob, bytes) else blob
    return [name for name, value in CANARIES.items() if value in text]


def test_AT_SEC_05_no_secret_leaves_dotenv(canary_ctx: AppContext, caplog: pytest.LogCaptureFixture) -> None:
    """AT-SEC-05: run a refresh that sends the keys (one call fails), render an error page, export
    and back up everything, then scan logs, database files, exports and the backup."""
    caplog.set_level(logging.DEBUG)
    ctx = canary_ctx
    router = Router().add(ADZUNA, fixture_response("adzuna", "search_basic"), *([status_response(500)] * 8))
    report = run_refresh(ctx, router, sources=["adzuna"])
    sent = [str(r.url) for r in router.requests]
    assert any(CANARIES["ADZUNA_APP_KEY"] in url for url in sent)  # the key really was used...
    assert {run.status for run in report.runs} >= {"ok"}
    found: dict[str, list[str]] = {}
    with TestClient(create_app(ctx), base_url=ORIGIN, raise_server_exceptions=False) as client:
        app = client.app

        @app.get("/boom-for-test")  # type: ignore[attr-defined, untyped-decorator]
        def boom() -> None:
            raise RuntimeError(
                f"failed with key {CANARIES['ADZUNA_APP_KEY']} and {CANARIES['SMTP_PASSWORD']}"
            )

        error_page = client.get("/boom-for-test")
        assert error_page.status_code == 500
        found["error page"] = _leaks(error_page.text)
        for path in (
            "/tracker/export.csv",
            "/settings/jobs.csv",
            "/settings/setup.json",
            "/sources",
            "/status",
            "/setup",
            "/settings",
        ):
            response = client.get(path)
            assert response.status_code == 200, path
            found[path] = _leaks(response.content)
    backup = create_backup(ctx)
    with zipfile.ZipFile(backup.path) as archive:
        found["backup"] = [leak for name in archive.namelist() for leak in _leaks(archive.read(name))]
    ctx.engine.dispose()
    for db_file in ctx.paths.data_dir.glob("employmentmaxxing.db*"):
        found[db_file.name] = _leaks(db_file.read_bytes())
    for log_file in ctx.paths.logs_dir.glob("*"):
        found[f"log {log_file.name}"] = _leaks(log_file.read_bytes())
    found["captured log"] = _leaks(caplog.text)
    assert {where: names for where, names in found.items() if names} == {}


def test_AT_SEC_05_fixtures_hold_no_canaries_or_keys() -> None:
    """No recorded fixture contains a planted canary or anything shaped like a live key."""
    for path in FIXTURES.rglob("*"):
        if path.is_file():
            assert not _leaks(path.read_bytes()), path
