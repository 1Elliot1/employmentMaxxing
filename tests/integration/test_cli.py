"""The `employmentmaxxing` CLI: doctor, init and serve (AT-PLAT-01..04)."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from employmentmaxxing import __version__, cli, reachability
from employmentmaxxing.config import ENV_DB_URL
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.migrate import head_revision
from employmentmaxxing.db.session import create_db_engine
from employmentmaxxing.doctor import Status, check_python, run_doctor, source_switches, sources_check
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.runtime import AppContext
from emx_testing import watch

runner = CliRunner()


class FakeServer:
    """Stands in for uvicorn.Server: records what `serve` asked for and never binds a socket."""

    instances: list[FakeServer] = []  # noqa: RUF012 - test registry

    def __init__(self, config: Any) -> None:
        self.config = config
        self.started = True
        self.ran = False
        FakeServer.instances.append(self)

    def run(self) -> None:
        self.ran = True


@pytest.fixture
def fake_server(monkeypatch: pytest.MonkeyPatch) -> type[FakeServer]:
    FakeServer.instances = []
    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "_something_listening", lambda url, port: False)
    return FakeServer


@pytest.fixture(autouse=True)
def tested_hosts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """`doctor` without --offline opens connections: record the hosts instead (no network in tests)."""
    hosts: list[str] = []
    monkeypatch.setattr(reachability, "tls_connect", hosts.append)
    return hosts


def _doctor_json(*args: str) -> tuple[int, dict[str, Any]]:
    result = runner.invoke(cli.app, ["doctor", "--json", *args])
    return result.exit_code, json.loads(result.output)


def test_AT_PLAT_01_doctor_on_a_clean_checkout_exits_0_and_reports_everything(data_dir: Path) -> None:
    """AT-PLAT-01: doctor exits 0 and reports Python, data dir, migration state, FTS5 and sources."""
    assert not data_dir.exists()
    result = runner.invoke(cli.app, ["doctor"])
    assert result.exit_code == 0, result.output
    for expected in (
        "Python 3.12",
        "Data folder",
        "Database",
        "Full-text search (FTS5)",
        "Job sources",
        "API keys",
    ):
        assert expected in result.output
    assert "All good." in result.output

    code, report = _doctor_json()
    assert code == 0
    assert report["ok"] is True
    assert report["version"] == __version__
    by_id = {check["id"]: check for check in report["checks"]}
    assert {
        "python",
        "data_dir",
        "settings",
        "database",
        "fts5",
        "sources",
        "keys",
        "contact",
        "reachable",
    } <= set(by_id)
    assert by_id["database"]["status"] == "warn"  # not created yet: set up on first start
    assert by_id["fts5"]["status"] == "ok"
    assert data_dir.is_dir()  # created to prove it is writable
    assert not (data_dir / "employmentmaxxing.db").exists()  # doctor never creates the database


def test_AT_PLAT_01_doctor_after_init_reports_migrations_current(data_dir: Path) -> None:
    """AT-PLAT-01: after init, the migration state is current."""
    init = runner.invoke(cli.app, ["init"])
    assert init.exit_code == 0, init.output
    assert "(created)" in init.output
    code, report = _doctor_json()
    assert code == 0
    database = next(c for c in report["checks"] if c["id"] == "database")
    assert database["status"] == "ok"
    assert head_revision() in database["detail"]
    assert runner.invoke(cli.app, ["init"]).exit_code == 0  # re-runnable
    assert "(created)" not in runner.invoke(cli.app, ["init"]).output


def test_doctor_reports_key_names_but_never_values(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    (data_dir / ".env").write_text("ADZUNA_APP_KEY=CANARY-SECRET-1234\n", encoding="utf-8")
    result = runner.invoke(cli.app, ["doctor"])
    assert "ADZUNA_APP_KEY" in result.output
    assert "CANARY-SECRET-1234" not in result.output


def test_doctor_fails_on_bad_settings(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    (data_dir / "config.toml").write_text("followup_days = 0\n", encoding="utf-8")
    code, report = _doctor_json()
    assert code == 1
    assert report["ok"] is False
    failed = {c["id"] for c in report["checks"] if c["status"] == "fail"}
    assert failed == {"settings", "contact"}


def test_doctor_fails_when_database_is_from_a_newer_version(data_dir: Path) -> None:
    assert runner.invoke(cli.app, ["init"]).exit_code == 0
    engine = create_db_engine(f"sqlite:///{(data_dir / 'employmentmaxxing.db').as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = 'zzzz'"))
    engine.dispose()
    code, report = _doctor_json()
    assert code == 1
    database = next(c for c in report["checks"] if c["id"] == "database")
    assert database["status"] == "fail"
    assert "newer" in database["detail"]


def test_doctor_counts_sources_and_names_those_needing_setup(data_dir: Path) -> None:
    """PROBLEMS P-002: the sources check reports the real sources, not an M0 placeholder."""
    _, report = _doctor_json("--offline")
    sources = next(c for c in report["checks"] if c["id"] == "sources")
    total, on = len(REGISTRY), sum(cls.policy.default_enabled for cls in REGISTRY.values())
    assert sources["status"] == "ok"
    assert sources["detail"] == (
        f"{on - 2} of {total} ready; USAJOBS and Adzuna need setup (see Sources); {total - on} off"
    )
    assert not (data_dir / "employmentmaxxing.db").exists()  # still never creates the database


def test_doctor_reads_source_switches_from_the_database(data_dir: Path) -> None:
    assert runner.invoke(cli.app, ["init"]).exit_code == 0
    db_url = f"sqlite:///{(data_dir / 'employmentmaxxing.db').as_posix()}"
    engine = create_db_engine(db_url)
    with Session(engine) as session:
        set_source_enabled(session, "remotive", False)
        set_source_enabled(session, "usajobs", False)
        session.commit()
    engine.dispose()
    switches = source_switches(db_url)
    assert switches["remotive"] is False and switches["greenhouse"] is True
    check = sources_check(switches, {"ADZUNA_APP_ID": "x", "ADZUNA_APP_KEY": "y"}, "me@example.com")
    total, on = len(REGISTRY), sum(cls.policy.default_enabled for cls in REGISTRY.values())
    assert check.detail == f"{on - 2} of {total} ready; {total - on + 2} off"


def test_doctor_warns_when_no_source_can_run() -> None:
    check = sources_check(dict.fromkeys(REGISTRY, False), {}, None)
    assert check.status.value == "warn"
    assert "turn one on in Sources" in check.detail


def test_status_page_shows_the_version(client: TestClient) -> None:
    """PROBLEMS P-001: the version moved here when the footer went (D-084)."""
    page = client.get("/status").text
    assert f"<dt>Version</dt><dd>{__version__}</dd>" in page
    assert "no job sources installed yet" not in page


def test_doctor_offline_flag_skips_reachability(tested_hosts: list[str]) -> None:
    _, report = _doctor_json("--offline")
    reachable = next(c for c in report["checks"] if c["id"] == "reachable")
    assert reachable["status"] == "skip"
    assert "Sources page" in reachable["detail"]  # points to each source's last run instead
    assert tested_hosts == []


def test_doctor_tests_each_ready_source_host(tested_hosts: list[str]) -> None:
    """PROBLEMS P-018: one connection per ready source; sources needing a key aren't tested."""
    code, report = _doctor_json()
    assert code == 0
    reachable = next(c for c in report["checks"] if c["id"] == "reachable")
    assert reachable["status"] == "ok"
    assert {"boards-api.greenhouse.io", "api.lever.co", "remotive.com", "problogger.com"} <= set(tested_hosts)
    assert "api.adzuna.com" not in tested_hosts  # needs keys: never contacted
    assert "data.usajobs.gov" not in tested_hosts
    assert not any(host.endswith(("linkedin.com", "indeed.com")) for host in tested_hosts)
    assert len(tested_hosts) == len(set(tested_hosts))
    assert reachable["detail"] == f"{len(tested_hosts)} of {len(tested_hosts)} answered"
    assert not (Path(report["data_dir"]) / "employmentmaxxing.db").exists()


def test_doctor_names_sources_that_dont_answer_but_still_exits_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """PROBLEMS P-018: a source that doesn't answer is a warning, not a failure."""

    def connect(host: str) -> None:
        if host == "remotive.com":
            raise TimeoutError
        if host == "problogger.com":
            raise socket.gaierror

    monkeypatch.setattr(reachability, "tls_connect", connect)
    code, report = _doctor_json()
    assert code == 0
    reachable = next(c for c in report["checks"] if c["id"] == "reachable")
    assert reachable["status"] == "warn"
    assert "Remotive (remotive.com: timed out)" in reachable["detail"]
    assert "ProBlogger (problogger.com: address not found)" in reachable["detail"]
    assert " answered; no answer from " in reachable["detail"]


def test_doctor_tests_a_watched_company_board_for_per_company_systems(
    ctx: AppContext, tested_hosts: list[str]
) -> None:
    """PROBLEMS P-018: Workday has a host per company, so a watched company's board is tested."""
    watch(ctx, "workday", slug="initech/External", name="Initech", meta={"wd_host": "wd5"})
    watch(ctx, "jsonld", slug="https://careers.example.com/jobs", name="Globex")
    with ctx.session_factory() as session:
        set_source_enabled(session, "jsonld", True)
        session.commit()
    report = run_doctor(ctx.paths.data_dir, connect=tested_hosts.append)
    assert "initech.wd5.myworkdayjobs.com" in tested_hosts
    assert "careers.example.com" not in tested_hosts  # any site: not tested here
    assert next(c for c in report.checks if c.id == "reachable").status is Status.OK


def test_doctor_has_nothing_to_test_when_every_source_is_off(ctx: AppContext) -> None:
    with ctx.session_factory() as session:
        for source_id in REGISTRY:
            set_source_enabled(session, source_id, False)
        session.commit()
    report = run_doctor(ctx.paths.data_dir, connect=lambda host: None)
    reachable = next(c for c in report.checks if c.id == "reachable")
    assert (reachable.status, reachable.detail) == (Status.SKIP, "no source to test")


def test_python_check_rejects_old_versions() -> None:
    assert check_python((3, 11, 9)).status is Status.FAIL
    assert check_python((3, 12, 0)).status is Status.OK


def test_AT_PLAT_02_serve_binds_127_0_0_1_8765_by_default(
    fake_server: type[FakeServer], data_dir: Path
) -> None:
    """AT-PLAT-02: serve defaults to 127.0.0.1:8765, and the app it serves answers /api/health."""
    result = runner.invoke(cli.app, ["serve"])
    assert result.exit_code == 0, result.output
    (server,) = fake_server.instances
    assert server.ran
    assert server.config.host == "127.0.0.1"
    assert server.config.port == 8765
    assert "http://127.0.0.1:8765/" in result.output
    with TestClient(server.config.app, base_url="http://127.0.0.1:8765") as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert (data_dir / "employmentmaxxing.db").exists()  # serve migrates a fresh data dir


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.20", "::"])
def test_AT_PLAT_03_non_local_host_without_flag_exits_non_zero(
    fake_server: type[FakeServer], host: str
) -> None:
    """AT-PLAT-03: --host 0.0.0.0 without the explicit flag refuses to start, with an explanation."""
    result = runner.invoke(cli.app, ["serve", "--host", host])
    assert result.exit_code == 2
    assert "--i-understand-this-exposes-my-data" in result.output
    assert "other computers" in result.output
    assert fake_server.instances == []


def test_AT_PLAT_03_non_local_host_with_flag_starts_and_warns(fake_server: type[FakeServer]) -> None:
    """AT-PLAT-03: with the flag it starts, warns in the console and shows a banner in the UI."""
    result = runner.invoke(cli.app, ["serve", "--host", "0.0.0.0", "--i-understand-this-exposes-my-data"])
    assert result.exit_code == 0, result.output
    assert "WARNING" in result.output
    (server,) = fake_server.instances
    assert server.config.host == "0.0.0.0"
    with TestClient(server.config.app, base_url="http://127.0.0.1:8765") as client:
        page = client.get("/status")
    assert "reachable from other computers" in page.text


@pytest.mark.parametrize("host", ["localhost", "::1"])
def test_other_loopback_hosts_need_no_flag(fake_server: type[FakeServer], host: str) -> None:
    assert runner.invoke(cli.app, ["serve", "--host", host]).exit_code == 0
    assert fake_server.instances[0].config.host == host


def test_AT_PLAT_04_data_dir_option_isolates_all_state(
    fake_server: type[FakeServer], tmp_path: Path, data_dir: Path
) -> None:
    """AT-PLAT-04: --data-dir isolates state; two instances with different dirs and ports don't share it."""
    first, second = tmp_path / "first", tmp_path / "second"
    assert runner.invoke(cli.app, ["serve", "--data-dir", str(first), "--port", "8801"]).exit_code == 0
    assert runner.invoke(cli.app, ["serve", "--data-dir", str(second), "--port", "8802"]).exit_code == 0
    for folder in (first, second):
        assert (folder / "employmentmaxxing.db").exists()
        assert (folder / "logs").is_dir()
    assert not data_dir.exists()  # the env-var data dir was never touched
    app_one, app_two = (server.config.app for server in fake_server.instances)
    assert app_one.state.ctx.paths.data_dir == first.resolve()
    assert app_two.state.ctx.paths.data_dir == second.resolve()
    with TestClient(app_one, base_url="http://127.0.0.1:8802") as client:
        assert client.get("/api/health").status_code == 400  # each app only answers on its own port


def test_env_db_url_override_is_used_by_serve(
    fake_server: type[FakeServer], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "elsewhere.db"
    monkeypatch.setenv(ENV_DB_URL, f"sqlite:///{target.as_posix()}")
    assert runner.invoke(cli.app, ["serve"]).exit_code == 0
    assert target.exists()


def test_serve_when_already_running_just_opens_the_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """The launcher is re-runnable: a second start finds the running app and opens it."""
    opened: list[str] = []
    monkeypatch.setattr(cli, "_something_listening", lambda url, port: True)
    monkeypatch.setattr(cli, "_is_employmentmaxxing", lambda url: True)
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    result = runner.invoke(cli.app, ["serve", "--open"])
    assert result.exit_code == 0
    assert "already running" in result.output
    assert opened == ["http://127.0.0.1:8765/"]


def test_serve_when_port_taken_by_something_else_explains(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_something_listening", lambda url, port: True)
    monkeypatch.setattr(cli, "_is_employmentmaxxing", lambda url: False)
    result = runner.invoke(cli.app, ["serve"])
    assert result.exit_code == 1
    assert "already in use" in result.output
    assert "--port 8766" in result.output


def test_serve_with_bad_settings_explains_and_exits(fake_server: type[FakeServer], data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    (data_dir / "config.toml").write_text("theme = 'neon'\n", encoding="utf-8")
    result = runner.invoke(cli.app, ["serve"])
    assert result.exit_code == 1
    assert "Could not start" in result.output
    assert fake_server.instances == []


def test_serve_open_waits_for_startup_then_opens_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    server = FakeServer(config=None)
    cli._open_browser_when_started(server, "http://127.0.0.1:8765/")  # type: ignore[arg-type]
    assert opened == ["http://127.0.0.1:8765/"]


@pytest.mark.parametrize(
    ("host", "url"),
    [
        ("127.0.0.1", "http://127.0.0.1:8765/"),
        ("localhost", "http://localhost:8765/"),
        ("::1", "http://[::1]:8765/"),
        ("0.0.0.0", "http://127.0.0.1:8765/"),
        ("192.168.1.5", "http://192.168.1.5:8765/"),
    ],
)
def test_app_url(host: str, url: str) -> None:
    assert cli.app_url(host, 8765) == url


def test_version_flag() -> None:
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_init_with_bad_settings_explains(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    (data_dir / "config.toml").write_text("timezone = 'Nowhere/Land'\n", encoding="utf-8")
    result = runner.invoke(cli.app, ["init"])
    assert result.exit_code == 1
    assert "Could not initialise" in result.output
