"""AT-PLAT-05 (full): on its own operating system, each launcher starts the app and
`/api/health` answers 200 within 120 s (with uv installed). The browser it opens is a no-op."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
DEADLINE = 120.0

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _launch(command: list[str], tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("EMPLOYMENTMAXXING_")}
    env["BROWSER"] = f"{Path(sys.executable).as_posix()} -c pass"  # "open the browser" does nothing
    args = [*command, "--data-dir", str(tmp_path / "data"), "--port", str(port), "--no-scheduler"]
    kwargs: dict[str, object] = {"cwd": ROOT, "env": env, "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    log = (tmp_path / "launcher.log").open("wb")
    process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, **kwargs)  # type: ignore[call-overload]
    started = time.monotonic()
    try:
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
                    assert response.status == 200
                    break
            except OSError:
                if process.poll() is not None:
                    raise AssertionError((tmp_path / "launcher.log").read_text(errors="replace")) from None
                if time.monotonic() - started > DEADLINE:
                    raise AssertionError("no answer from /api/health within 120 s") from None
                time.sleep(0.5)
    finally:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False
            )
        else:
            os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=30)
        log.close()


def test_AT_PLAT_05_native_launchers_start_the_app(tmp_path: Path) -> None:
    """AT-PLAT-05: the launchers for this operating system bring the app up: start.ps1 and
    start.bat on Windows, start.command on macOS, start.sh on Linux. On macOS and Linux the file
    itself is run, as a double-click does, so a launcher that lost its executable bit fails here."""
    if sys.platform == "win32":
        shell = shutil.which("pwsh") or shutil.which("powershell")
        assert shell is not None
        ps1 = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPTS / "start.ps1")]
        _launch(ps1, tmp_path / "ps1")
        _launch(["cmd", "/c", str(SCRIPTS / "start.bat")], tmp_path / "bat")
    else:
        script = "start.command" if sys.platform == "darwin" else "start.sh"
        _launch([str(SCRIPTS / script)], tmp_path / script)
