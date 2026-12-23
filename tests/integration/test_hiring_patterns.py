"""How a company hires, read from the stored history and shown on two pages (ROADMAP item 5, D-115)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Company, Job
from employmentmaxxing.domain import NormalizedPosting, PostedConfidence
from employmentmaxxing.hiring_patterns import OpenTime, company_patterns, job_lines
from employmentmaxxing.ingest.liveness import record_board_fetch
from employmentmaxxing.ingest.store import Ingestor
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext

NEW_YORK = ZoneInfo("America/New_York")
START = datetime(2026, 7, 1, 13, 0, tzinfo=UTC)
STALE = timedelta(days=10)
TITLES = [f"{kind} {field}" for field in ("Engineer", "Analyst", "Writer") for kind in
          ("Security", "Data", "Sales", "Support", "Design", "Finance", "Legal", "Quality")]  # fmt: skip


@pytest.fixture
def session(ctx: AppContext) -> Iterator[Session]:
    with ctx.session_factory() as opened, opened.begin():
        yield opened


def _company(session: Session, name: str = "Acme", ats: str | None = "greenhouse") -> Company:
    company = Company(
        name=name, company_key=company_key(name), ats_type=ats, ats_slug=ats and name.lower(),
        ats_meta={}, watched=True, created_at=START,
    )  # fmt: skip
    session.add(company)
    session.flush()
    return company


def _posting(
    number: int | str,
    title: str,
    posted: datetime | None = None,
    *,
    source: str = "greenhouse",
    company: str = "Acme",
    place: str = "New York, NY",
    confidence: PostedConfidence = PostedConfidence.EXACT,
) -> NormalizedPosting:
    return NormalizedPosting(
        source=source,
        source_job_id=f"{company}-{number}",
        title=title,
        company_name=company,
        url=f"https://example.com/{source}/{company}/{number}",
        locations_raw=(place,),
        posted_claim_at=posted,
        posted_confidence=confidence if posted else None,
        description_html=f"<p>The {title} role, number {number}.</p>",
    )


def _read(session: Session, company: Company, day: int, listed: list[NormalizedPosting]) -> None:
    """One whole read of the company's board, `day` days after the first."""
    now = START + timedelta(days=day)
    Ingestor(session, now).ingest("greenhouse", company, listed, complete=True)
    record_board_fetch(
        session, source="greenhouse", company=company, seen_ids={p.source_job_id for p in listed},
        now=now, complete=True, stale_after=STALE,
    )  # fmt: skip


def _board(session: Session, *, dates: str = "exact", days: int = 40) -> Company:
    """Read daily. Twelve jobs are there at the start and stay; they say when they were posted (90
    days ago), only "30+ days ago", or nothing. Then come ten more: five are taken down after 5, 10,
    15, 20 and 25 days."""
    company = _company(session)
    dated = dates != "none"
    age, sure = (31, PostedConfidence.LOWER_BOUND) if dates == "30+" else (90, PostedConfidence.EXACT)
    long_ago = START - timedelta(days=age) if dated else None
    old = [_posting(n, TITLES[n], long_ago, confidence=sure) for n in range(12)]
    came = START + timedelta(days=2)
    new = [(_posting(n + 12, TITLES[n + 12], came if dated else None), 5 * (n + 1)) for n in range(10)]
    if dates == "30+":  # one that turns up with the new ones, but is just as vague about its age
        new.append((_posting(22, TITLES[22], came - timedelta(days=31), confidence=sure), 99))
    for day in range(days + 1):
        listed = [p for p, stays in new if day >= 2 and (stays > 25 or day < 2 + stays)]
        _read(session, company, day, [*old, *listed])
    return company


@pytest.mark.parametrize(("dates", "counted"), [("exact", 22), ("30+", 10), ("none", 10)])
def test_how_long_jobs_stay_open(session: Session, dates: str, counted: int) -> None:
    """With dates, the old jobs count from the age they were first seen at. Without, nobody knows
    how old they are, so they don't count; the ones that came later do."""
    company = _board(session, dates=dates)
    found = company_patterns(session, [company.id])[company.id].open_time
    assert found is not None
    assert not found.longer and 24 <= found.days <= 26
    assert found.jobs == counted


def test_one_read_of_a_board_says_nothing(session: Session) -> None:
    company = _company(session)
    _read(session, company, 0, [_posting(n, t, START - timedelta(days=9 * n)) for n, t in enumerate(TITLES)])
    assert company_patterns(session, [company.id]) == {}


def test_only_the_companys_own_board_shows_when_jobs_close(session: Session) -> None:
    """On other sources a job can vanish because the list is short."""
    company = _board(session)
    for number in range(30):
        elsewhere = _posting(f"r{number}", f"{TITLES[number % 24]} {number}", START, source="remotive")
        Ingestor(session, START).ingest("remotive", None, [elsewhere])
    found = company_patterns(session, [company.id])[company.id].open_time
    assert found is not None and found.jobs == 22


def _job(session: Session, title: str) -> Job:
    return session.scalars(select(Job).where(Job.title == title).order_by(Job.id)).first()  # type: ignore[return-value]


def test_a_title_posted_every_month(session: Session) -> None:
    """Two places on one day are one time, and another title doesn't count."""
    company = _company(session)
    for month in range(4):
        day = 30 * month
        when = START + timedelta(days=day)
        _read(session, company, day, [
            _posting(f"{month}a", "Security Engineer", when, place="Austin, TX"),
            _posting(f"{month}b", "Security Engineer", when, place="Denver, CO"),
            _posting("x", "Data Analyst", START),
        ])  # fmt: skip
    lines = job_lines(session, _job(session, "Security Engineer"), NEW_YORK)
    assert lines[0] == "Posts this role about monthly (4 times since July 2026)."
    assert not any(
        "Posts this role" in x for x in job_lines(session, _job(session, "Data Analyst"), NEW_YORK)
    )


def test_two_times_are_no_rhythm(session: Session) -> None:
    company = _company(session)
    for day in (0, 30):
        when = START + timedelta(days=day)
        _read(session, company, day, [_posting(day, "Security Engineer", when)])
    _hacker_news(session, "Globex", 4)  # another company's habit
    assert job_lines(session, _job(session, "Security Engineer"), NEW_YORK) == []


def _hacker_news(session: Session, company: str, months: int) -> Job:
    for month in range(months):
        when = datetime(2026, 7 + month, 1, 16, 0, tzinfo=UTC)
        post = _posting(month, "Security Engineer", when, source="hackernews", company=company)
        Ingestor(session, when + timedelta(hours=3)).ingest("hackernews", None, [post])
    return _job(session, "Security Engineer")


def test_posts_in_every_monthly_thread(session: Session) -> None:
    job = _hacker_news(session, "Globex", 4)
    lines = job_lines(session, job, NEW_YORK)
    assert lines == [
        "Posts this role about monthly (4 times since July 2026).",
        "Posted in 4 monthly “Who is hiring?” threads on Hacker News.",
    ]


def test_the_board_and_hacker_news_are_not_added_up(session: Session) -> None:
    """One opening on the board and in two threads was posted twice, not three times."""
    company = _company(session)
    _read(session, company, 0, [_posting("a", "Security Engineer", START)])
    for day in (33, 64):
        when = START + timedelta(days=day)
        post = _posting(day, "Security Engineer", when, source="hackernews")
        Ingestor(session, when).ingest("hackernews", None, [post])
    assert job_lines(session, _job(session, "Security Engineer"), NEW_YORK) == []


def test_other_sites_repeating_an_opening_are_no_rhythm(session: Session) -> None:
    company = _company(session)
    opening = _posting(1, "Security Engineer", START)
    for day in range(0, 80, 8):
        _read(session, company, day, [opening])
        now = START + timedelta(days=day)
        ad = _posting(f"ad{day}", "Security Engineer", now, source="adzuna")
        Ingestor(session, now).ingest("adzuna", None, [ad])
    assert not any(
        "Posts this role" in x for x in job_lines(session, _job(session, "Security Engineer"), NEW_YORK)
    )


def test_hidden_employers_have_no_habits(session: Session) -> None:
    """ "Confidential" is many employers, not one that keeps posting."""
    assert job_lines(session, _hacker_news(session, "Confidential", 4), NEW_YORK) == []


@pytest.mark.parametrize(("again", "said"), [(1, False), (2, True)])
def test_often_lists_the_same_job_again(session: Session, again: int, said: bool) -> None:
    company = _company(session)
    jobs = [_posting(n, TITLES[n], START) for n in range(6)]
    _read(session, company, 0, jobs)
    for day in (3, 4):
        _read(session, company, day, jobs[again:])  # taken down: missing twice
    elsewhere = _posting("r", TITLES[9], START, source="remotive")
    Ingestor(session, START).ingest("remotive", None, [elsewhere])
    _job(session, TITLES[9]).repost_count = 3  # another site's habit, not the company's
    relisted = [_posting(f"{n}-new", TITLES[n], START + timedelta(days=9)) for n in range(again)]
    _read(session, company, 9, [*jobs[again:], *relisted])
    lines = [x for p in company_patterns(session, [company.id]).values() for x in p.lines()]
    assert lines == ([f"Often lists the same job again ({again} of 6 jobs)."] if said else [])


def test_both_pages_say_it(ctx: AppContext, client: TestClient) -> None:
    with ctx.session_factory() as session, session.begin():
        company = _board(session)
        quiet = _company(session, "Initech")
        _read(session, quiet, 0, [_posting(1, "Security Engineer", START, company="Initech")])
        ids = {j.company_name: j.id for j in session.scalars(select(Job).order_by(Job.id.desc()))}
        assert company_patterns(session, [company.id, quiet.id]).keys() == {company.id}
    sentence = "Jobs here usually close after about 4 weeks (based on 22 jobs)."
    assert OpenTime(25, False, 22).text() == sentence
    page = client.get(f"/jobs/{ids['Acme']}").text
    assert "How Acme hires:" in page and sentence in page
    assert "How Initech hires" not in client.get(f"/jobs/{ids['Initech']}").text
    for address in ("/companies", "/companies/list?tab=watched"):
        assert client.get(address).text.count(sentence) == 1
