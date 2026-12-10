"""Real `employmentmaxxing serve` processes (AT-PLAT-02, AT-PLAT-04).

These tests start actual servers, so they allow connections to 127.0.0.1 only; every other
host stays blocked by pytest-socket.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from employmentmaxxing.config import ENV_DATA_DIR

STARTUP_TIMEOUT_SECONDS = 60.0

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextmanager
def _server(data_dir: Path, port: int, *extra: str) -> Iterator[str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("EMPLOYMENTMAXXING_")}
    env[ENV_DATA_DIR] = str(data_dir.parent / "env-dir-must-not-be-used")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "employmentmaxxing",
            "serve",
            "--port",
            str(port),
            "--data-dir",
            str(data_dir),
            *extra,
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        while True:
            if process.poll() is not None:
                output = process.stdout.read() if process.stdout else ""
                pytest.fail(f"server exited early with {process.returncode}:\n{output}")
            try:
                if httpx.get(f"{base}/api/health", timeout=1.0).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if time.monotonic() > deadline:
                pytest.fail("server did not answer /api/health in time")
            time.sleep(0.2)
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=15)
        if process.stdout:
            process.stdout.close()


def test_AT_PLAT_02_real_server_answers_health_on_127_0_0_1(tmp_path: Path) -> None:
    """AT-PLAT-02: a real `serve` process answers GET /api/health with 200 {"status":"ok"}."""
    port = _free_port()
    with _server(tmp_path / "data", port) as base:
        response = httpx.get(f"{base}/api/health", timeout=5.0)
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert "default-src 'self'" in response.headers["content-security-policy"]
        rebinding = httpx.get(f"{base}/api/health", headers={"Host": "evil.example"}, timeout=5.0)
        assert rebinding.status_code == 400


def test_AT_PLAT_04_two_instances_with_different_data_dirs_and_ports_do_not_interfere(tmp_path: Path) -> None:
    """AT-PLAT-04: two servers, separate data dirs and ports, each with its own database."""
    dir_a, dir_b = tmp_path / "a", tmp_path / "b"
    port_a, port_b = _free_port(), _free_port()
    with _server(dir_a, port_a) as base_a, _server(dir_b, port_b) as base_b:
        assert httpx.get(f"{base_a}/api/health", timeout=5.0).json() == {"status": "ok"}
        assert httpx.get(f"{base_b}/api/health", timeout=5.0).json() == {"status": "ok"}
        page_a = httpx.get(f"{base_a}/status", timeout=10.0).text
        page_b = httpx.get(f"{base_b}/status", timeout=10.0).text
        assert str(dir_a.resolve()) in page_a
        assert str(dir_b.resolve()) in page_b
        assert str(dir_b.resolve()) not in page_a
        # instance A refuses requests addressed to instance B's port (Host allowlist)
        assert httpx.get(f"{base_a}/api/health", headers={"Host": f"127.0.0.1:{port_b}"}).status_code == 400
    for folder in (dir_a, dir_b):
        assert (folder / "employmentmaxxing.db").exists()
        assert (folder / "logs" / "employmentmaxxing.log").exists()
    assert not (tmp_path / "env-dir-must-not-be-used").exists()
