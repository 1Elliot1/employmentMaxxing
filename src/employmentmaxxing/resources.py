"""Locate bundled data files (metros, starter role profiles, scoring weights).

In a source checkout or editable install they are read from the repo's `config/` folder, the
single source of truth. Built wheels carry copies under `employmentmaxxing/data/` (see the hatch
`force-include` table in pyproject.toml).
"""

from __future__ import annotations

from pathlib import Path

from employmentmaxxing.errors import ConfigError

_PACKAGE_DATA = Path(__file__).resolve().parent / "data"
_REPO_CONFIG = Path(__file__).resolve().parents[2] / "config"


def bundled_config_path(name: str) -> Path:
    """Path of a bundled config file such as `metros.yaml`."""
    for folder in (_PACKAGE_DATA, _REPO_CONFIG):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    raise ConfigError(f"bundled file {name} is missing from this installation")
