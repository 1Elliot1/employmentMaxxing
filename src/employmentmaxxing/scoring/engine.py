"""The Real Job Score formula (docs/SCORING.md §1-4). Pure: inputs and weights in, score out.

    raw   = base + sum(points of every fired signal)
    score = clamp(round(raw), 0, 100), then min(score, cap) for a "not a current vacancy" posting

A signal fires when its condition holds, whatever its weight (so a 0-point signal still shows
in the breakdown as information). Rounding happens once, at the end, half away from zero.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from functools import cache
from typing import Any

from employmentmaxxing.scoring.disclosure import FILL_BY, NOT_CURRENT
from employmentmaxxing.scoring.weights import Weights

DISCLOSED_ORIGINS = frozenset({"structured", "parsed"})
SHORT_DESCRIPTION_CHARS = 400
MASS_POSTING_LOCATIONS = 15

# (signal id, weight key, lowest age, highest age, label)
_FRESHNESS = (
    ("F1", "F1_age_0_3", 0, 3, "Posted in the last 3 days"),
    ("F2", "F2_age_4_7", 4, 7, "Posted 4-7 days ago"),
    ("F3", "F3_age_8_14", 8, 14, "Posted 8-14 days ago"),
    ("F4", "F4_age_15_30", 15, 30, "Posted 15-30 days ago"),
    ("F5", "F5_age_31_60", 31, 60, "Posted 31-60 days ago"),
    ("F6", "F6_age_61_up", 61, math.inf, "Posted more than 60 days ago"),
)


@dataclass(frozen=True)
class ScoreInputs:
    """Everything the formula looks at, already worked out from the job and its postings."""

    age_days: int
    posted_confidence: str  # exact | approx | lower_bound
    today: date
    posted_evidence: str = ""
    verified: bool = False
    verified_evidence: str = ""
    contradicted: bool = False
    contradicted_evidence: str = ""
    salary_origin: str | None = None
    salary_evidence: str = ""
    disclosure: str = "none"
    disclosure_evidence: str = ""
    fill_by_date: date | None = None
    text: str = ""  # title + description, for evergreen phrases
    repost_count: int = 0
    description_length: int = 0
    provides_full_description: bool = True
    mass_locations: int = 1
    is_staffing: bool = False


@dataclass(frozen=True)
class Signal:
    """One fired signal: what the breakdown shows."""

    signal_id: str
    label: str
    points: float
    evidence: str = ""

    def as_dict(self) -> dict[str, Any]:
        """The `score_breakdown` entry."""
        points = int(self.points) if float(self.points).is_integer() else self.points
        return {"signal_id": self.signal_id, "label": self.label, "points": points, "evidence": self.evidence}


@dataclass(frozen=True)
class ScoreResult:
    """The score, the raw sum and the fired signals."""

    score: int
    raw: float
    signals: tuple[Signal, ...]
    capped: bool = False

    @property
    def signal_ids(self) -> set[str]:
        """The ids that fired (what the worked-example tests compare)."""
        return {s.signal_id for s in self.signals}

    def breakdown(self) -> list[dict[str, Any]]:
        """`job.score_breakdown`, biggest effect first."""
        ordered = sorted(self.signals, key=lambda s: (-abs(s.points), s.signal_id))
        return [s.as_dict() for s in ordered]


@dataclass(frozen=True)
class Bucket:
    """A score band with its label (SCORING.md §3)."""

    key: str
    label: str
    meaning: str


BUCKETS = (
    (75, Bucket("strong", "Strong", "Recent, verified, transparent. Apply soon.")),
    (55, Bucket("good", "Good", "Probably real. Normal priority.")),
    (
        35,
        Bucket("caution", "Caution", "Old, unverified, or carrying red flags. Check before investing time."),
    ),
    (0, Bucket("ghost", "Likely stale/ghost", "Contradicted, very old, or self-declared non-vacancy.")),
)


def bucket(score: int) -> Bucket:
    """The band a score falls in."""
    return next(band for floor, band in BUCKETS if score >= floor)


def _round(value: float) -> int:
    return math.floor(value + 0.5) if value >= 0 else -math.floor(-value + 0.5)


def _freshness(inputs: ScoreInputs, weights: Weights) -> Signal:
    age = max(inputs.age_days, 0)
    signal_id, key, _low, _high, label = next(f for f in _FRESHNESS if f[2] <= age <= f[3])
    points = weights.get("freshness", key)
    evidence = inputs.posted_evidence
    cap = weights.get("freshness", "approx_positive_cap")
    if inputs.posted_confidence != "exact" and points > cap:
        points = cap
        evidence = f"{evidence}; the date isn't exact, so this counts at most {cap:+g}".lstrip("; ")
    return Signal(signal_id, label, points, evidence)


def _evergreen_phrase(text: str, phrases: tuple[str, ...]) -> str | None:
    """The first phrase in the text as whole words: "join our talented team" isn't one (P-150).
    Looking for its words first is much faster than the pattern, and most texts lack one."""
    lowered = text.lower()
    likely = (p for p in phrases if all(word in lowered for word in _phrase_words(p)))
    return next((p for p in likely if _phrase_pattern(p).search(text)), None)


@cache
def _phrase_words(phrase: str) -> tuple[str, ...]:
    return tuple(word for word in re.split(r"[\s-]+", phrase.strip().lower()) if word)


@cache
def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    words = r"[\s-]+".join(re.escape(word) for word in re.split(r"[\s-]+", phrase.strip()))
    return re.compile(rf"(?<!\w){words}s?(?!\w)", re.IGNORECASE)


def _evergreen_title(text: str, titles: tuple[str, ...]) -> str | None:
    """A title that is one of `titles`, alone or before or after a dash: "General Application - Sales"."""
    parts = re.split(r"\s+[-\u2013\u2014|]\s+|[:(),/]", text.partition("\n")[0].lower())
    return next((t for t in titles if t.lower() in {part.strip() for part in parts}), None)


def compute_score(inputs: ScoreInputs, weights: Weights) -> ScoreResult:
    """SCORING.md §1-4 for one job."""
    signals = [_freshness(inputs, weights)]
    if inputs.verified:
        signals.append(
            Signal(
                "V1",
                "Live on the employer's own site",
                weights.get("verification", "V1_verified"),
                inputs.verified_evidence,
            )
        )
    elif inputs.contradicted:
        signals.append(
            Signal(
                "V2",
                "Missing from the employer's own job board",
                weights.get("verification", "V2_contradicted"),
                inputs.contradicted_evidence,
            )
        )
    if inputs.salary_origin in DISCLOSED_ORIGINS:
        signals.append(
            Signal(
                "T1",
                "Salary disclosed",
                weights.get("transparency", "T1_salary_disclosed"),
                inputs.salary_evidence,
            )
        )
    if (
        inputs.disclosure == FILL_BY
        and inputs.fill_by_date is not None
        and inputs.fill_by_date >= inputs.today
    ):
        signals.append(
            Signal(
                "T2",
                "Says when it will be filled",
                weights.get("transparency", "T2_fill_by_date"),
                f"intends to fill by {inputs.fill_by_date.isoformat()}",
            )
        )
    if inputs.disclosure == NOT_CURRENT:
        signals.append(
            Signal(
                "T3",
                "Says it is not a current vacancy",
                weights.get("transparency", "T3_not_current_vacancy"),
                inputs.disclosure_evidence,
            )
        )
    phrase = _evergreen_title(inputs.text, weights.evergreen_titles) or _evergreen_phrase(
        inputs.text, weights.evergreen_phrases
    )
    if phrase is not None:
        signals.append(
            Signal(
                "T4",
                "Evergreen or talent-pool wording",
                weights.get("transparency", "T4_evergreen_language"),
                f'mentions "{phrase}"',
            )
        )
    if inputs.repost_count > 0:
        per = weights.get("reposting", "R1_per_repost")
        floor = weights.get("reposting", "R1_max_total")
        points = max(per * inputs.repost_count, floor)
        times = "once" if inputs.repost_count == 1 else f"{inputs.repost_count} times"
        signals.append(Signal("R1", "Reposted", points, f"reposted {times}"))
    if inputs.description_length < SHORT_DESCRIPTION_CHARS and inputs.provides_full_description:
        signals.append(
            Signal(
                "Q1",
                "Very short description",
                weights.get("quality", "Q1_short_description"),
                f"{inputs.description_length} characters",
            )
        )
    if inputs.mass_locations >= MASS_POSTING_LOCATIONS:
        signals.append(
            Signal(
                "Q2",
                "Same job posted in many places",
                weights.get("quality", "Q2_mass_posting"),
                f"open in {inputs.mass_locations} locations",
            )
        )
    if inputs.is_staffing:
        signals.append(
            Signal(
                "S1",
                "Staffing agency",
                weights.get("staffing", "S1_staffing_agency"),
                "posted by a recruiter or agency",
            )
        )
    raw = weights.number("base") + sum(s.points for s in signals)
    score = min(max(_round(raw), 0), 100)
    capped = False
    if inputs.disclosure == NOT_CURRENT:
        cap = _round(weights.number("cap_not_current_vacancy"))
        capped = score > cap
        score = min(score, cap)
    return ScoreResult(score=score, raw=raw, signals=tuple(signals), capped=capped)
