"""Writing config.toml and .env from the UI (FR-104, NFR-SEC-6)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

from employmentmaxxing.config import ConfigError, Paths, load_secrets, load_settings, write_default_config
from employmentmaxxing.logging import redactor
from employmentmaxxing.profiles import (
    RoleProfile,
    dump_profiles,
    parse_profiles_yaml,
    save_profiles,
    starter_profiles,
)
from employmentmaxxing.settings_store import save_secrets, save_settings, toml_value


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    folder = Paths(tmp_path / "data")
    folder.ensure()
    return folder


def test_save_settings_replaces_lines_and_keeps_comments(paths: Paths) -> None:
    write_default_config(paths)
    settings = save_settings(paths, {"contact_email": "me@example.com", "refresh_interval_hours": 12})
    text = paths.config_path.read_text(encoding="utf-8")
    assert 'contact_email = "me@example.com"' in text and "refresh_interval_hours = 12" in text
    assert "# Optional. Sent in the User-Agent" in text and text.count("refresh_interval_hours") == 1
    assert (settings.contact_email, settings.refresh_interval_hours) == ("me@example.com", 12)
    assert load_settings(paths) == settings


def test_save_settings_without_a_file_and_before_tables(paths: Paths) -> None:
    save_settings(paths, {"theme": "dark"})
    assert load_settings(paths).theme == "dark"
    paths.config_path.write_text('theme = "light"\n\n[budgets]\nadzuna_per_day = 3\n', encoding="utf-8")
    save_settings(paths, {"followup_days": 9, "theme": "system"})
    settings = load_settings(paths)
    assert (settings.followup_days, settings.theme, settings.budgets) == (9, "system", {"adzuna_per_day": 3})


def test_save_settings_validates_before_writing(paths: Paths) -> None:
    write_default_config(paths)
    before = paths.config_path.read_text(encoding="utf-8")
    with pytest.raises(ConfigError, match="contact_email"):
        save_settings(paths, {"contact_email": "nope"})
    with pytest.raises(ConfigError, match="unknown setting"):
        save_settings(paths, {"Bad-Key": 1})
    assert paths.config_path.read_text(encoding="utf-8") == before


def test_toml_values() -> None:
    assert toml_value(True) == "true" and toml_value(3) == "3"
    assert toml_value('say "hi"\n') == '"say \\"hi\\"\\n"'
    assert toml_value(["a", "b"]) == '["a", "b"]'
    with pytest.raises(ConfigError):
        toml_value(1.5)


def test_save_secrets_sets_removes_and_redacts(paths: Paths, caplog: pytest.LogCaptureFixture) -> None:
    paths.secrets_path.write_text("# my keys\nSMTP_PASSWORD='keep-me-1234'\n", encoding="utf-8")
    stored = save_secrets(paths, {"ADZUNA_APP_KEY": "brand-new-secret-99", "USAJOBS_API_KEY": None})
    assert stored == {"SMTP_PASSWORD": "keep-me-1234", "ADZUNA_APP_KEY": "brand-new-secret-99"}
    assert "# my keys" in paths.secrets_path.read_text(encoding="utf-8")
    assert redactor().redact("key=brand-new-secret-99") == "key=<redacted>"
    save_secrets(paths, {"ADZUNA_APP_KEY": None})
    assert load_secrets(paths) == {"SMTP_PASSWORD": "keep-me-1234"}
    with pytest.raises(ConfigError, match="unknown secret"):
        save_secrets(paths, {"AWS_SECRET": "x"})
    with pytest.raises(ConfigError, match="spaces"):
        save_secrets(paths, {"ADZUNA_APP_KEY": "two words"})
    with pytest.raises(ConfigError, match="spaces"):
        save_secrets(paths, {"ADZUNA_APP_KEY": "line\nbreak"})
    assert not any(
        "brand-new-secret-99" in r.getMessage() for r in caplog.records if r.levelno >= logging.DEBUG
    )


def test_secrets_file_is_owner_only(paths: Paths) -> None:
    """On macOS and Linux only the owner can read .env (Windows has no such mode bits)."""
    save_secrets(paths, {"ADZUNA_APP_ID": "abc12345"})
    assert load_secrets(paths) == {"ADZUNA_APP_ID": "abc12345"}
    if sys.platform != "win32":
        assert paths.secrets_path.stat().st_mode & 0o077 == 0


def test_profiles_round_trip(paths: Paths) -> None:
    starters = starter_profiles()
    assert len(starters) == 4
    assert parse_profiles_yaml(dump_profiles(starters)) == starters
    save_profiles(paths, [*starters[:1], RoleProfile(id="mine", name="Mine")])
    text = paths.role_profiles_path.read_text(encoding="utf-8")
    assert text.startswith("# EmploymentMaxxing role profiles") and "id: mine" in text
    with pytest.raises(ConfigError):
        save_profiles(paths, [RoleProfile(id="Bad Id", name="x")])
    assert "id: mine" in paths.role_profiles_path.read_text(encoding="utf-8")
