"""Titles (AT-NORM-01) and seniority / years required (AT-NORM-02)."""

from __future__ import annotations

import pytest

from employmentmaxxing.domain import Seniority
from employmentmaxxing.normalize.seniority import infer_seniority, parse_years_required
from employmentmaxxing.normalize.titles import clean_title, has_term, normalize_title

TITLE_CASES = [
    ("Sr. Copywriter - Remote (US)", "senior copywriter"),
    ("Content Writer II [REQ-1234]", "content writer ii"),
    ("Security Engineer, Detection & Response", "security engineer detection and response"),
    ("Jr. Content Marketing Mgr", "junior content marketing manager"),
    ("Copywriter (NYC)", "copywriter"),
    ("UX Writer - New York, NY", "ux writer"),
    ("UX Writer - Denver, CO", "ux writer"),
    ("Marketing Manager | Remote", "marketing manager"),
    ("Senior Security Engineer (Remote - US)", "senior security engineer"),
    ("Content Strategist \u2013 Hybrid (Boston, MA)", "content strategist"),
    ("Brand Copywriter (Contract)", "brand copywriter"),
    ("Copywriter (Part-Time)", "copywriter"),
    ("Software Engineer (Backend)", "software engineer backend"),
    ("Req #45678 - Data Scientist", "data scientist"),
    ("Writer/Editor", "writer editor"),
    ("Head of Content & Brand", "head of content and brand"),
    ("SEO Content Writer (Remote, Anywhere)", "seo content writer"),
    ("Staff Security Engineer - Detection (R12345)", "staff security engineer detection"),
    ("Senior Copywriter, Remote, United States", "senior copywriter"),
    ("  Copy   Editor  ", "copy editor"),
    ("C++ Developer", "c++ developer"),
    ("Associate Copywriter \u2014 Brooklyn", "associate copywriter"),
    ("Remote - Content Writer", "content writer"),
    ("Communications Specialist, PR", "communications specialist pr"),
    ("Marketing Intern (Summer 2027)", "marketing intern"),
    ("Editor, Austin, Texas", "editor"),
    ("Snr Designer {JR-99}", "senior designer"),
]

# P-143: a part is dropped only when every word in it is a place, a work style or filler.
SPECIALISMS = [
    ("Software Engineer, Distributed Systems", "software engineer distributed systems"),
    ("Software Engineer, Global Payments", "software engineer global payments"),
    ("Software Engineer, Virtual Reality", "software engineer virtual reality"),
    ("Security Engineer, Hybrid Cloud", "security engineer hybrid cloud"),
    ("Security Engineer (Hybrid Cloud)", "security engineer hybrid cloud"),
    ("Hybrid Cloud - Security Engineer", "hybrid cloud security engineer"),
    ("Analyst - Remote Sensing", "analyst remote sensing"),
    ("Security Engineer (Remote, Cloud)", "security engineer cloud"),
    ("Account Executive, US West", "account executive us west"),
    ("Site Lead, On-Site Services | Chicago, IL", "site lead on site services"),
]
PLACES_AND_STYLES = [
    "Editor (Hybrid - Omaha, NE)",
    "Editor (Remote in Omaha, NE)",
    "Editor - Hybrid in Leeds",
    "Editor - 100% Remote",
    "Editor - Remote within the US",
    "Editor - Remote, US-based",
    "Editor (Remote; EST or PST)",
    "Editor - Hybrid 3 days a week",
    "Editor - Remote - Eastern Time Zone",
    "Editor (NYC or Remote)",
    "Editor (US/Canada)",
    "Editor (United States of America)",
    "Editor - Remote-first",
    "Editor - Work from home",
    "Editor, EMEA",
    "Editor, Global",
    "Global - Editor",
    "Editor (Hybrid)",
]


@pytest.mark.parametrize(("raw", "expected"), SPECIALISMS)
def test_AT_NORM_01_a_specialism_is_not_a_place(raw: str, expected: str) -> None:
    """AT-NORM-01 / P-143: "Distributed Systems" stays in the title, so a search for it finds the job."""
    assert normalize_title(raw) == expected
    assert normalize_title(expected) == expected


@pytest.mark.parametrize("raw", PLACES_AND_STYLES)
def test_AT_NORM_01_places_and_work_styles_still_go(raw: str) -> None:
    """AT-NORM-01 / P-143: and what the rule was for keeps working."""
    assert normalize_title(raw) == "editor"


def test_a_title_that_is_only_a_place_word_keeps_it() -> None:
    assert (normalize_title("Remote"), normalize_title("Global")) == ("remote", "global")
    assert has_term(normalize_title("Security Engineer, Hybrid Cloud"), "hybrid cloud")


@pytest.mark.parametrize(("raw", "expected"), TITLE_CASES)
def test_AT_NORM_01_titles(raw: str, expected: str) -> None:
    """AT-NORM-01: FR-401 title normalization (>= 15 table cases)."""
    assert normalize_title(raw) == expected


def test_AT_NORM_01_has_at_least_15_cases_and_is_idempotent() -> None:
    assert len(TITLE_CASES) >= 15
    for raw, _ in TITLE_CASES:
        once = normalize_title(raw)
        assert normalize_title(once) == once


def test_clean_title_keeps_casing() -> None:
    assert clean_title("Sr. Copywriter - Remote (US)") == "Sr. Copywriter"


@pytest.mark.parametrize(
    ("title", "term", "expected"),
    [
        ("senior copywriter", "senior", True),
        ("seniority analyst", "senior", False),
        ("misleading title writer", "lead", False),
        ("lead writer", "Lead", True),
        ("senior content writer", "content writer", True),
        ("senior copywriter", "Sr.", True),
        ("copywriter", "   ", False),
    ],
)
def test_has_term_is_whole_word(title: str, term: str, expected: bool) -> None:
    assert has_term(title, term) is expected


SENIORITY_CASES = [
    ("Associate Copywriter", Seniority.ENTRY),
    ("Copywriter", Seniority.MID),
    ("Senior Copywriter", Seniority.SENIOR),
    ("Head of Content", Seniority.LEAD_PLUS),
    ("Marketing Intern", Seniority.INTERN),
    ("Summer Internship - Content", Seniority.INTERN),
    ("Junior UX Writer", Seniority.ENTRY),
    ("Jr. Designer", Seniority.ENTRY),
    ("Marketing Coordinator", Seniority.ENTRY),
    ("Editorial Assistant", Seniority.ENTRY),
    ("Content Writer I", Seniority.ENTRY),
    ("Entry-Level Copywriter", Seniority.ENTRY),
    ("Content Writer II", Seniority.MID),
    ("Senior Engineer II", Seniority.SENIOR),
    ("Sr. Security Engineer", Seniority.SENIOR),
    ("Lead Writer", Seniority.LEAD_PLUS),
    ("Staff Security Engineer", Seniority.LEAD_PLUS),
    ("Principal Engineer", Seniority.LEAD_PLUS),
    ("VP, Marketing", Seniority.LEAD_PLUS),
    ("Director of Content", Seniority.LEAD_PLUS),
    ("Associate Director of Content", Seniority.LEAD_PLUS),
    ("Chief Marketing Officer", Seniority.LEAD_PLUS),
    ("Staff Writer", Seniority.MID),
    ("Lead Generation Specialist", Seniority.MID),
]


@pytest.mark.parametrize(("title", "expected"), SENIORITY_CASES)
def test_AT_NORM_02_seniority(title: str, expected: Seniority) -> None:
    """AT-NORM-02: seniority from the title (FR-402)."""
    assert infer_seniority(title) is expected


YEARS_CASES = [
    ("3+ years of experience", 3),
    ("two to four years", 2),
    ("two to four years of experience in content", 2),
    ("minimum of five years", 5),
    ("no mention of experience at all", None),
    ("five (5) years of professional experience", 5),
    ("2-4 years in a similar role; 5+ years preferred", 2),
    ("At least 1 year of agency work", 1),
    ("10+ yrs exp", 10),
    ("3 to 5 years experience writing B2B copy", 3),
    ("Fifteen or more years", 15),
    ("We are 20 years old", None),
    ("Founded 12 years ago", None),
    ("a 2-year contract", None),
    ("4 years working in SaaS marketing", 4),
    ("Requires 45+ years of experience", None),
    # P-145: an age, or how long the company has been around, isn't experience.
    ("You must be at least 18 years of age.", None),
    ("Must be 18+ years of age and have 2+ years of experience.", 2),
    ("Must be at least 21 years to apply.", None),
    ("Must be at least 18 years with 2 years of experience.", 2),
    ("Must be at least 18 years old.", None),
    ("Must be 18 years or older. 3+ years writing.", 3),
    ("With 25+ years in business, we lead the field.", None),
    ("With 10+ years in business, we want 4 years of experience.", 4),
    ("10+ years ago we began.", None),
    ("Over 12+ years of combined experience on the team.", None),
    ("Join a company with 10+ years of success.", None),
    ("5+ years of service desk experience", 5),
    ("20+ years serving customers.", None),
    ("20+ years of experience required.", 20),
    ("At least 15 years.", 15),
    ("Experience must be 5+ years.", 5),
    ("3+ years building web apps", 3),
    ("5+ years of experience, including 2+ years of leadership", 5),
]


@pytest.mark.parametrize(("text", "expected"), YEARS_CASES)
def test_AT_NORM_02_years_required(text: str, expected: int | None) -> None:
    """AT-NORM-02: years of experience from the description (FR-402)."""
    assert parse_years_required(text) == expected


def test_AT_NORM_02_has_at_least_15_cases_each() -> None:
    assert len(SENIORITY_CASES) >= 15
    assert len(YEARS_CASES) >= 15
