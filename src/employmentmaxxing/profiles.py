"""Role profiles (SPEC §10, FR-103): `role_profiles.yaml` in the data dir is the source of truth.

Until the user has their own file (the setup wizard copies starter profiles there), the bundled
`config/role_profiles.example.yaml` is used read-only. A broken file never crashes the app: the
loader returns no profiles plus a plain-language error to show.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from employmentmaxxing.config import Paths
from employmentmaxxing.domain import EmploymentType, Seniority
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.resources import bundled_config_path

REMOTE_MODES = ("any", "remote_only", "remote_or_hybrid", "onsite_ok")
REMOTE_SCOPES = ("any", "us", "worldwide")
# Plain wording for each remote mode, shared by Setup, the profile form and the profiles list.
REMOTE_LABELS = {
    "remote_only": "Remote only",
    "remote_or_hybrid": "Remote or hybrid",
    "onsite_ok": "Remote, hybrid or on-site in my locations",
    "any": "Anything",
}
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_LIST_FIELDS = (
    "title_any",
    "title_exclude",
    "seniority_exclude",
    "keywords_any",
    "keywords_exclude",
    "locations",
    "employment_types",
)


@dataclass(frozen=True)
class RoleProfile:
    """One validated profile."""

    id: str
    name: str
    title_any: tuple[str, ...] = ()
    title_exclude: tuple[str, ...] = ()
    seniority_exclude: tuple[str, ...] = ()
    max_years_required: int | None = None
    keywords_any: tuple[str, ...] = ()
    keywords_exclude: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    remote: str = "any"
    remote_scope: str = "any"
    employment_types: tuple[str, ...] = ()
    min_salary: int | None = None
    sources: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True


@dataclass(frozen=True)
class ProfilesResult:
    """What loading found: profiles, where they came from, and any error to show."""

    profiles: tuple[RoleProfile, ...]
    path: Path
    is_user_file: bool
    error: str | None = None

    def get(self, profile_id: str) -> RoleProfile | None:
        """A profile by id."""
        return next((p for p in self.profiles if p.id == profile_id), None)


def _strings(value: Any, name: str, profile_id: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str | int | float) for v in value):
        raise ConfigError(f"profile {profile_id!r}: {name} must be a list of text items")
    return tuple(str(v).strip() for v in value if str(v).strip())


def parse_profile(raw: Any) -> RoleProfile:
    """Validate one profile mapping."""
    if not isinstance(raw, dict):
        raise ConfigError("each profile must be a mapping with an id and a name")
    profile_id = str(raw.get("id", "")).strip()
    if not _ID.match(profile_id):
        raise ConfigError(f"profile id {profile_id!r} must be lower-case letters, digits and dashes")
    name = str(raw.get("name") or profile_id)
    values: dict[str, Any] = {name_: _strings(raw.get(name_), name_, profile_id) for name_ in _LIST_FIELDS}
    seniorities = {s.value for s in Seniority}
    if bad := [s for s in values["seniority_exclude"] if s not in seniorities]:
        raise ConfigError(f"profile {profile_id!r}: unknown seniority {bad[0]!r}")
    types = {t.value for t in EmploymentType} - {"unknown"}
    if bad := [t for t in values["employment_types"] if t not in types]:
        raise ConfigError(f"profile {profile_id!r}: unknown employment type {bad[0]!r}")
    remote = str(raw.get("remote") or "any")
    if remote not in REMOTE_MODES:
        raise ConfigError(f"profile {profile_id!r}: remote must be one of {', '.join(REMOTE_MODES)}")
    scope = str(raw.get("remote_scope") or "any")
    if scope not in REMOTE_SCOPES:
        raise ConfigError(f"profile {profile_id!r}: remote_scope must be one of {', '.join(REMOTE_SCOPES)}")
    numbers: dict[str, int | None] = {}
    for key in ("max_years_required", "min_salary"):
        value = raw.get(key)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ConfigError(f"profile {profile_id!r}: {key} must be a whole number or left empty")
        numbers[key] = value
    sources = raw.get("sources") or {}
    if not isinstance(sources, dict):
        raise ConfigError(f"profile {profile_id!r}: sources must be a mapping")
    return RoleProfile(
        id=profile_id,
        name=name,
        remote=remote,
        remote_scope=scope,
        sources=dict(sources),
        enabled=bool(raw.get("enabled", True)),
        max_years_required=numbers["max_years_required"],
        min_salary=numbers["min_salary"],
        **values,
    )


def parse_profiles_yaml(text: str) -> tuple[RoleProfile, ...]:
    """Parse and validate a whole profiles file."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        raise ConfigError(f"role_profiles.yaml is not valid YAML{where}") from exc
    if data is None:
        return ()
    if not isinstance(data, dict) or not isinstance(data.get("profiles", []), list):
        raise ConfigError("role_profiles.yaml must have a top-level 'profiles:' list")
    profiles = tuple(parse_profile(item) for item in data.get("profiles") or [])
    ids = [p.id for p in profiles]
    if len(ids) != len(set(ids)):
        raise ConfigError("two profiles share the same id")
    return profiles


_PARSED: dict[tuple[str, int, int], tuple[RoleProfile, ...] | ConfigError] = {}


def _parse_file(path: Path) -> tuple[RoleProfile, ...]:
    """Parse a profiles file, reusing the last result while the file is unchanged (YAML is slow)."""
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key not in _PARSED:
        if len(_PARSED) > 32:
            _PARSED.clear()
        try:
            _PARSED[key] = parse_profiles_yaml(path.read_text(encoding="utf-8"))
        except ConfigError as exc:
            _PARSED[key] = exc
    found = _PARSED[key]
    if isinstance(found, ConfigError):
        raise found
    return found


def load_profiles(paths: Paths) -> ProfilesResult:
    """The user's profiles, or the bundled starters if they have none yet. Never raises."""
    user_file = paths.role_profiles_path
    path = user_file if user_file.exists() else bundled_config_path("role_profiles.example.yaml")
    try:
        profiles = _parse_file(path)
    except (ConfigError, OSError, UnicodeDecodeError) as exc:
        return ProfilesResult(profiles=(), path=path, is_user_file=user_file.exists(), error=str(exc))
    return ProfilesResult(profiles=profiles, path=path, is_user_file=user_file.exists())


def starter_profiles() -> tuple[RoleProfile, ...]:
    """The bundled starter profiles (config/role_profiles.example.yaml)."""
    path = bundled_config_path("role_profiles.example.yaml")
    return parse_profiles_yaml(path.read_text(encoding="utf-8"))


def profile_to_dict(profile: RoleProfile) -> dict[str, Any]:
    """A profile as plain YAML-ready data, in the example file's key order."""
    return {
        "id": profile.id,
        "name": profile.name,
        "enabled": profile.enabled,
        "title_any": list(profile.title_any),
        "title_exclude": list(profile.title_exclude),
        "seniority_exclude": list(profile.seniority_exclude),
        "max_years_required": profile.max_years_required,
        "keywords_any": list(profile.keywords_any),
        "keywords_exclude": list(profile.keywords_exclude),
        "locations": list(profile.locations),
        "remote": profile.remote,
        "remote_scope": profile.remote_scope,
        "employment_types": list(profile.employment_types),
        "min_salary": profile.min_salary,
        "sources": dict(profile.sources),
    }


PROFILES_HEADER = """\
# EmploymentMaxxing role profiles (SPEC §10). Edit here or on the Profiles page.
# The full schema, with comments, is in config/role_profiles.example.yaml.
"""


def dump_profiles(profiles: tuple[RoleProfile, ...] | list[RoleProfile]) -> str:
    """The YAML text for a profiles file."""
    data = {"version": 1, "profiles": [profile_to_dict(p) for p in profiles]}
    return PROFILES_HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def save_profiles(paths: Paths, profiles: tuple[RoleProfile, ...] | list[RoleProfile]) -> None:
    """Validate and write the user's role_profiles.yaml (raises ConfigError, writes nothing, if invalid)."""
    text = dump_profiles(profiles)
    parse_profiles_yaml(text)  # round-trip check: what we write must load
    paths.role_profiles_path.write_text(text, encoding="utf-8")


def save_profiles_text(paths: Paths, text: str) -> tuple[RoleProfile, ...]:
    """Save hand-edited YAML after validating it (raises ConfigError with the problem)."""
    profiles = parse_profiles_yaml(text)
    paths.role_profiles_path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return profiles
