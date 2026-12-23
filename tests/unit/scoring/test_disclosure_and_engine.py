"""AT-SCORE-02 disclosure detector, plus engine and weights edge rules (docs/SCORING.md §1-4)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

from employmentmaxxing.config import Paths
from employmentmaxxing.scoring.disclosure import FILL_BY, NONE, NOT_CURRENT, detect_disclosure, parse_date
from employmentmaxxing.scoring.engine import ScoreInputs, bucket, compute_score
from employmentmaxxing.scoring.weights import Weights, deep_merge, default_weights, load_weights

TODAY = date(2026, 12, 9)

POSITIVE = [
    ("This posting is not for a current vacancy.", NOT_CURRENT, None),
    ("THIS POSTING IS NOT FOR A CURRENT VACANCY, BUT THE EMPLOYER IS SEEKING RESUMES", NOT_CURRENT, None),
    ("This role is not for a\ncurrent\n   vacancy; we are building a bench.", NOT_CURRENT, None),
    ("There is no expectation that this role will be filled soon.", NOT_CURRENT, None),
    ("We may fill this later, but there is No Expectation of hiring now.", NOT_CURRENT, None),
    (
        "For a current vacancy. The employer intends to fill this position by January 31, 2027.",
        FILL_BY,
        date(2027, 1, 31),
    ),
    ("Current vacancy. We intend to fill this position by 01/15/2027.", FILL_BY, date(2027, 1, 15)),
    (
        "This is a CURRENT VACANCY.\nThe company intends to fill this position by\n2027-02-01.",
        FILL_BY,
        date(2027, 2, 1),
    ),
    (
        "This is a current vacancy that will be filled no sooner than March 3, 2027.",
        FILL_BY,
        date(2027, 3, 3),
    ),
    (
        "A current vacancy: filled no sooner than 2/1/2027, and the employer intends to fill this"
        " position by Feb. 20, 2027.",
        FILL_BY,
        date(2027, 2, 20),
    ),
    ("Current vacancy; intends to fill this role by 5th April 2027.", FILL_BY, date(2027, 4, 5)),
]

NEGATIVE = [
    "We are hiring for a current role on our brand team.",
    "Join our talent community for future opportunities.",
    "The employer intends to fill this position by January 31, 2027.",  # no "current vacancy"
    "This is a current vacancy.",  # no date
    "This is a current vacancy; we intend to fill this position by February 30, 2027.",  # not a date
    "Expect to fill in for teammates on vacation.",
    "We have no expectations of perfection; fill your days with good work.",
    "Vacancy rate is low in our current offices.",
    "Not for the faint of heart: a current vacancy in name only? No, a real job.",
    "",
]


@pytest.mark.parametrize(("text", "kind", "when"), POSITIVE)
def test_AT_SCORE_02_disclosure_positive(text: str, kind: str, when: date | None) -> None:
    """AT-SCORE-02: case, line breaks and three date formats are all handled."""
    found = detect_disclosure(text)
    assert (found.kind, found.fill_by_date) == (kind, when)
    assert found.evidence


@pytest.mark.parametrize("text", NEGATIVE)
def test_AT_SCORE_02_disclosure_negative(text: str) -> None:
    assert detect_disclosure(text).kind == NONE


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2027-01-31", date(2027, 1, 31)),
        ("1/31/27", date(2027, 1, 31)),
        ("01-31-2027", date(2027, 1, 31)),
        ("jan 31 2027", date(2027, 1, 31)),
        ("31st january 2027", date(2027, 1, 31)),
        ("sept. 2, 2027", date(2027, 9, 2)),
        ("13/31/2027", None),
        ("someday", None),
    ],
)
def test_parse_date(text: str, expected: date | None) -> None:
    assert parse_date(text) == expected


def inputs(**changes: object) -> ScoreInputs:
    base: dict[str, object] = {
        "age_days": 20,
        "posted_confidence": "exact",
        "today": TODAY,
        "description_length": 1000,
    }
    base.update(changes)
    return ScoreInputs(**base)  # type: ignore[arg-type]


DEFAULT = Weights(default_weights())


def test_freshness_bands_and_edges() -> None:
    """One freshness signal always fires; F4 is worth 0; a future date counts as age 0."""
    ages = {
        0: "F1",
        3: "F1",
        4: "F2",
        7: "F2",
        8: "F3",
        14: "F3",
        15: "F4",
        30: "F4",
        31: "F5",
        60: "F5",
        61: "F6",
        400: "F6",
    }
    for age, signal in ages.items():
        result = compute_score(inputs(age_days=age), DEFAULT)
        assert [s.signal_id for s in result.signals] == [signal], age
    assert compute_score(inputs(age_days=20), DEFAULT).score == 50
    assert compute_score(inputs(age_days=-2), DEFAULT).signal_ids == {"F1"}
    lower = compute_score(inputs(age_days=2, posted_confidence="lower_bound"), DEFAULT)
    assert lower.score == 55  # capped like approx


def test_quality_staffing_and_clamping() -> None:
    result = compute_score(inputs(mass_locations=15, is_staffing=True, description_length=10), DEFAULT)
    assert result.signal_ids == {"F4", "Q1", "Q2", "S1"} and result.score == 40
    assert compute_score(
        inputs(description_length=10, provides_full_description=False), DEFAULT
    ).signal_ids == {"F4"}
    heavy = Weights(deep_merge(default_weights(), {"staffing": {"S1_staffing_agency": -80}}))
    assert compute_score(inputs(is_staffing=True), heavy).score == 0
    boosted = Weights(deep_merge(default_weights(), {"base": 95, "freshness": {"F4_age_15_30": 12.5}}))
    best = compute_score(inputs(), boosted)
    assert best.score == 100 and best.raw == 107.5
    half = Weights(deep_merge(default_weights(), {"freshness": {"F4_age_15_30": 0.5}}))
    assert compute_score(inputs(), half).score == 51  # rounds half away from zero, once
    negative = Weights(deep_merge(default_weights(), {"base": -10, "freshness": {"F4_age_15_30": -0.5}}))
    assert compute_score(inputs(), negative).score == 0 and compute_score(inputs(), negative).raw == -10.5


def test_reposts_cap_and_verified_beats_contradicted() -> None:
    once = compute_score(inputs(repost_count=1), DEFAULT)
    assert {s.signal_id: s.points for s in once.signals}["R1"] == -8
    many = compute_score(inputs(repost_count=9), DEFAULT)
    assert {s.signal_id: s.points for s in many.signals}["R1"] == -16
    both = compute_score(inputs(verified=True, contradicted=True), DEFAULT)
    assert both.signal_ids == {"F4", "V1"}
    past = compute_score(inputs(disclosure=FILL_BY, fill_by_date=date(2026, 12, 1)), DEFAULT)
    assert "T2" not in past.signal_ids


def test_not_current_vacancy_cap() -> None:
    result = compute_score(
        inputs(age_days=1, verified=True, salary_origin="parsed", disclosure=NOT_CURRENT), DEFAULT
    )
    assert result.score == 15 and result.capped and result.raw == 63


def test_evergreen_whitespace_and_case() -> None:
    result = compute_score(inputs(text="Join our\n  TALENT   Network today"), DEFAULT)
    assert "T4" in result.signal_ids
    assert {s.signal_id: s.evidence for s in result.signals}["T4"] == 'mentions "talent network"'


@pytest.mark.parametrize(
    "text",
    [
        "Join our talented team.",
        "Brings general application security knowledge.",
        "You will plan evergreen content and publish evergreen posts.",
        "Join our talent acquisition team as a recruiter.",
        "You will answer evergreen requests from sales.",
        "Application Security Engineer\nGeneral application development skills.",
        "General Application Developer\nBuild our tools.",
    ],
)
def test_ordinary_wording_is_not_talent_pool_wording(text: str) -> None:
    """P-150: phrases matched inside words and sentences, and cost real jobs 15 points."""
    assert "T4" not in compute_score(inputs(text=text), DEFAULT).signal_ids


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        ("Editor\nThis is an evergreen requisition.", "evergreen requisition"),
        ("Editor\nWe keep evergreen roles open all year.", "evergreen role"),
        ("Editor\nWe add every CV to our talent-pool.", "talent pool"),
        ("Editor\nNot a match? Submit a general application.", "submit a general application"),
        ("General Application\nTell us about yourself.", "general application"),
        ("General Application - Marketing\nTell us about yourself.", "general application"),
        ("Acme: Spontaneous application (all teams)\nHello.", "spontaneous application"),
        ("Copywriter (Evergreen)\nHello.", "evergreen"),
    ],
)
def test_talent_pool_postings_are_still_found(text: str, phrase: str) -> None:
    result = compute_score(inputs(text=text), DEFAULT)
    assert {s.signal_id: s.evidence for s in result.signals}["T4"] == f'mentions "{phrase}"'


def test_scoring_doc_lists_the_same_weights() -> None:
    """docs/SCORING.md shows the defaults; the two must not drift apart."""
    doc = (Path(__file__).parents[3] / "docs" / "SCORING.md").read_text(encoding="utf-8")
    listed = yaml.safe_load(doc.split("```yaml", 1)[1].split("```", 1)[0])
    assert listed == default_weights()


def test_buckets() -> None:
    assert [bucket(s).label for s in (100, 75, 74, 55, 54, 35, 34, 0)] == [
        "Strong",
        "Strong",
        "Good",
        "Good",
        "Caution",
        "Caution",
        "Likely stale/ghost",
        "Likely stale/ghost",
    ]


def test_weights_overrides(tmp_path: Path) -> None:
    """Overrides deep-merge; problems fall back to the defaults with a message."""
    paths = Paths(tmp_path)
    assert load_weights(paths).data == default_weights() and load_weights(paths).error is None
    override = paths.data_dir / "scoring.yaml"
    override.write_text("freshness:\n  F1_age_0_3: 25\nevergreen_phrases: [bench role]\n", encoding="utf-8")
    weights = load_weights(paths)
    assert weights.get("freshness", "F1_age_0_3") == 25 and weights.get("freshness", "F2_age_4_7") == 10
    assert weights.evergreen_phrases == ("bench role",) and weights.error is None
    for bad, message in [
        ("freshness: [1, 2]\n", "must be a mapping of weights"),
        ("freshness:\n  F9: 3\n", "unknown weight freshness.F9"),
        ("freshness:\n  F1_age_0_3: lots\n", "must be a number"),
        ("base: yes\n", "base must be a number"),
        ("evergreen_phrases: talent\n", "evergreen_phrases must be a list"),
        ("evergreen_titles: [1]\n", "evergreen_titles must be a list"),
        ("colour: blue\n", "unknown setting"),
        ("- just a list\n", "must be a mapping"),
        ("freshness: {F1_age_0_3: [\n", "not valid YAML"),
    ]:
        override.write_text(bad, encoding="utf-8")
        broken = load_weights(paths)
        assert broken.data == default_weights() and broken.error is not None and message in broken.error, bad
    override.write_text("", encoding="utf-8")
    assert load_weights(paths).error is None
