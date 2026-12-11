"""Pay ranges by role and place (ROADMAP item 11): the numbers, the job-page hint and the pages."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient

from employmentmaxxing.domain import Location, RemoteType
from employmentmaxxing.pay import DASH, MIN_JOBS, PayRange, money, pay_hint, pay_ranges
from employmentmaxxing.profiles import RoleProfile
from employmentmaxxing.runtime import AppContext
from emx_testing import insert_job

COPY = RoleProfile(id="copy", name="Copywriter", title_any=("copywriter",), title_exclude=("intern",))
SEC = RoleProfile(id="sec", name="Security engineer", title_any=("security engineer",))
NYC = Location(city="Brooklyn", state="NY", country="US", remote_type=RemoteType.ONSITE)
CHICAGO = Location(city="Chicago", state="IL", country="US", remote_type=RemoteType.ONSITE)
REMOTE_US = Location(country="US", remote_type=RemoteType.REMOTE, remote_scope="us")
PROFILES_YAML = (
    "version: 1\nprofiles:\n"
    "  - id: copy\n    name: Copywriter\n    title_any: [copywriter]\n    title_exclude: [intern]\n"
)


def _job(
    ctx: AppContext,
    pay: tuple[float, float] | None,
    *,
    title: str = "Senior Copywriter",
    where: tuple[Location, ...] = (NYC,),
    origin: str = "parsed",
    currency: str = "USD",
    kind: str = "full_time",
    seen_days_ago: int = 3,
) -> Any:
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        job = insert_job(session, source="greenhouse", posted=now - timedelta(days=10), now=now, title=title)
        job.normalized_title = title.lower()
        job.locations = [loc.as_dict() for loc in where]
        job.employment_type = kind
        job.last_seen_at = now - timedelta(days=seen_days_ago)
        if pay is not None:
            job.salary_min, job.salary_max = pay
            job.salary_annual_min, job.salary_annual_max = pay
            job.salary_period, job.salary_currency, job.salary_origin = "year", currency, origin
        session.commit()
        return job.id


def _five_in_new_york(ctx: AppContext) -> None:
    for low in (60_000, 70_000, 80_000, 90_000, 100_000):
        _job(ctx, (low - 5_000, low + 5_000))  # midpoints 60k..100k


def test_ranges_by_role_and_place(ctx: AppContext) -> None:
    """Middle half and median per profile and metro, from at least MIN_JOBS jobs with stated pay."""
    _five_in_new_york(ctx)
    for low in (50_000, 55_000, 60_000, 65_000):  # Chicago: one short of a range
        _job(ctx, (low, low), where=(CHICAGO,))
    for pay in (120_000, 130_000, 140_000, 150_000, 160_000, 170_000):
        _job(ctx, (pay, pay), title="Security Engineer", where=(REMOTE_US,))
    # None of these count:
    _job(ctx, (300_000, 300_000), origin="predicted")  # an estimate
    _job(ctx, (300_000, 300_000), currency="EUR")
    _job(ctx, (300_000, 300_000), kind="part_time")
    _job(ctx, (300_000, 300_000), seen_days_ago=200)  # older than six months
    _job(ctx, (300_000, 300_000), title="Copywriting Intern")  # excluded by the profile
    _job(ctx, (300_000, 300_000), title="Account Manager")  # no profile
    _job(ctx, None)  # no pay
    with ctx.session_factory() as session:
        ranges = pay_ranges(session, (COPY, SEC), ctx.clock.now())
    assert ranges == [
        PayRange("copy", "Copywriter", "New York, NY", 5, 70_000, 80_000, 90_000),
        PayRange("sec", "Security engineer", "Remote (US)", 6, 132_500, 145_000, 157_500),
    ]
    assert ranges[0].text() == f"$70k{DASH}$90k" and money(80_000) == "$80k" and money(9_500) == "$9,500"
    assert MIN_JOBS == 5


def test_a_job_in_two_places_counts_in_each(ctx: AppContext) -> None:
    """A job listed in New York and remote counts once in each place, never twice in one."""
    for low in (60_000, 70_000, 80_000, 90_000):
        _job(ctx, (low, low))
    _job(ctx, (100_000, 100_000), where=(NYC, REMOTE_US, NYC))
    with ctx.session_factory() as session:
        ranges = pay_ranges(session, (COPY,), ctx.clock.now())
    assert [(r.place, r.count) for r in ranges] == [("New York, NY", 5)]


def test_pay_hint_on_a_job(ctx: AppContext) -> None:
    """Below, within or above the usual range; the usual range when the job states no pay; else nothing."""
    _five_in_new_york(ctx)
    low = _job(ctx, (50_000, 55_000))
    mid = _job(ctx, (75_000, 85_000))
    high = _job(ctx, (120_000, 140_000))
    unpaid = _job(ctx, None)
    elsewhere = _job(ctx, (50_000, 50_000), where=(CHICAGO,))
    other_role = _job(ctx, (50_000, 50_000), title="Account Manager")
    nowhere = _job(ctx, (50_000, 50_000), where=())
    from employmentmaxxing.db.models import Job

    with ctx.session_factory() as session:

        def hint(job_id: int) -> str | None:
            found = pay_hint(session, session.get_one(Job, job_id), (COPY,), ctx.clock.now())
            return found.text() if found else None

        # New York midpoints: 52.5k, 60k, 70k, 80k, 80k, 90k, 100k, 130k -> 67.5k to 92.5k.
        usual = f"$68k{DASH}$93k, the middle half of 8 jobs with pay"
        assert hint(low) == f"Pays below the usual range for Copywriter jobs in New York, NY ({usual})."
        assert hint(mid) == f"Pays within the usual range for Copywriter jobs in New York, NY ({usual})."
        assert hint(high) == f"Pays above the usual range for Copywriter jobs in New York, NY ({usual})."
        assert hint(unpaid) == f"Usual pay for Copywriter jobs in New York, NY: {usual}."
        assert hint(elsewhere) is None and hint(other_role) is None and hint(nowhere) is None


def test_insights_shows_pay_ranges(client: TestClient, ctx: AppContext) -> None:
    """The Insights page has the pay table even with no applications; too few jobs says so."""
    ctx.paths.role_profiles_path.write_text(PROFILES_YAML, encoding="utf-8")
    page = client.get("/insights").text
    assert 'id="pay-heading">Pay by role and place</h2>' in page
    assert "Not enough jobs with pay yet: each role and place needs at least 5." in page
    _five_in_new_york(ctx)
    page = client.get("/insights").text
    assert "No applications yet" in page  # the pay table doesn't need applications
    row = f"<td>New York, NY</td><td>$70k{DASH}$90k</td><td>$80k</td><td>5</td></tr>"
    assert f'<tr><th scope="row">Copywriter</th>{row}' in page


def test_job_page_shows_the_pay_hint(client: TestClient, ctx: AppContext) -> None:
    """A job page says how its pay compares and links to the table; no hint without a range."""
    ctx.paths.role_profiles_path.write_text(PROFILES_YAML, encoding="utf-8")
    lone = _job(ctx, (50_000, 50_000))
    assert 'class="pay-hint"' not in client.get(f"/jobs/{lone}").text
    _five_in_new_york(ctx)
    page = client.get(f"/jobs/{lone}").text
    assert '<p class="pay-hint">Pays below the usual range for Copywriter jobs in New York, NY' in page
    assert '<a href="/insights#pay-heading">All pay ranges</a>' in page
