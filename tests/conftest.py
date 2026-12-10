"""Shared test fixtures.

Every test gets its own data dir (via EMPLOYMENTMAXXING_DATA_DIR), a frozen clock, and no real
network: pytest-socket runs with --disable-socket (see pyproject.toml).
"""

from __future__ import annotations

import logging
import socket
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import pytest_socket
from fastapi.testclient import TestClient

from employmentmaxxing.clock import FrozenClock
from employmentmaxxing.config import ENV_CONTACT_EMAIL, ENV_DATA_DIR, ENV_DB_URL
from employmentmaxxing.runtime import AppContext, open_context
from employmentmaxxing.web.app import create_app

FROZEN_NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
BASE_URL = "http://127.0.0.1:8765"

if sys.platform == "win32":  # pragma: no cover - platform specific
    # On Windows, asyncio builds its internal wake-up pipe with socket.socketpair(), which is an
    # AF_INET loopback pair rather than AF_UNIX. pytest-socket blocks that, which breaks every
    # event loop (and so FastAPI's TestClient). Let socketpair() alone use the real socket class:
    # it only connects the two ends of an in-process pipe, so the network stays blocked.
    # See docs/DECISIONS.md D-004.
    _original_socketpair = socket.socketpair

    def _socketpair_for_event_loops(*args: Any, **kwargs: Any) -> tuple[socket.socket, socket.socket]:
        guarded = socket.socket
        socket.socket = pytest_socket._true_socket  # type: ignore[misc]
        try:
            return _original_socketpair(*args, **kwargs)
        finally:
            socket.socket = guarded  # type: ignore[misc]

    socket.socketpair = _socketpair_for_event_loops


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point the data dir at a temp folder and clear overrides, so no test touches real data."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv(ENV_DATA_DIR, str(data_dir))
    monkeypatch.delenv(ENV_DB_URL, raising=False)
    monkeypatch.delenv(ENV_CONTACT_EMAIL, raising=False)
    yield data_dir
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_employmentmaxxing_handler", False):
            root.removeHandler(handler)
            handler.close()


@pytest.fixture
def data_dir(isolated_environment: Path) -> Path:
    """This test's data dir (not created yet)."""
    return isolated_environment


@pytest.fixture
def frozen_clock() -> FrozenClock:
    """A clock fixed at 2026-12-09 15:00 UTC."""
    return FrozenClock(FROZEN_NOW)


@pytest.fixture
def ctx(data_dir: Path, frozen_clock: FrozenClock) -> Iterator[AppContext]:
    """A fully migrated app context on a temp data dir."""
    context = open_context(data_dir, clock=frozen_clock)
    yield context
    context.close()


@pytest.fixture
def client(ctx: AppContext) -> Iterator[TestClient]:
    """A TestClient talking to the app as http://127.0.0.1:8765 (the default bind)."""
    with TestClient(create_app(ctx), base_url=BASE_URL) as test_client:
        yield test_client
