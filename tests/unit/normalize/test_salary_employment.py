"""Salary (AT-NORM-04) and employment type (AT-NORM-05)."""

from __future__ import annotations

import time

import pytest

from employmentmaxxing.domain import EmploymentType, SalaryOrigin, SalaryPeriod
from employmentmaxxing.normalize.employment import (
    from_description,
    from_keywords,
    from_structured,
    map_employment_type,
)
from employmentmaxxing.normalize.salary import annualize, parse_period, parse_salary_text
from employmentmaxxing.normalize.salary import from_structured as salary_from_structured
from employmentmaxxing.normalize.seniority import parse_years_required

Y, HR, MO = SalaryPeriod.YEAR, SalaryPeriod.HOUR, SalaryPeriod.MONTH

SALARY_CASES: list[tuple[str, tuple[float, float, str, SalaryPeriod, float, float] | None]] = [
    ("$60,000 \u2013 $75,000", (60000, 75000, "USD", Y, 60000, 75000)),
    ("$28-$32/hr", (28, 32, "USD", HR, 58240, 66560)),
    ("$90k", (90000, 90000, "USD", Y, 90000, 90000)),
    ("competitive salary", None),
    ("$60k-75k", (60000, 75000, "USD", Y, 60000, 75000)),
    ("$60-75k per year", (60000, 75000, "USD", Y, 60000, 75000)),
    ("USD 90,000", (90000, 90000, "USD", Y, 90000, 90000)),
    ("90,000 USD", (90000, 90000, "USD", Y, 90000, 90000)),
    ("80,000 - 95,000 USD", (80000, 95000, "USD", Y, 80000, 95000)),
    ("$28/hr", (28, 28, "USD", HR, 58240, 58240)),
    ("pay: $45 an hour", (45, 45, "USD", HR, 93600, 93600)),
    ("$5,000/month", (5000, 5000, "USD", MO, 60000, 60000)),
    ("£40,000 - £45,000", (40000, 45000, "GBP", Y, 40000, 45000)),
    ("Salary range $120,000 to $150,000 annually", (120000, 150000, "USD", Y, 120000, 150000)),
    ("$70K - $90K", (70000, 90000, "USD", Y, 70000, 90000)),
    ("$22.50/hour", (22.5, 22.5, "USD", HR, 46800, 46800)),
    ("$1,500 signing bonus then $70,000/yr", (70000, 70000, "USD", Y, 70000, 70000)),
    ("$75,000 - $60,000", (60000, 75000, "USD", Y, 60000, 75000)),
    ("$25-30 per hour USD", (25, 30, "USD", HR, 52000, 62400)),
    ("We raised $5 million", None),
    ("$25 gift card", None),
    ("401(k) match", None),
    ("$5,000 per year stipend", None),
    ("$8,000 bonus", None),
]


@pytest.mark.parametrize(("text", "expected"), SALARY_CASES)
def test_AT_NORM_04_salary_parsing(
    text: str, expected: tuple[float, float, str, SalaryPeriod, float, float] | None
) -> None:
    """AT-NORM-04: FR-405 salary parsing (>= 15 cases)."""
    info = parse_salary_text(text)
    if expected is None:
        assert info is None
        return
    assert info is not None
    assert (info.min, info.max, info.currency, info.period, info.annual_min, info.annual_max) == expected
    assert info.origin is SalaryOrigin.PARSED
    assert info.disclosed


def test_AT_NORM_04_case_count() -> None:
    assert len(SALARY_CASES) >= 15


def test_AT_NORM_04_structured_and_predicted() -> None:
    """Structured fields win; Adzuna predicted salaries are kept but are not "disclosed"."""
    structured = salary_from_structured(50000, 60000, "usd", "per-year-salary")
    assert structured is not None
    assert (structured.currency, structured.period, structured.origin) == ("USD", Y, SalaryOrigin.STRUCTURED)
    assert structured.disclosed
    hourly = salary_from_structured(30, 40, "USD", "1 HOUR")
    assert hourly is not None
    assert (hourly.annual_min, hourly.annual_max) == (62400, 83200)
    predicted = salary_from_structured(55000, 65000, None, None, predicted=True)
    assert predicted is not None
    assert predicted.origin is SalaryOrigin.PREDICTED
    assert not predicted.disclosed
    only_max = salary_from_structured(None, 80000, "USD", "YEAR")
    assert only_max is not None
    assert (only_max.min, only_max.max) == (80000, 80000)
    assert salary_from_structured(None, None, None, None) is None
    unknown_unit = salary_from_structured(5000, 6000, "USD", None)
    assert unknown_unit is not None
    assert unknown_unit.annual_min is None


@pytest.mark.parametrize(
    ("raw", "period"),
    [
        ("per-year-salary", Y),
        ("per-hour-wage", HR),
        ("per-month-salary", MO),
        ("1 YEAR", Y),
        ("HOUR", HR),
        ("weekly", SalaryPeriod.WEEK),
        ("daily", SalaryPeriod.DAY),
        ("annually", Y),
        (None, None),
        ("bananas", None),
    ],
)
def test_parse_period(raw: str | None, period: SalaryPeriod | None) -> None:
    assert parse_period(raw) is period


def test_annualize() -> None:
    assert annualize(100, SalaryPeriod.DAY) == 26000
    assert annualize(1000, SalaryPeriod.WEEK) == 52000
    assert annualize(None, Y) is None
    assert annualize(10, None) is None


EMPLOYMENT_CASES: list[tuple[str | None, str, str, EmploymentType]] = [
    ("Full-time", "", "", EmploymentType.FULL_TIME),
    ("FullTime", "", "", EmploymentType.FULL_TIME),
    ("FULL_TIME", "", "", EmploymentType.FULL_TIME),
    ("Permanent", "", "", EmploymentType.FULL_TIME),
    ("Part-time", "", "", EmploymentType.PART_TIME),
    ("PartTime", "", "", EmploymentType.PART_TIME),
    ("Contract", "", "", EmploymentType.CONTRACT),
    ("1099 Contract", "", "", EmploymentType.CONTRACT),
    ("Contract to Hire", "", "", EmploymentType.CONTRACT),
    ("Temporary", "", "", EmploymentType.TEMPORARY),
    ("Seasonal", "", "", EmploymentType.TEMPORARY),
    ("Intern", "", "", EmploymentType.INTERNSHIP),
    ("Freelance", "", "", EmploymentType.FREELANCE),
    ("Full Time - Permanent", "", "", EmploymentType.FULL_TIME),
    ("International", "", "", EmploymentType.UNKNOWN),
    (None, "Freelance Copywriter", "", EmploymentType.FREELANCE),
    (None, "Copywriter (Part-Time)", "", EmploymentType.PART_TIME),
    (None, "Content Writer - 1099", "", EmploymentType.CONTRACT),
    (None, "Marketing Intern", "", EmploymentType.INTERNSHIP),
    (None, "Copywriter", "This is a contract role for six months.", EmploymentType.CONTRACT),
    (None, "Copywriter", "This is a full-time position with benefits.", EmploymentType.FULL_TIME),
    (None, "Copywriter", "You'll handle contract management for vendors.", EmploymentType.UNKNOWN),
    (None, "Editor", "A part-time role, 20 hours a week.", EmploymentType.PART_TIME),
    (None, "Editor", "Temporary assignment covering leave.", EmploymentType.TEMPORARY),
    (None, "Writer", "", EmploymentType.UNKNOWN),
]

# P-144: what a description says about this role, not about others.
ABOUT_THE_ROLE = [
    ("This is a full-time role. You will mentor interns in our internship program.", "full_time"),
    ("Work with freelance testers on every release.", "unknown"),
    ("A previous internship is a plus.", "unknown"),
    ("Experience as an intern is a plus.", "unknown"),
    ("This role requires a prior internship.", "unknown"),
    ("We file 1099 forms for contractors.", "unknown"),
    ("W2 only, no C2C.", "unknown"),
    ("We are hiring a team of freelance writers and you will lead it.", "unknown"),
    ("We're looking for a freelance copywriter to join us.", "freelance"),
    ("We are seeking an experienced freelance editor.", "freelance"),
    ("This is a freelance role.", "freelance"),
    ("A freelance gig, 10 hours a week.", "freelance"),
    ("This is a paid, remote internship for students.", "internship"),
    ("This summer internship runs for 12 weeks.", "internship"),
    ("As a marketing intern, you will write.", "internship"),
    ("You will be engaged as a 1099 contractor.", "contract"),
    ("1099 contract position.", "contract"),
    ("This is a full-time contract role for 12 months.", "contract"),
    ("This is a full-time, temporary position.", "temporary"),
    ("This is a 6-month contract role that may convert to a full-time position.", "contract"),
    ("A part-time role with the possibility of a full-time position.", "part_time"),
    ("This is not a full-time position. It is a part-time role.", "part_time"),
    ("Reporting to the team lead, this is a full-time position.", "full_time"),
    ("A conversion copywriter in a full-time role.", "full_time"),
    ("Employment type: Full-time\nYou will manage freelance writers.", "full_time"),
    ("Job Type: Contract", "contract"),
    ("Position type - Internship", "internship"),
]


@pytest.mark.parametrize(("description", "expected"), ABOUT_THE_ROLE)
def test_AT_NORM_05_only_wording_about_this_role_counts(description: str, expected: str) -> None:
    """AT-NORM-05 / P-144: mentioning interns or freelancers doesn't make the job one of theirs."""
    assert map_employment_type(None, "Security Engineer", description).value == expected
    assert map_employment_type("Part-time", "Security Engineer", description) is EmploymentType.PART_TIME


def test_a_long_description_is_read_quickly() -> None:
    """P-144 / P-145: no wording makes the patterns try again from every place in the text."""
    started = time.perf_counter()
    for words in ("this is a ", "looking for a ", "job type: ", "full time ", "18 years of age ", "9"):
        text = words * (200_000 // len(words))
        map_employment_type(None, "Writer", text)
        parse_years_required(text)
    assert time.perf_counter() - started < 10


@pytest.mark.parametrize(("structured", "title", "description", "expected"), EMPLOYMENT_CASES)
def test_AT_NORM_05_employment_type(
    structured: str | None, title: str, description: str, expected: EmploymentType
) -> None:
    """AT-NORM-05: structured mapping first, then keywords, including Freelance and 1099 contract."""
    assert map_employment_type(structured, title, description) is expected


def test_AT_NORM_05_case_count_and_helpers() -> None:
    assert len(EMPLOYMENT_CASES) >= 15
    assert from_structured(None) is EmploymentType.UNKNOWN
    assert from_keywords("seasonal help") is EmploymentType.TEMPORARY
    assert from_description("This is a full-time job.") is EmploymentType.FULL_TIME
