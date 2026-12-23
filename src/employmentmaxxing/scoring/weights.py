"""Score weights: bundled defaults, deep-merged with `<data_dir>/scoring.yaml` (SCORING.md §4 rule 8).

An invalid override never breaks scoring: the defaults are used, the problem is logged, and the
UI shows a banner with the message.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from employmentmaxxing.config import Paths
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.logging import get_logger

log = get_logger(__name__)

OVERRIDE_FILENAME = "scoring.yaml"
NUMBER_KEYS = ("base", "cap_not_current_vacancy")
GROUPS = ("freshness", "verification", "transparency", "reposting", "quality", "staffing")


@cache
def default_weights() -> dict[str, Any]:
    """The bundled `scoring/default_weights.yaml`."""
    text = resources.files("employmentmaxxing.scoring").joinpath("default_weights.yaml").read_text("utf-8")
    data: dict[str, Any] = yaml.safe_load(text)
    return data


@dataclass(frozen=True)
class Weights:
    """Weights in use, plus the override problem to show (if any)."""

    data: Mapping[str, Any]
    error: str | None = None
    override_path: Path | None = None

    def get(self, group: str, key: str) -> float:
        """One weight, e.g. `get("freshness", "F1_age_0_3")`."""
        value: float = self.data[group][key]
        return value

    def number(self, key: str) -> float:
        """A top-level number (`base`, `cap_not_current_vacancy`)."""
        value: float = self.data[key]
        return value

    @property
    def evergreen_phrases(self) -> tuple[str, ...]:
        """Phrases that mark always-open "evergreen" postings."""
        return tuple(self.data.get("evergreen_phrases") or ())

    @property
    def evergreen_titles(self) -> tuple[str, ...]:
        """Titles of postings that aren't for one job, like "General Application"."""
        return tuple(self.data.get("evergreen_titles") or ())


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """`override` over `base`: nested mappings merge, everything else (lists included) replaces."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def validate_override(override: Any) -> None:
    """Raise ConfigError unless `override` only sets known weights to numbers (and phrases to text)."""
    if override is None:
        return
    if not isinstance(override, Mapping):
        raise ConfigError("scoring.yaml must be a mapping like `freshness: {F1_age_0_3: 12}`")
    defaults = default_weights()
    for key, value in override.items():
        if key in NUMBER_KEYS:
            if not _is_number(value):
                raise ConfigError(f"scoring.yaml: {key} must be a number")
        elif key in GROUPS:
            if not isinstance(value, Mapping):
                raise ConfigError(f"scoring.yaml: {key} must be a mapping of weights")
            for name, weight in value.items():
                if name not in defaults[key]:
                    raise ConfigError(f"scoring.yaml: unknown weight {key}.{name}")
                if not _is_number(weight):
                    raise ConfigError(f"scoring.yaml: {key}.{name} must be a number")
        elif key in ("evergreen_phrases", "evergreen_titles"):
            if not isinstance(value, list) or not all(isinstance(p, str) and p.strip() for p in value):
                raise ConfigError(f"scoring.yaml: {key} must be a list of phrases")
        else:
            raise ConfigError(f"scoring.yaml: unknown setting {key!r}")


def load_weights(paths: Paths) -> Weights:
    """Defaults merged with the user's override; never raises."""
    path = paths.data_dir / OVERRIDE_FILENAME
    if not path.exists():
        return Weights(default_weights())
    try:
        override = yaml.safe_load(path.read_text(encoding="utf-8"))
        validate_override(override)
    except (yaml.YAMLError, ConfigError, OSError, UnicodeDecodeError) as exc:
        message = str(exc) if isinstance(exc, ConfigError) else "scoring.yaml is not valid YAML"
        log.error("ignoring scoring.yaml; using default weights", extra={"problem": message})
        return Weights(default_weights(), error=message, override_path=path)
    return Weights(deep_merge(default_weights(), override or {}), override_path=path)
