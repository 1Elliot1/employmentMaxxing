"""Structured JSON logs, rotation settings and secret redaction (NFR-OBS-1, NFR-SEC-6)."""

from __future__ import annotations

import json
import logging
import logging.handlers
from pathlib import Path

import pytest

from employmentmaxxing.logging import (
    BACKUP_COUNT,
    LOG_FILENAME,
    MAX_BYTES,
    REDACTED,
    Redactor,
    configure_logging,
    get_logger,
)


def _our_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if getattr(h, "_employmentmaxxing_handler", False)]


def test_json_lines_with_extra_fields(tmp_path: Path) -> None:
    configure_logging(tmp_path)
    log = get_logger("employmentmaxxing.test")
    log.info("fetched board", extra={"source": "greenhouse", "count": 3})
    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("failed")
    lines = (tmp_path / LOG_FILENAME).read_text(encoding="utf-8").splitlines()
    first, second = (json.loads(line) for line in lines[-2:])
    assert first["msg"] == "fetched board"
    assert first["level"] == "INFO"
    assert first["logger"] == "employmentmaxxing.test"
    assert first["source"] == "greenhouse"
    assert first["count"] == 3
    assert first["ts"].endswith("+00:00")
    assert "ValueError: boom" in second["exc"]


def test_rotation_is_5mb_times_5(tmp_path: Path) -> None:
    configure_logging(tmp_path)
    (handler,) = [h for h in _our_handlers() if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert handler.maxBytes == MAX_BYTES == 5 * 1024 * 1024
    assert handler.backupCount == BACKUP_COUNT == 5


def test_configure_is_idempotent(tmp_path: Path) -> None:
    configure_logging(tmp_path, console=True)
    configure_logging(tmp_path, console=True)
    assert len(_our_handlers()) == 2


def test_httpx_and_alembic_are_quiet(tmp_path: Path) -> None:
    configure_logging(tmp_path)
    for name in ("httpx", "httpcore", "alembic"):
        assert logging.getLogger(name).level == logging.WARNING


def test_known_secret_values_never_reach_the_log_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    canary = "CANARY-SECRET-7f3a9c"
    configure_logging(tmp_path, secrets=[canary], console=True)
    get_logger("employmentmaxxing.test").warning("calling %s with key %s", "adzuna", canary)
    text = (tmp_path / LOG_FILENAME).read_text(encoding="utf-8")
    assert canary not in text
    assert REDACTED in text
    assert canary not in capsys.readouterr().err


@pytest.mark.parametrize(
    "line",
    [
        "GET https://api.adzuna.com/v1/api/jobs/us/search/1?app_id=abc123&app_key=s3cr3tvalue&what=x",
        "headers: Authorization-Key: s3cr3tvalue",
        "Authorization: Bearer s3cr3tvalue.more",
        "smtp password=s3cr3tvalue",
        '{"api_key": "s3cr3tvalue"}',
    ],
)
def test_secret_patterns_are_redacted(line: str) -> None:
    assert "s3cr3tvalue" not in Redactor().redact(line)


def test_ordinary_text_is_untouched() -> None:
    text = "author: Jane; 12 tokens left; monkey business"
    assert Redactor().redact(text) == text


def test_short_values_are_not_treated_as_secrets() -> None:
    redactor = Redactor(["ab", ""])
    assert redactor.redact("about tab") == "about tab"
