"""Structured logging: JSON lines in `<data_dir>/logs/`, rotating at 5 MB x 5 (NFR-OBS-1).

Every handler EmploymentMaxxing installs redacts known secret values and secret-looking
patterns (`app_key=...`, `Authorization-Key: ...`, `Bearer ...`) before anything is written
(NFR-SEC-6).
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

LOG_FILENAME = "employmentmaxxing.log"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 5
REDACTED = "<redacted>"
_MIN_SECRET_LENGTH = 4
_HANDLER_MARK = "_employmentmaxxing_handler"

# Secret-looking fragments that must never reach a log, whatever their value.
_SECRET_PATTERNS: Final = (
    re.compile(
        r"(?i)((?:app_?key|app_?id|api_?key|token|secret|password|passwd|auth)[\"']?\s*[=:]\s*[\"']?)"
        r"[^\s&\"',;]+"
    ),
    re.compile(r"(?i)(authorization-key:\s*)\S+"),
    re.compile(r"(?i)(authorization:\s*(?:bearer|basic)\s+)\S+"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)(x-api-key[\"']?\s*[=:]\s*[\"']?)[^\s&\"',;]+"),
    re.compile(r"()sk-ant-[A-Za-z0-9_-]{6,}"),  # Anthropic keys, wherever they turn up
)

# Attributes every LogRecord has; anything else came in through `extra=` and is logged as a field.
_STANDARD_ATTRS: Final = frozenset(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {
    "message",
    "asctime",
    "taskName",
}


class Redactor:
    """Replaces secret values and secret-looking patterns with `<redacted>`."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets: set[str] = set()
        self.add(secrets)

    def add(self, secrets: Iterable[str]) -> None:
        """Register more secret values (too-short values are ignored to avoid mangling logs)."""
        self._secrets.update(s for s in secrets if s and len(s) >= _MIN_SECRET_LENGTH)

    def redact(self, text: str) -> str:
        """Return `text` with every known secret and secret pattern removed."""
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, REDACTED)
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub(lambda m: m.group(1) + REDACTED, text)
        return text


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts, level, logger, msg, any `extra=` fields, and exc."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self.redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        """Render the record as a redacted JSON line."""
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc"] = record.exc_text or self.formatException(record.exc_info)
        return self.redactor.redact(json.dumps(payload, default=str, ensure_ascii=False))


class ConsoleFormatter(logging.Formatter):
    """Short human-readable lines for the terminal window the launcher opens."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
        self.redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        """Render the record as a redacted console line."""
        return self.redactor.redact(super().format(record))


_redactor = Redactor()
_factory_installed = False


def _install_record_factory() -> None:
    """Redact every log record as it is created, whichever library logs it and whichever handler
    (ours, uvicorn's console, a test's capture) ends up writing it (AT-SEC-05)."""
    global _factory_installed
    if _factory_installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        try:
            message = record.getMessage()
        except (TypeError, ValueError):  # a caller's bad format string: leave it to the handler
            return record
        clean = _redactor.redact(message)
        if clean != message:
            record.msg, record.args = clean, ()
        if record.exc_info and not record.exc_text:
            record.exc_text = _redactor.redact(logging.Formatter().formatException(record.exc_info))
        if record.stack_info:
            record.stack_info = _redactor.redact(record.stack_info)
        return record

    logging.setLogRecordFactory(factory)
    _factory_installed = True


def redactor() -> Redactor:
    """The process-wide redactor (error pages reuse it for tracebacks)."""
    return _redactor


def configure_logging(
    logs_dir: Path | None,
    *,
    secrets: Iterable[str] = (),
    console: bool = False,
    level: int = logging.INFO,
) -> None:
    """Install EmploymentMaxxing's handlers on the root logger. Safe to call more than once."""
    _redactor.add(secrets)
    _install_record_factory()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            root.removeHandler(handler)
            handler.close()
    handlers: list[logging.Handler] = []
    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            logs_dir / LOG_FILENAME,
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setFormatter(JsonFormatter(_redactor))
        handlers.append(file_handler)
    if console:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(ConsoleFormatter(_redactor))
        handlers.append(stream_handler)
    for handler in handlers:
        setattr(handler, _HANDLER_MARK, True)
        root.addHandler(handler)
    root.setLevel(level)
    # httpx logs full request URLs at INFO, including query-string API keys. Keep it quiet.
    # Alembic logs two INFO lines every time a migration context opens; we log our own summary.
    # The Anthropic SDK's client and its HTTP library log request details at DEBUG/INFO.
    for noisy in ("httpx", "httpcore", "hpack", "alembic", "anthropic", "httpx2", "httpcore2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """The project logger for a module: `get_logger(__name__)`."""
    return logging.getLogger(name)
