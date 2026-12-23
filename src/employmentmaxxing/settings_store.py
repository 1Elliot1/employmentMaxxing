"""Writing settings and secrets from the UI (FR-101, FR-104).

- `config.toml`: each key's line is replaced in place, so the file's comments survive. The new
  text is validated before it's written; a bad value raises ConfigError and changes nothing.
- `.env`: only known secret names, one `NAME='value'` line each. Values are never logged or shown
  back in the UI; the redactor learns new values at once so they can't leak into logs later.
- `apply_to_context` refreshes the running app's settings, secrets and User-Agent.
"""

from __future__ import annotations

import contextlib
import json
import re
import stat
import tomllib
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from employmentmaxxing.config import (
    DEFAULT_CONFIG_TOML,
    SECRET_KEYS,
    Paths,
    Settings,
    contact_email,
    load_secrets,
    parse_settings,
    user_agent,
)
from employmentmaxxing.db.models import Setting
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.logging import redactor
from employmentmaxxing.runtime import AppContext

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

SETUP_DONE_KEY = "setup_complete"
BLOCKLIST_KEY = "company_blocklist"
MAX_BLOCKED = 500
MAX_COMPANY_NAME = 120

_SAFE_SECRET = re.compile(r"^[\x21-\x7e]{1,200}$")  # printable ASCII, no spaces or line breaks


def toml_value(value: Any) -> str:
    """A Python value as TOML (strings, whole numbers, booleans and lists of strings)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)  # JSON string escapes are valid TOML
    if isinstance(value, list | tuple) and all(isinstance(v, str) for v in value):
        return "[" + ", ".join(json.dumps(v, ensure_ascii=False) for v in value) + "]"
    raise ConfigError(f"can't store {type(value).__name__} in config.toml")


def save_settings(paths: Paths, updates: Mapping[str, Any]) -> Settings:
    """Set top-level config.toml keys, keeping everything else. Returns the validated settings."""
    text = (
        paths.config_path.read_text(encoding="utf-8") if paths.config_path.exists() else DEFAULT_CONFIG_TOML
    )
    for key, value in updates.items():
        if not re.fullmatch(r"[a-z_]+", key):
            raise ConfigError(f"unknown setting {key!r}")
        line = f"{key} = {toml_value(value)}"
        pattern = re.compile(rf"(?m)^{re.escape(key)}\s*=.*$")
        table = re.search(r"(?m)^\[", text)
        head = text[: table.start()] if table else text
        found = pattern.search(head)
        if found:
            head = head[: found.start()] + line + head[found.end() :]
        else:
            head = head.rstrip("\n") + f"\n{line}\n" + ("\n" if table else "")
        text = head + (text[table.start() :] if table else "")
    try:
        settings = parse_settings(tomllib.loads(text))
    except tomllib.TOMLDecodeError as exc:  # pragma: no cover - toml_value only writes valid TOML
        raise ConfigError(f"the new settings aren't valid TOML: {exc}") from exc
    paths.config_path.write_text(text, encoding="utf-8")
    return settings


def check_secrets(updates: Mapping[str, str | None]) -> None:
    """Raise ConfigError if these can't be saved. A form that also saves settings checks this first,
    so a refused key leaves everything as it was (P-110)."""
    unknown = sorted(set(updates) - set(SECRET_KEYS))
    if unknown:
        raise ConfigError(f"unknown secret name(s): {', '.join(unknown)}")
    for name, value in updates.items():
        if value and not _SAFE_SECRET.match(value):
            raise ConfigError(f"{name} contains spaces or characters a key never has; paste it again")


def save_secrets(paths: Paths, updates: Mapping[str, str | None]) -> dict[str, str]:
    """Set (or, with None/""), remove secrets in `.env`. Returns the secrets now stored."""
    check_secrets(updates)
    existing = (
        paths.secrets_path.read_text(encoding="utf-8").splitlines() if paths.secrets_path.exists() else []
    )
    kept = [line for line in existing if line.split("=", 1)[0].strip() not in updates]
    added = [f"{name}='{value}'" for name, value in updates.items() if value]
    paths.secrets_path.write_text("\n".join([*kept, *added]) + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):  # owner only on POSIX; some filesystems can't
        paths.secrets_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    redactor().add(value for value in updates.values() if value)
    return load_secrets(paths)


def apply_to_context(
    ctx: AppContext, settings: Settings | None = None, secrets: dict[str, str] | None = None
) -> None:
    """Make new settings/secrets take effect without a restart."""
    if settings is not None:
        ctx.settings = settings
        ctx.contact_email = contact_email(settings)
        ctx.user_agent = user_agent(ctx.contact_email)
    if secrets is not None:
        ctx.secrets.clear()
        ctx.secrets.update(secrets)


def company_blocklist(session: Session) -> tuple[str, ...]:
    """Companies whose jobs are never shown, in any search or email (FR-602)."""
    row = session.get(Setting, BLOCKLIST_KEY)
    return tuple(str(v) for v in (row.value or [])) if row else ()


def save_company_blocklist(session: Session, names: Iterable[str]) -> tuple[str, ...]:
    """Replace the list: blank and repeated names are dropped (caller commits)."""
    tidy: dict[str, str] = {}
    for name in (" ".join(raw.split()) for raw in names):
        if re.search(r"\w", name):
            tidy.setdefault(name.lower(), name)
    if len(tidy) > MAX_BLOCKED or any(len(name) > MAX_COMPANY_NAME for name in tidy.values()):
        raise ConfigError(f"up to {MAX_BLOCKED} companies, each under {MAX_COMPANY_NAME} characters")
    row = session.get(Setting, BLOCKLIST_KEY)
    if row is None:
        row = Setting(key=BLOCKLIST_KEY)
        session.add(row)
    row.value = sorted(tidy.values(), key=str.lower)
    return tuple(row.value)


def setup_done(session: Session) -> bool:
    """True once the setup wizard has been saved."""
    row = session.get(Setting, SETUP_DONE_KEY)
    return bool(row is not None and row.value)


def setup_pending(session: Session, paths: Paths) -> bool:
    """True on a new install until the wizard is saved (or a profiles file is put in place by hand):
    the app doesn't know yet what to look for."""
    return not setup_done(session) and not paths.role_profiles_path.exists()


def mark_setup_done(session: Session) -> None:
    """Remember that the wizard was saved (caller commits)."""
    row = session.get(Setting, SETUP_DONE_KEY)
    if row is None:
        session.add(Setting(key=SETUP_DONE_KEY, value=True))
    else:
        row.value = True
