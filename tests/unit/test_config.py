"""Data dir, database URL, settings, secrets and User-Agent resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from employmentmaxxing import __version__
from employmentmaxxing.config import (
    ENV_CONTACT_EMAIL,
    ENV_DATA_DIR,
    ENV_DB_URL,
    Paths,
    Settings,
    contact_email,
    database_url,
    default_data_dir,
    is_loopback_host,
    load_secrets,
    load_settings,
    parse_settings,
    resolve_data_dir,
    sqlite_file_from_url,
    user_agent,
    write_default_config,
)
from employmentmaxxing.errors import ConfigError


def test_AT_PLAT_04_data_dir_precedence_option_beats_env_beats_default(tmp_path: Path) -> None:
    """AT-PLAT-04: --data-dir wins over EMPLOYMENTMAXXING_DATA_DIR, which wins over the default."""
    option, env_dir = tmp_path / "option", tmp_path / "env"
    environ = {ENV_DATA_DIR: str(env_dir)}
    assert resolve_data_dir(option, environ) == option.resolve()
    assert resolve_data_dir(None, environ) == env_dir.resolve()
    assert resolve_data_dir(None, {}) == default_data_dir().resolve()


def test_default_data_dir_is_named_after_the_package() -> None:
    assert default_data_dir().name == "employmentmaxxing"


def test_database_url_honors_env_override(tmp_path: Path) -> None:
    paths = Paths(tmp_path)
    assert database_url(paths, {}) == f"sqlite:///{(tmp_path / 'employmentmaxxing.db').as_posix()}"
    assert database_url(paths, {ENV_DB_URL: "sqlite:///elsewhere.db"}) == "sqlite:///elsewhere.db"
    assert database_url(paths, {ENV_DB_URL: "   "}).endswith("employmentmaxxing.db")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("sqlite:///C:/data/app.db", Path("C:/data/app.db")),
        ("sqlite:////var/data/app.db", Path("/var/data/app.db")),
        ("sqlite:///rel.db?mode=ro", Path("rel.db")),
        ("sqlite:///:memory:", None),
        ("sqlite://", None),
        ("postgresql://x/y", None),
    ],
)
def test_sqlite_file_from_url(url: str, expected: Path | None) -> None:
    assert sqlite_file_from_url(url) == expected


def test_paths_ensure_creates_subfolders(tmp_path: Path) -> None:
    paths = Paths(tmp_path / "new")
    paths.ensure()
    assert paths.logs_dir.is_dir()
    assert paths.backups_dir.is_dir()
    assert paths.role_profiles_path.name == "role_profiles.yaml"


def test_settings_defaults_when_file_missing(tmp_path: Path) -> None:
    settings = load_settings(Paths(tmp_path))
    assert settings == Settings()
    assert settings.followup_days == 7
    assert settings.ghost_after_days == 21
    assert settings.stale_after_days == 10
    assert settings.refresh_interval_hours == 6
    assert settings.tzinfo() is None


def test_default_config_file_round_trips(tmp_path: Path) -> None:
    paths = Paths(tmp_path)
    assert write_default_config(paths) is True
    assert write_default_config(paths) is False  # never overwrites
    assert load_settings(paths) == Settings()


def test_settings_file_values_are_read(tmp_path: Path) -> None:
    paths = Paths(tmp_path)
    paths.config_path.write_text(
        'contact_email = "me@example.com"\ntimezone = "America/New_York"\nfollowup_days = 5\n'
        'theme = "dark"\nextra_allowed_hosts = ["box.local:8765"]\nunknown_key = 1\n',
        encoding="utf-8",
    )
    settings = load_settings(paths)
    assert settings.contact_email == "me@example.com"
    assert settings.followup_days == 5
    assert settings.theme == "dark"
    assert settings.extra_allowed_hosts == ("box.local:8765",)
    assert str(settings.tzinfo()) == "America/New_York"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"followup_days": 0}, "followup_days"),
        ({"followup_days": True}, "followup_days"),
        ({"stale_after_days": "ten"}, "stale_after_days"),
        ({"contact_email": "not-an-email"}, "contact_email"),
        ({"contact_email": 5}, "contact_email"),
        ({"timezone": "Mars/Olympus"}, "timezone"),
        ({"timezone": 3}, "timezone"),
        ({"theme": "neon"}, "theme"),
        ({"extra_allowed_hosts": "box:1"}, "extra_allowed_hosts"),
    ],
)
def test_invalid_settings_raise_plain_errors(data: dict[str, object], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_settings(data)


def test_invalid_toml_is_a_config_error(tmp_path: Path) -> None:
    paths = Paths(tmp_path)
    paths.config_path.write_text("followup_days = = 3", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_settings(paths)


def test_contact_email_env_overrides_config() -> None:
    settings = Settings(contact_email="file@example.com")
    assert contact_email(settings, {}) == "file@example.com"
    assert contact_email(settings, {ENV_CONTACT_EMAIL: "env@example.com"}) == "env@example.com"
    assert contact_email(Settings(), {}) is None
    with pytest.raises(ConfigError, match=ENV_CONTACT_EMAIL):
        contact_email(settings, {ENV_CONTACT_EMAIL: "nope"})


def test_user_agent_format_matches_nfr_pol_3() -> None:
    assert user_agent(None) == f"EmploymentMaxxing/{__version__} (personal job search)"
    assert (
        user_agent("me@example.com")
        == f"EmploymentMaxxing/{__version__} (personal job search; +contact:me@example.com)"
    )


def test_secrets_come_only_from_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = Paths(tmp_path)
    assert load_secrets(paths) == {}
    paths.secrets_path.write_text("ADZUNA_APP_KEY=abc123\nUSAJOBS_API_KEY=\n", encoding="utf-8")
    monkeypatch.setenv("SMTP_PASSWORD", "from-environment")
    assert load_secrets(paths) == {"ADZUNA_APP_KEY": "abc123"}


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("127.0.0.1", True),
        ("localhost", True),
        ("LOCALHOST", True),
        ("::1", True),
        ("[::1]", True),
        ("0.0.0.0", False),
        ("192.168.1.10", False),
        ("::", False),
    ],
)
def test_is_loopback_host(host: str, loopback: bool) -> None:
    assert is_loopback_host(host) is loopback
