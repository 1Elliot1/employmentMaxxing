"""AT-SCORE-01: the ten worked examples in docs/SCORING.md §5, built as real jobs and scored.

Each example asserts the exact score and the exact set of fired signal ids.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Company, Job, Posting
from employmentmaxxing.normalize.company import company_key
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scoring.engine import bucket
from employmentmaxxing.scoring.service import rescore_jobs
from employmentmaxxing.scoring.weights import Weights, default_weights

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
LONG = "We are hiring a writer to shape our brand voice across campaigns. " * 28  # ~1,800 characters


def day(text: str) -> datetime:
    """A date without a time means 00:00:00Z that day (SCORING.md §5)."""
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@dataclass
class Example:
    source: str
    posted: datetime
    confidence: str
    description: str = LONG
    salary_origin: str | None = None
    repost_count: int = 0
    board_fetched: datetime | None = None  # last complete fetch of the company's own board
    board_failed: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


EXAMPLES: dict[str, tuple[Example, int, set[str], str]] = {
    "E1": (
        Example("greenhouse", day("2026-12-07"), "exact", LONG + " Pay: $65,000\u2013$75,000.", "parsed"),
        93,
        {"F1", "V1", "T1"},
        "Strong",
    ),
    "E2": (
        Example("linkedin", day("2026-12-08"), "approx", board_fetched=NOW - timedelta(hours=3)),
        30,
        {"F1", "V2"},
        "Likely stale/ghost",
    ),
    "E3": (
        Example("workday", NOW - timedelta(days=31), "lower_bound", repost_count=1),
        52,
        {"F5", "V1", "R1"},
        "Caution",
    ),
    "E4": (
        Example(
            "adzuna",
            day("2026-12-04"),
            "approx",
            "Write blog posts and newsletters for a growing brand.",
            "predicted",
        ),
        55,
        {"F2"},
        "Good",
    ),
    "E5": (
        Example(
            "ashby",
            day("2026-12-06"),
            "exact",
            LONG + " THIS POSTING IS NOT FOR A CURRENT VACANCY, BUT THE EMPLOYER IS SEEKING RESUMES…",
            "structured",
        ),
        15,
        {"F1", "V1", "T1", "T3"},
        "Likely stale/ghost",
    ),
    "E6": (
        Example(
            "lever", day("2026-11-29"), "exact", LONG + " Not a fit right now? Join our talent community."
        ),
        60,
        {"F3", "V1", "T4"},
        "Good",
    ),
    "E7": (
        Example("usajobs", day("2026-12-07"), "exact", LONG, "structured"),
        93,
        {"F1", "V1", "T1"},
        "Strong",
    ),
    "E8": (Example("wwr", day("2026-10-01"), "approx", "w" * 350), 25, {"F6", "Q1"}, "Likely stale/ghost"),
    "E9": (
        Example(
            "greenhouse",
            day("2026-12-04"),
            "exact",
            LONG
            + " This is a current vacancy. The employer intends to fill this position by January 31, 2027.",
            "parsed",
            repost_count=3,
        ),
        77,
        {"F2", "V1", "T1", "T2", "R1"},
        "Strong",
    ),
    "E10": (
        Example(
            "linkedin", day("2026-12-08"), "approx", board_fetched=NOW - timedelta(days=3), board_failed=True
        ),
        55,
        {"F1"},
        "Good",
    ),
}


def build(session: Session, example: Example) -> Job:
    """A job, its company (and the company's board when the example has one) and one posting."""
    name = "Globex"
    company = Company(name=name, company_key=company_key(name), created_at=NOW - timedelta(days=90))
    session.add(company)
    if example.board_fetched is not None:
        board = Company(
            name=name,
            company_key=company_key(name),
            ats_type="greenhouse",
            ats_slug="globex",
            ats_meta={"complete_fetch_at": example.board_fetched.isoformat()},
            watched=True,
            last_checked_at=NOW - timedelta(hours=1) if example.board_failed else example.board_fetched,
            last_check_status="failed" if example.board_failed else "ok",
            created_at=NOW - timedelta(days=90),
        )
        session.add(board)
    session.flush()
    salary = {"salary_min": 65000.0, "salary_max": 75000.0, "salary_currency": "USD", "salary_period": "year"}
    job = Job(
        company_id=company.id,
        company_name=name,
        title="Copywriter",
        normalized_title="copywriter",
        best_posted_at=example.posted,
        posted_confidence=example.confidence,
        posted_claims=[],
        description_text=example.description,
        repost_count=example.repost_count,
        salary_origin=example.salary_origin,
        first_seen_at=min(example.posted, NOW - timedelta(hours=1)),
        last_seen_at=NOW,
        updated_at=NOW,
        status="open",
        **(salary if example.salary_origin else {}),
    )
    session.add(job)
    session.flush()
    posting = Posting(
        job_id=job.id,
        source=example.source,
        source_job_id=f"{example.source}-{job.id}",
        company_id=company.id,
        url=f"https://example.com/{example.source}/{job.id}",
        title=job.title,
        content_hash="x",
        first_seen_at=job.first_seen_at,
        last_seen_at=NOW,
    )
    session.add(posting)
    session.flush()
    job.canonical_posting_id = posting.id
    job.posted_claims = [
        {
            "posting_id": posting.id,
            "source": example.source,
            "at": example.posted.isoformat(),
            "earliest_at": example.posted.isoformat(),
            "confidence": example.confidence,
        }
    ]
    session.flush()
    return job


@pytest.mark.parametrize("name", sorted(EXAMPLES, key=lambda n: int(n[1:])))
def test_AT_SCORE_01_worked_examples(ctx: AppContext, name: str) -> None:
    """AT-SCORE-01: each worked example reproduces its score, fired signals and bucket exactly."""
    example, score, signals, label = EXAMPLES[name]
    with ctx.session_factory() as session:
        job = build(session, example)
        rescore_jobs(session, NOW, Weights(default_weights()), [job.id])
        fired = {line["signal_id"] for line in job.score_breakdown}
        assert (job.score, fired) == (score, signals), name
        assert bucket(job.score).label == label
        assert all(line["label"] for line in job.score_breakdown)


def test_examples_explain_themselves(ctx: AppContext) -> None:
    """The breakdown carries evidence: the date and source, the board check, the capped date."""
    with ctx.session_factory() as session:
        e1 = build(session, EXAMPLES["E1"][0])
        e2 = build(session, EXAMPLES["E2"][0])
        e9 = build(session, EXAMPLES["E9"][0])
        rescore_jobs(session, NOW, Weights(default_weights()), [e1.id, e2.id, e9.id])
        evidence = {line["signal_id"]: line["evidence"] for line in e1.score_breakdown}
        assert evidence["F1"] == "posted 2026-12-07 (exact) on Greenhouse"
        assert evidence["V1"] == "listed on Greenhouse"
        assert evidence["T1"].startswith("65,000-75,000 USD per year (parsed)")
        lines = {line["signal_id"]: line for line in e2.score_breakdown}
        assert lines["F1"]["points"] == 5 and "isn't exact" in lines["F1"]["evidence"]
        assert lines["V2"]["evidence"] == "Greenhouse board for Globex checked 3 h ago; this job isn't on it"
        assert e2.contradicted is True and e1.verified is True
        nine = {line["signal_id"]: line for line in e9.score_breakdown}
        assert nine["R1"]["points"] == -16 and nine["R1"]["evidence"] == "reposted 3 times"
        assert nine["T2"]["evidence"] == "intends to fill by 2027-01-31"
        assert e9.disclosure == "fill_by" and e9.fill_by_date is not None
        assert [line["signal_id"] for line in e1.score_breakdown] == ["V1", "F1", "T1"]  # biggest first
