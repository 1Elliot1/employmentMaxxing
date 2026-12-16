"""Cheap grep-style guards for CLAUDE.md non-negotiables and the CSP template rules."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "employmentmaxxing"
TEMPLATES = SRC / "web" / "templates"


def _python_sources() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def _offenders(pattern: str, *, exclude: frozenset[str] = frozenset()) -> list[str]:
    regex = re.compile(pattern)
    hits = []
    for path in _python_sources():
        rel = path.relative_to(SRC).as_posix()
        if rel in exclude:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if regex.search(line):
                hits.append(f"{rel}:{number}: {line.strip()}")
    return hits


def test_sources_exist() -> None:
    assert len(_python_sources()) > 10


def test_wall_clock_is_read_only_in_the_clock_module() -> None:
    """Tests freeze time, so datetime.now()/utcnow()/today() may appear only in clock.py."""
    assert (
        _offenders(
            r"\b(datetime\.(now|utcnow|today)|date\.today|time\.time)\(", exclude=frozenset({"clock.py"})
        )
        == []
    )


def test_no_print_in_src() -> None:
    assert _offenders(r"(^|[^\w.])print\(") == []


def test_AT_SEC_07_yaml_safe_load_only_and_no_code_execution() -> None:
    """AT-SEC-07: YAML only via safe_load; no pickle/eval/exec/shell=True in src/."""
    assert _offenders(r"yaml\.(load|unsafe_load|full_load)\(") == []
    assert _offenders(r"\bimport pickle\b|\bpickle\.|\bmarshal\.loads") == []
    assert _offenders(r"(^|[^\w.])(eval|exec)\(") == []
    assert _offenders(r"shell\s*=\s*True") == []
    assert _offenders(r"verify\s*=\s*False") == []


def _templates() -> list[Path]:
    return sorted(TEMPLATES.rglob("*.html"))


@pytest.mark.parametrize(
    ("pattern", "why"),
    [
        (r"<script(?![^>]*\bsrc=)", "inline <script> (CSP forbids it)"),
        (r"\sstyle\s*=", "inline style attribute (CSP forbids it)"),
        (r"<style", "<style> element (CSP forbids it)"),
        (r"\son[a-z]+\s*=", "on* event handler attribute (CSP forbids it)"),
        (r"hx-on", "hx-on attribute (evaluates code)"),
        (r"javascript:", "javascript: URL"),
        (r"\|\s*safe\b", "|safe filter (use |sanitized)"),
    ],
)
def test_AT_SEC_01_templates_have_no_inline_code(pattern: str, why: str) -> None:
    """AT-SEC-01 (template lint): templates never contain inline scripts, styles or handlers."""
    assert _templates(), "no templates found"
    regex = re.compile(pattern, re.IGNORECASE)
    offenders = [
        f"{path.relative_to(TEMPLATES).as_posix()}:{n}"
        for path in _templates()
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if regex.search(line)
    ]
    assert offenders == [], f"{why}: {offenders}"


def test_AT_AGENT_10_only_the_agent_package_talks_to_anthropic_and_nothing_automatic_runs_it() -> None:
    """D-094: the SDK is imported in one module, and the scheduler, bulk add, refreshes and the
    digest never import the board finder, so only a person's click (or the CLI) starts a run."""
    assert (
        _offenders(r"^\s*(import anthropic|from anthropic\b)", exclude=frozenset({"agent/manager.py"})) == []
    )
    manager = (SRC / "agent" / "manager.py").read_text(encoding="utf-8")
    assert "from anthropic import AsyncAnthropic" in manager and "base_url=API_BASE_URL" in manager
    automatic = [
        path
        for path in _python_sources()
        if path.relative_to(SRC)
        .as_posix()
        .startswith(("scheduler", "bulk_add", "ingest/", "notify/", "connectors/"))
    ]
    assert automatic, "the automatic code paths moved: update this test"
    for path in automatic:
        assert "employmentmaxxing.agent" not in path.read_text(encoding="utf-8"), path
