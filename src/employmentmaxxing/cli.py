"""The `employmentmaxxing` command line (SPEC §6.12)."""

from __future__ import annotations

import json
import socket
import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import httpx
import typer
import uvicorn

from employmentmaxxing import APP_NAME, __version__
from employmentmaxxing.config import DEFAULT_HOST, DEFAULT_PORT, is_loopback_host, write_default_config
from employmentmaxxing.doctor import Status, run_doctor
from employmentmaxxing.errors import DatabaseDamaged, EmploymentMaxxingError
from employmentmaxxing.logging import get_logger
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.web.app import create_app

log = get_logger(__name__)

EXPOSE_FLAG = "--i-understand-this-exposes-my-data"
BROWSER_WAIT_SECONDS = 30.0

app = typer.Typer(
    name="employmentmaxxing",
    help=f"{APP_NAME}: a private job-search app that runs on your own computer.",
    no_args_is_help=True,
    add_completion=False,
)

DataDirOption = Annotated[
    Path | None,
    typer.Option(
        "--data-dir",
        help="Folder for all of EmploymentMaxxing's data (default: your user data folder, "
        "or EMPLOYMENTMAXXING_DATA_DIR).",
        file_okay=False,
    ),
]


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"{APP_NAME} {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: Annotated[
        bool, typer.Option("--version", callback=_version_callback, is_eager=True, help="Show the version.")
    ] = False,
) -> None:
    """EmploymentMaxxing command line."""


def app_url(host: str, port: int) -> str:
    """The address to open in a browser for a server bound to `host:port`."""
    if host == "localhost":
        return f"http://localhost:{port}/"
    if host == "::1":
        return f"http://[::1]:{port}/"
    if is_loopback_host(host) or host in {"0.0.0.0", "::"}:  # noqa: S104 - comparing, not binding
        return f"http://127.0.0.1:{port}/"
    return f"http://{host}:{port}/"


def _something_listening(url: str, port: int) -> bool:
    host = httpx.URL(url).host
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _is_employmentmaxxing(url: str) -> bool:
    try:
        response = httpx.get(f"{url}api/health", timeout=2.0)
        return response.status_code == 200 and response.json() == {"status": "ok"}
    except (httpx.HTTPError, ValueError):
        return False


def _open_browser_when_started(server: uvicorn.Server, url: str) -> None:
    deadline = time.monotonic() + BROWSER_WAIT_SECONDS
    while time.monotonic() < deadline:
        if server.started:
            webbrowser.open(url)
            return
        time.sleep(0.1)
    log.warning("server did not start in time; not opening the browser")


def _open_or_offer_restore(data_dir: Path | None) -> AppContext:
    """The app's context. With a damaged database, the launcher's window offers the newest good
    backup: it's all that somebody who never types commands sees (P-083)."""
    try:
        try:
            return open_context(data_dir, log_to_console=True)
        except DatabaseDamaged as exc:
            typer.echo(f"Could not start: {exc}", err=True)
            if not cli_restore.offer(data_dir):
                raise typer.Exit(code=1) from exc
            return open_context(data_dir, log_to_console=True)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not start: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def serve(
    host: Annotated[
        str, typer.Option(help="Address to listen on. Leave this alone unless you know you need it.")
    ] = DEFAULT_HOST,
    port: Annotated[int, typer.Option(min=1, max=65535, help="Port to listen on.")] = DEFAULT_PORT,
    open_browser: Annotated[
        bool, typer.Option("--open", help="Open EmploymentMaxxing in your browser once it is ready.")
    ] = False,
    data_dir: DataDirOption = None,
    expose: Annotated[
        bool,
        typer.Option(EXPOSE_FLAG, help="Required with a --host that other computers can reach."),
    ] = False,
    no_scheduler: Annotated[
        bool, typer.Option("--no-scheduler", help="Don't refresh sources automatically (for tests).")
    ] = False,
) -> None:
    """Start the app (default http://127.0.0.1:8765)."""
    if not is_loopback_host(host) and not expose:
        typer.echo(
            f"Refusing to listen on {host}: other computers on your network could see and change your "
            f"data.\nEmploymentMaxxing is meant to run privately on 127.0.0.1. If you really want this, "
            f"add {EXPOSE_FLAG}.",
            err=True,
        )
        raise typer.Exit(code=2)
    url = app_url(host, port)
    if _something_listening(url, port):
        if _is_employmentmaxxing(url):
            typer.echo(f"{APP_NAME} is already running at {url}")
            if open_browser:
                webbrowser.open(url)
            raise typer.Exit(code=0)
        typer.echo(
            f"Port {port} is already in use by another program. Close it, or start EmploymentMaxxing "
            f"on another port, for example: employmentmaxxing serve --port {port + 1}",
            err=True,
        )
        raise typer.Exit(code=1)
    ctx = _open_or_offer_restore(data_dir)
    if not is_loopback_host(host):
        log.warning("listening on a non-local address", extra={"host": host})
        typer.echo(f"WARNING: {APP_NAME} is reachable from other computers at {host}:{port}.", err=True)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(ctx, host=host, port=port, scheduler=not no_scheduler),
            host=host,
            port=port,
            log_config=None,
            access_log=False,
            server_header=False,
            proxy_headers=False,
        )
    )
    if open_browser:
        threading.Thread(target=_open_browser_when_started, args=(server, url), daemon=True).start()
    typer.echo(
        f"{APP_NAME} is running at {url}\nKeep this window open while you use it. Press Ctrl+C to stop."
    )
    try:
        server.run()
    finally:
        ctx.close()


@app.command()
def init(data_dir: DataDirOption = None) -> None:
    """Create the data folder, a default settings file and the database."""
    try:
        ctx = open_context(data_dir)
    except EmploymentMaxxingError as exc:
        typer.echo(f"Could not initialise: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    try:
        wrote = write_default_config(ctx.paths)
        typer.echo(f"Data folder: {ctx.paths.data_dir}")
        typer.echo(f"Settings:    {ctx.paths.config_path}{' (created)' if wrote else ''}")
        typer.echo(f"Database:    {ctx.db_url} (up to date)")
    finally:
        ctx.close()


@app.command()
def doctor(
    data_dir: DataDirOption = None,
    offline: Annotated[bool, typer.Option("--offline", help="Don't contact any job source.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the report as JSON.")] = False,
) -> None:
    """Check that everything EmploymentMaxxing needs is in place."""
    report = run_doctor(data_dir, offline=offline)
    if as_json:
        typer.echo(json.dumps(report.as_dict(), indent=2))
    else:
        typer.echo(f"{APP_NAME} {report.version}")
        width = max(len(check.label) for check in report.checks)
        for check in report.checks:
            typer.echo(f"  {check.status.value.upper():4}  {check.label:<{width}}  {check.detail}")
        failed = [c for c in report.checks if c.status is Status.FAIL]
        typer.echo("\nAll good." if not failed else f"\n{len(failed)} problem(s) need attention.")
    raise typer.Exit(code=0 if report.ok else 1)


def main() -> None:
    """Console-script entry point."""
    app()


# Command modules register themselves on `app` when imported.
from employmentmaxxing import (  # noqa: E402
    cli_agent,
    cli_data,
    cli_digest,
    cli_ingest,
    cli_restore,
    cli_tracker,
)

__all__ = [
    "DataDirOption",
    "app",
    "cli_agent",
    "cli_data",
    "cli_digest",
    "cli_ingest",
    "cli_restore",
    "cli_tracker",
    "main",
]
