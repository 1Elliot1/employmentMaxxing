"""E2E fixtures: real `employmentmaxxing serve` processes on temp data dirs, driven by Playwright.

Browsers: `uv run playwright install chromium`. If they were installed inside the project
(`.playwright-browsers/`, as on the owner's machine), that folder is used automatically.
"""

from __future__ import annotations

import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import ConsoleMessage, Page

ROOT = Path(__file__).resolve().parents[2]


def _local_browsers() -> Path | None:
    """The project's `.playwright-browsers` folder; in a git worktree, the main checkout's (a new
    worktree has none of its own, and every E2E test would error before running)."""
    candidates = [ROOT / ".playwright-browsers"]
    pointer = ROOT / ".git"
    if pointer.is_file():  # a worktree: "gitdir: <main checkout>/.git/worktrees/<name>"
        text = pointer.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            gitdir = Path(text.split(":", 1)[1].strip())
            gitdir = gitdir if gitdir.is_absolute() else (ROOT / gitdir).resolve()
            if len(gitdir.parents) > 2:
                candidates.append(gitdir.parents[2] / ".playwright-browsers")
    return next((folder for folder in candidates if folder.is_dir()), None)


LOCAL_BROWSERS = _local_browsers()
if LOCAL_BROWSERS is not None:
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(LOCAL_BROWSERS))

STARTUP_SECONDS = 60.0


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Everything here is E2E and may talk to 127.0.0.1 (and nothing else)."""
    for item in items:
        if str(item.path).startswith(str(Path(__file__).parent)):
            item.add_marker(pytest.mark.e2e)
            item.add_marker(pytest.mark.allow_hosts(["127.0.0.1"]))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("EMPLOYMENTMAXXING_")}


def _start_server(data_dir: Path) -> Iterator[str]:
    port = _free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "employmentmaxxing",
            "serve",
            "--data-dir",
            str(data_dir),
            "--port",
            str(port),
            "--no-scheduler",
        ],
        env=_clean_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + STARTUP_SECONDS
    while True:
        try:
            with urllib.request.urlopen(f"{base}/api/health", timeout=1):  # noqa: S310 - localhost only
                break
        except OSError:
            if process.poll() is not None or time.monotonic() > deadline:
                process.kill()
                raise RuntimeError("the E2E server did not start") from None
            time.sleep(0.2)
    try:
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="session")
def empty_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A server with an empty database (first-run experience)."""
    yield from _start_server(tmp_path_factory.mktemp("e2e-empty"))


@pytest.fixture(scope="session")
def demo_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A server whose database holds the demo data."""
    data_dir = tmp_path_factory.mktemp("e2e-demo")
    subprocess.run(
        [sys.executable, "-m", "employmentmaxxing", "demo", "--data-dir", str(data_dir)],
        env=_clean_env(),
        check=True,
        capture_output=True,
    )
    yield from _start_server(data_dir)


@pytest.fixture(scope="session")
def real_links_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The demo jobs posing as real ones: listing links on example.org instead of the sample
    prefix, so "Open listing" is offered (sample jobs deliberately have none)."""
    data_dir = tmp_path_factory.mktemp("e2e-real-links")
    subprocess.run(
        [sys.executable, "-m", "employmentmaxxing", "demo", "--data-dir", str(data_dir)],
        env=_clean_env(),
        check=True,
        capture_output=True,
    )
    db = sqlite3.connect(data_dir / "employmentmaxxing.db")
    try:
        with db:
            db.execute(
                "UPDATE posting SET url = replace(url, 'https://example.com/demo/', 'https://jobs.example.org/'),"
                " direct_url = replace(direct_url, 'https://example.com/demo/', 'https://jobs.example.org/'),"
                " source_job_id = replace(source_job_id, 'demo-', 'job-')"
            )
    finally:
        db.close()
    yield from _start_server(data_dir)


@pytest.fixture
def jobs_only_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Demo jobs with an empty tracker, for journeys that count tracker cards (E2E-03)."""
    data_dir = tmp_path_factory.mktemp("e2e-jobs-only")
    subprocess.run(
        [sys.executable, "-m", "employmentmaxxing", "demo", "--data-dir", str(data_dir)],
        env=_clean_env(),
        check=True,
        capture_output=True,
    )
    db = sqlite3.connect(data_dir / "employmentmaxxing.db")
    try:
        with db:
            db.execute("DELETE FROM application_event")
            db.execute("DELETE FROM application")
            db.execute("UPDATE user_job_state SET state = 'seen' WHERE state = 'saved'")
    finally:
        db.close()
    yield from _start_server(data_dir)


@pytest.fixture
def page_strict(page: Page) -> Iterator[Page]:
    """A page that fails the test on any CSP violation or JavaScript error (AT-SEC-01)."""
    problems: list[str] = []

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            problems.append(message.text)

    record_error: Callable[[Exception], None] = lambda exc: problems.append(str(exc))  # noqa: E731
    page.on("console", on_console)
    page.on("pageerror", record_error)
    yield page
    assert not problems, f"CSP violations or JS errors: {problems}"


def _in_process_server(
    data_dir: Path, router: object, prepare: Callable[[object], None] | None = None
) -> Iterator[str]:
    """Serve the app from this process with outbound requests answered by `router` (no internet)."""
    import threading

    import uvicorn

    from employmentmaxxing.runtime import open_context
    from employmentmaxxing.web.app import create_app
    from emx_testing import make_http, public_resolver

    ctx = open_context(data_dir)
    if prepare is not None:
        prepare(ctx)
    port = _free_port()
    app = create_app(
        ctx,
        port=port,
        scheduler=False,
        http_factory=lambda: make_http(router, ctx.clock),  # type: ignore[arg-type]
        resolver=public_resolver,
    )
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + STARTUP_SECONDS
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("the in-process E2E server did not start")
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        ctx.close()


@pytest.fixture
def mocked_server(tmp_path: Path) -> Iterator[str]:
    """An in-process server whose outbound requests hit recorded fixtures, never the internet."""
    from emx_testing import Router, fixture_response

    router = Router().add(
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs", fixture_response("greenhouse", "board_basic")
    )
    yield from _in_process_server(tmp_path / "data", router)


@pytest.fixture
def mocked_server_and_data(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    """`mocked_server` and its data folder, for tests that change the database behind an open page
    (as a refresh would)."""
    from emx_testing import Router

    data_dir = tmp_path / "data"
    for url in _in_process_server(data_dir, Router()):
        yield url, data_dir


@pytest.fixture
def failing_source_server(tmp_path: Path) -> Iterator[str]:
    """Greenhouse/acme answers 500 four times (one refresh's tries), then the real board."""
    from emx_testing import Router, fixture_response, status_response, watch

    router = Router().add(
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs",
        *([status_response(500)] * 4),
        fixture_response("greenhouse", "board_basic"),
    )

    def prepare(ctx: object) -> None:
        ctx.paths.role_profiles_path.write_text("profiles: []\n", encoding="utf-8")  # type: ignore[attr-defined]
        watch(ctx, "greenhouse", "acme", "Acme")

    yield from _in_process_server(tmp_path / "data", router, prepare)
