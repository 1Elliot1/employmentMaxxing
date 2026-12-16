"""Launcher scripts (NFR-PRT-2, AT-PLAT-05).

M0 covers the syntax checks and the "uv missing, no keyboard" path. Starting the real server
from each launcher on its native OS is the full AT-PLAT-05 check, added in M8.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
LAUNCHERS = ("start.sh", "start.command", "start.ps1", "start.bat")


def _bash() -> str | None:
    """A real bash. On Windows prefer Git Bash: System32\\bash.exe is the WSL shim."""
    if sys.platform == "win32":
        git = shutil.which("git")
        if git:
            for candidate in (Path(git).parents[1] / "bin" / "bash.exe", Path(git).parent / "bash.exe"):
                if candidate.exists():
                    return str(candidate)
        found = shutil.which("bash")
        return found if found and "system32" not in found.lower() else None
    return shutil.which("bash")


def _powershell() -> str | None:
    return shutil.which("pwsh") or (shutil.which("powershell") if sys.platform == "win32" else None)


BASH = _bash()
POWERSHELL = _powershell()
needs_bash = pytest.mark.skipif(BASH is None, reason="M8: bash not found; the CI runners all provide it")
needs_powershell = pytest.mark.skipif(
    POWERSHELL is None, reason="M8: PowerShell not found; the CI runners all provide it"
)


def test_AT_PLAT_05_all_launchers_exist_and_start_the_app_with_open() -> None:
    """AT-PLAT-05: every launcher exists and ends up running `uv run employmentmaxxing serve --open`."""
    for name in LAUNCHERS:
        assert (SCRIPTS / name).is_file(), name
    for name in ("start.sh", "start.ps1"):
        assert "uv run employmentmaxxing serve --open" in (SCRIPTS / name).read_text(encoding="utf-8")
    assert "start.sh" in (SCRIPTS / "start.command").read_text(encoding="utf-8")
    assert "start.ps1" in (SCRIPTS / "start.bat").read_text(encoding="utf-8")


def test_AT_PLAT_05_line_endings_suit_each_shell() -> None:
    """Shell scripts must be LF (bash chokes on CR); Windows scripts are CRLF (.gitattributes)."""
    for name in ("start.sh", "start.command"):
        assert b"\r" not in (SCRIPTS / name).read_bytes(), name
    for name in ("start.ps1", "start.bat"):
        data = (SCRIPTS / name).read_bytes()
        assert data.count(b"\n") == data.count(b"\r\n"), name


def test_AT_PLAT_05_install_prompt_defaults_to_no() -> None:
    """The uv prompt says [y/N] and only accepts an explicit yes."""
    sh = (SCRIPTS / "start.sh").read_text(encoding="utf-8")
    ps1 = (SCRIPTS / "start.ps1").read_text(encoding="utf-8")
    assert "[y/N]" in sh
    assert "[y/N]" in ps1
    assert 'answer="n"' in sh
    assert "$answer = 'n'" in ps1


@needs_bash
@pytest.mark.parametrize("name", ["start.sh", "start.command"])
def test_AT_PLAT_05_bash_syntax(name: str) -> None:
    """AT-PLAT-05: `bash -n` accepts the POSIX launchers."""
    assert BASH is not None
    result = subprocess.run([BASH, "-n", str(SCRIPTS / name)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


@needs_powershell
def test_AT_PLAT_05_powershell_syntax() -> None:
    """AT-PLAT-05: the PowerShell parser accepts start.ps1."""
    assert POWERSHELL is not None
    script = (
        "$errors = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{SCRIPTS / 'start.ps1'}', "
        "[ref]$null, [ref]$errors); "
        "if ($errors.Count) { $errors | ForEach-Object { $_.ToString() }; exit 1 }"
    )
    result = subprocess.run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _path_without_uv(tmp_path: Path) -> str:
    """A PATH where `uv` can't be found but the launcher's few helpers can."""
    if sys.platform == "win32":
        assert BASH is not None
        usr_bin = Path(BASH).parents[1] / "usr" / "bin"  # Git for Windows: dirname.exe lives here
        assert not (usr_bin / "uv.exe").exists()
        return str(usr_bin)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    dirname = shutil.which("dirname")
    assert dirname is not None
    (bin_dir / "dirname").symlink_to(dirname)
    return str(bin_dir)


def _assert_uv_not_installed(home: Path) -> None:
    """Nothing was installed: no uv anywhere in the fake home, and none of the uv installer's
    bin folders exist. (PowerShell on Linux and macOS creates ~/.local/share/powershell for its
    own settings, so the mere existence of ~/.local proves nothing.)"""
    installed = [p for p in home.rglob("*") if p.name in ("uv", "uv.exe", "uvx", "uvx.exe")]
    assert not installed, installed
    assert not (home / ".local" / "bin").exists()
    assert not (home / ".cargo" / "bin").exists()


@needs_bash
def test_AT_PLAT_05_sh_without_uv_and_no_tty_prints_instructions_and_installs_nothing(
    tmp_path: Path,
) -> None:
    """AT-PLAT-05: with uv missing and no keyboard, start.sh shows the command and exits non-zero."""
    assert BASH is not None
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": _path_without_uv(tmp_path)}
    if sys.platform == "win32":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
    result = subprocess.run(
        [BASH, str(SCRIPTS / "start.sh")],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=60,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "curl -LsSf https://astral.sh/uv/install.sh | sh" in result.stdout
    assert "nothing will be installed" in result.stdout
    _assert_uv_not_installed(home)


@needs_powershell
def test_AT_PLAT_05_ps1_without_uv_and_no_tty_prints_instructions_and_installs_nothing(
    tmp_path: Path,
) -> None:
    """AT-PLAT-05: with uv missing and no keyboard, start.ps1 shows the command and exits non-zero."""
    assert POWERSHELL is not None
    home = tmp_path / "home"
    home.mkdir()
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env = {**os.environ, "PATH": str(empty_bin), "USERPROFILE": str(home), "HOME": str(home)}
    result = subprocess.run(
        [
            POWERSHELL,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPTS / "start.ps1"),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=60,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "irm https://astral.sh/uv/install.ps1 | iex" in result.stdout
    assert "nothing will be installed" in result.stdout
    _assert_uv_not_installed(home)


def test_AT_PLAT_05_mac_and_linux_launchers_are_executable() -> None:
    """AT-PLAT-05: start.command and start.sh are stored executable (mode 100755), so they still
    open with a double-click after GitHub's Download ZIP. Windows checkouts don't track the bit
    (core.fileMode is false there), so a commit from Windows can drop it without anyone noticing:
    mark new launchers with `git update-index --chmod=+x`."""
    names = ["scripts/start.command", "scripts/start.sh"]
    listed = subprocess.run(
        ["git", "ls-files", "-s", "--", *names], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    modes = {line.split("\t")[1]: line.split()[0] for line in listed}
    assert modes == dict.fromkeys(names, "100755")
    if sys.platform != "win32":
        for name in names:
            assert os.access(ROOT / name, os.X_OK), name
