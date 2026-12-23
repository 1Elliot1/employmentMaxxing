"""Where EmploymentMaxxing keeps its data, and the settings it reads.

Precedence (highest first):
- data dir: `--data-dir` option > `EMPLOYMENTMAXXING_DATA_DIR` > the platform user data dir
- database: `EMPLOYMENTMAXXING_DB_URL` > `<data_dir>/employmentmaxxing.db`
- contact email: `EMPLOYMENTMAXXING_CONTACT_EMAIL` > `contact_email` in `<data_dir>/config.toml`

Secrets (API keys, SMTP password) live only in `<data_dir>/.env` and are never written to
`config.toml`, the database, logs or exports (FR-104, NFR-SEC-6).
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import platformdirs
from dotenv import dotenv_values

from employmentmaxxing import APP_NAME, PACKAGE_NAME, __version__
from employmentmaxxing.agent.pricing import DEFAULT_MODEL, MODELS
from employmentmaxxing.errors import ConfigError

ENV_DATA_DIR = "EMPLOYMENTMAXXING_DATA_DIR"
ENV_DB_URL = "EMPLOYMENTMAXXING_DB_URL"
ENV_CONTACT_EMAIL = "EMPLOYMENTMAXXING_CONTACT_EMAIL"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

DB_FILENAME = "employmentmaxxing.db"
CONFIG_FILENAME = "config.toml"
SECRETS_FILENAME = ".env"
ROLE_PROFILES_FILENAME = "role_profiles.yaml"

# Secret names EmploymentMaxxing knows about. Values are only ever read from <data_dir>/.env.
SECRET_KEYS: tuple[str, ...] = (
    "ADZUNA_APP_ID",
    "ADZUNA_APP_KEY",
    "USAJOBS_API_KEY",
    "SMTP_PASSWORD",
    "ANTHROPIC_API_KEY",
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_BUDGET_KEY = re.compile(r"^[a-z0-9_]+_per_(day|month)$")


@dataclass(frozen=True)
class Paths:
    """Every on-disk location EmploymentMaxxing uses, derived from one data dir."""

    data_dir: Path

    @property
    def db_path(self) -> Path:
        """The default SQLite database file."""
        return self.data_dir / DB_FILENAME

    @property
    def config_path(self) -> Path:
        """Non-secret settings (TOML)."""
        return self.data_dir / CONFIG_FILENAME

    @property
    def secrets_path(self) -> Path:
        """Secrets (`KEY=value` lines)."""
        return self.data_dir / SECRETS_FILENAME

    @property
    def role_profiles_path(self) -> Path:
        """The user's editable role profiles (YAML)."""
        return self.data_dir / ROLE_PROFILES_FILENAME

    @property
    def logs_dir(self) -> Path:
        """Rotating JSON-lines logs."""
        return self.data_dir / "logs"

    @property
    def backups_dir(self) -> Path:
        """Database backups."""
        return self.data_dir / "backups"

    def ensure(self) -> None:
        """Create the data dir and its subfolders if they are missing."""
        for directory in (self.data_dir, self.logs_dir, self.backups_dir):
            directory.mkdir(parents=True, exist_ok=True)


def default_data_dir() -> Path:
    """The platform's per-user data dir, e.g. `%LOCALAPPDATA%\\employmentmaxxing`."""
    return Path(platformdirs.user_data_dir(PACKAGE_NAME, appauthor=False, roaming=False))


def resolve_data_dir(explicit: Path | None = None, environ: Mapping[str, str] | None = None) -> Path:
    """Pick the data dir: explicit option, then the environment variable, then the platform default."""
    env = os.environ if environ is None else environ
    if explicit is not None:
        chosen = explicit
    elif env.get(ENV_DATA_DIR):
        chosen = Path(env[ENV_DATA_DIR])
    else:
        chosen = default_data_dir()
    return chosen.expanduser().resolve()


def database_url(paths: Paths, environ: Mapping[str, str] | None = None) -> str:
    """The SQLAlchemy URL: `EMPLOYMENTMAXXING_DB_URL` if set, else the SQLite file in the data dir."""
    env = os.environ if environ is None else environ
    override = env.get(ENV_DB_URL, "").strip()
    if override:
        return override
    return f"sqlite:///{paths.db_path.as_posix()}"


def sqlite_file_from_url(url: str) -> Path | None:
    """Return the database file for a file-backed SQLite URL, or None for anything else."""
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return None
    rest = url[len(prefix) :].split("?", 1)[0]
    if not rest or rest == ":memory:":
        return None
    return Path(rest)


@dataclass(frozen=True)
class Settings:
    """Non-secret settings from `<data_dir>/config.toml`. Missing keys take these defaults."""

    contact_email: str | None = None
    timezone: str = "local"
    refresh_interval_hours: int = 6
    followup_days: int = 7
    ghost_after_days: int = 21
    stale_after_days: int = 10
    # Today page: applications to send each day (0 turns the goal and its streak off).
    daily_goal: int = 5
    theme: str = "system"
    extra_allowed_hosts: tuple[str, ...] = field(default_factory=tuple)
    auto_watch_discovered: bool = True
    max_watched_companies: int = 300
    # Call budgets per source, e.g. {"adzuna_per_day": 15, "adzuna_per_month": 200} (FR-204).
    budgets: Mapping[str, int] = field(default_factory=dict)
    # Daily email digest (FR-802). The SMTP password lives in .env as SMTP_PASSWORD.
    digest_enabled: bool = False
    digest_time: str = "08:00"
    digest_min_score: int = 55
    digest_to: str | None = None
    # An email right after a refresh finds a Strong match, and how many a day at most (D-118).
    alerts_enabled: bool = False
    alerts_per_day: int = 3
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_security: str = "starttls"
    smtp_username: str | None = None
    smtp_from: str | None = None
    # Scraper plugin (SPEC §11): hours between runs of one site; never below 1.
    scraper_min_interval_hours: int = 6
    # Claude board finder (D-094): off unless turned on; the key lives in .env as ANTHROPIC_API_KEY.
    board_finder_enabled: bool = False
    board_finder_model: str = DEFAULT_MODEL
    board_finder_monthly_cents: int = 200
    board_finder_run_cents: int = 50
    # Every backup is also copied to this folder (OneDrive, a USB drive...) when set (D-109).
    backup_copy_dir: str | None = None

    def tzinfo(self) -> ZoneInfo | None:
        """The configured zone, or None for "use the operating system's local zone"."""
        if self.timezone in ("", "local"):
            return None
        return ZoneInfo(self.timezone)


_INT_SETTINGS = {
    "refresh_interval_hours": (1, 24 * 7),
    "followup_days": (1, 365),
    "ghost_after_days": (1, 365),
    "stale_after_days": (1, 365),
    "daily_goal": (0, 50),
    "max_watched_companies": (0, 5000),
    "digest_min_score": (0, 100),
    "alerts_per_day": (1, 24),
    "smtp_port": (1, 65535),
    "scraper_min_interval_hours": (1, 24 * 7),
    "board_finder_monthly_cents": (10, 5000),
    "board_finder_run_cents": (5, 500),
}
_THEMES = {"system", "light", "dark", "neon-noir", "synthwave"}
_SMTP_SECURITY = {"starttls", "ssl"}
_TIME_OF_DAY = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def parse_settings(data: Mapping[str, Any]) -> Settings:
    """Validate a parsed config.toml mapping. Raises ConfigError with a plain-language message."""
    known = {f.name for f in fields(Settings)}
    values: dict[str, Any] = {}
    for key, value in data.items():
        if key not in known:
            continue  # unknown keys are ignored so older/newer config files still load
        values[key] = value
    for key, (low, high) in _INT_SETTINGS.items():
        if key in values:
            value = values[key]
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise ConfigError(f"{key} must be a whole number from {low} to {high} (got {value!r})")
    email = values.get("contact_email")
    if email in ("", None):
        values["contact_email"] = None
    elif not isinstance(email, str) or not _EMAIL_RE.match(email):
        raise ConfigError(f"contact_email doesn't look like an email address: {email!r}")
    tz = values.get("timezone", "local")
    if not isinstance(tz, str):
        raise ConfigError(f"timezone must be text like 'America/New_York' or 'local' (got {tz!r})")
    if tz not in ("", "local"):
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ConfigError(f"unknown timezone {tz!r}; use a name like 'America/New_York'") from exc
    if not isinstance(values.get("auto_watch_discovered", True), bool):
        raise ConfigError("auto_watch_discovered must be true or false")
    if values.get("theme", "system") not in _THEMES:
        raise ConfigError(f"theme must be one of {sorted(_THEMES)} (got {values['theme']!r})")
    hosts = values.get("extra_allowed_hosts", ())
    if not isinstance(hosts, list | tuple) or not all(isinstance(h, str) for h in hosts):
        raise ConfigError("extra_allowed_hosts must be a list of host:port strings")
    values["extra_allowed_hosts"] = tuple(hosts)
    budgets = values.get("budgets", {})
    if not isinstance(budgets, Mapping) or not all(
        isinstance(k, str)
        and _BUDGET_KEY.match(k)
        and isinstance(v, int)
        and not isinstance(v, bool)
        and 0 <= v <= 100_000
        for k, v in budgets.items()
    ):
        raise ConfigError("[budgets] entries look like adzuna_per_day = 15 (whole numbers, 0 or more)")
    values["budgets"] = dict(budgets)
    _check_digest(values)
    if not isinstance(values.get("board_finder_enabled", False), bool):
        raise ConfigError("board_finder_enabled must be true or false")
    if values.get("board_finder_model", DEFAULT_MODEL) not in MODELS:
        raise ConfigError(f"board_finder_model must be one of {sorted(MODELS)}")
    copy_dir = values.get("backup_copy_dir")
    if copy_dir in ("", None):
        values["backup_copy_dir"] = None
    elif not isinstance(copy_dir, str):
        raise ConfigError("backup_copy_dir must be a folder path, like 'D:\\Backups'")
    return Settings(**values)


def _check_digest(values: dict[str, Any]) -> None:
    """Validate the digest and SMTP keys (empty strings mean "not set")."""
    if not isinstance(values.get("digest_enabled", False), bool):
        raise ConfigError("digest_enabled must be true or false")
    if not isinstance(values.get("alerts_enabled", False), bool):
        raise ConfigError("alerts_enabled must be true or false")
    if not _TIME_OF_DAY.match(str(values.get("digest_time", "08:00"))):
        raise ConfigError('digest_time must be a 24-hour time like "08:00"')
    if values.get("smtp_security", "starttls") not in _SMTP_SECURITY:
        raise ConfigError('smtp_security must be "starttls" (usually port 587) or "ssl" (usually 465)')
    for key in ("digest_to", "smtp_from", "smtp_username", "smtp_host"):
        value = values.get(key)
        if value in ("", None):
            values[key] = None
        elif not isinstance(value, str):
            raise ConfigError(f"{key} must be text")
    for key in ("digest_to", "smtp_from"):
        if values[key] is not None and not _EMAIL_RE.match(values[key]):
            raise ConfigError(f"{key} doesn't look like an email address: {values[key]!r}")
    if values["smtp_host"] is not None and not _HOST.match(values["smtp_host"]):
        raise ConfigError(
            f"smtp_host should be a server name like smtp.gmail.com (got {values['smtp_host']!r})"
        )


def load_settings(paths: Paths) -> Settings:
    """Read config.toml if it exists; otherwise return the defaults."""
    if not paths.config_path.exists():
        return Settings()
    try:
        data = tomllib.loads(paths.config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{paths.config_path} is not valid TOML: {exc}") from exc
    return parse_settings(data)


DEFAULT_CONFIG_TOML = """\
# EmploymentMaxxing settings.
# Secrets (API keys, SMTP password) never go in this file: they live in .env next to it.

# Optional. Sent in the User-Agent to job APIs that ask for a contact.
# The EMPLOYMENTMAXXING_CONTACT_EMAIL environment variable overrides it.
contact_email = ""

# "local" follows your computer's time zone, or use a name like "America/New_York".
timezone = "local"

refresh_interval_hours = 6
followup_days = 7
ghost_after_days = 21
stale_after_days = 10

# Today page: applications to send each day; 0 turns the goal off.
daily_goal = 5

# system, light or dark
theme = "system"

# Companies found through links in other sources are watched automatically, up to this many.
auto_watch_discovered = true
max_watched_companies = 300

# Daily email digest: new jobs from saved searches with "Email me" on, and follow-ups due.
# Put the SMTP password (for Gmail or Outlook, an "app password") in .env as SMTP_PASSWORD.
digest_enabled = false
digest_time = "08:00"
digest_min_score = 55
digest_to = ""
# Also email Strong matches right after a refresh finds them, up to this many emails a day.
alerts_enabled = false
alerts_per_day = 3
smtp_host = ""
smtp_port = 587
smtp_security = "starttls"
smtp_username = ""
smtp_from = ""

# Scraper plugin (off unless you turn it on): hours between runs of one site, at least 1.
scraper_min_interval_hours = 6

# Claude board finder (off unless you turn it on; see docs/BOARD_FINDER.md). It needs an Anthropic
# API key in .env as ANTHROPIC_API_KEY and spends at most these amounts, in US cents.
board_finder_enabled = false
board_finder_model = "claude-opus-5-5"
board_finder_monthly_cents = 200
board_finder_run_cents = 50
"""


def write_default_config(paths: Paths) -> bool:
    """Create config.toml with defaults if it doesn't exist. Returns True if a file was written."""
    if paths.config_path.exists():
        return False
    paths.config_path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    return True


def load_secrets(paths: Paths) -> dict[str, str]:
    """Read `<data_dir>/.env` without touching `os.environ`. Empty values are dropped."""
    if not paths.secrets_path.exists():
        return {}
    raw = dotenv_values(paths.secrets_path)
    return {key: value for key, value in raw.items() if value}


def contact_email(settings: Settings, environ: Mapping[str, str] | None = None) -> str | None:
    """The User-Agent contact: environment variable first, then config.toml."""
    env = os.environ if environ is None else environ
    from_env = env.get(ENV_CONTACT_EMAIL, "").strip()
    if from_env:
        if not _EMAIL_RE.match(from_env):
            raise ConfigError(f"{ENV_CONTACT_EMAIL} doesn't look like an email address")
        return from_env
    return settings.contact_email


def user_agent(email: str | None) -> str:
    """The User-Agent sent to every source (NFR-POL-3)."""
    contact = f"; +contact:{email}" if email else ""
    return f"{APP_NAME}/{__version__} (personal job search{contact})"


def is_loopback_host(host: str) -> bool:
    """True for addresses that only this computer can reach."""
    return host.strip().lower().strip("[]") in LOOPBACK_HOSTS
