"""Insights (FR-1001..1004): AT-INS-01 on a hand-built tracker dataset.

The 14 sent applications (plus 2 only saved) and the expected numbers below were worked out by
hand; see the table in each test. A response is any move into screening, interviewing, offer,
accepted or rejected (or being added already in one of those statuses).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, ApplicationEvent, Job
from employmentmaxxing.insights import RateRow, age_bucket, compute_insights
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.app import create_app
from emx_testing import insert_job

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)  # a Wednesday; this week starts Monday Dec 7
THIS_WEEK = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
LAST_WEEK = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
THREE_WEEKS_AGO = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)

# n, source, method, score, posting age (days, hours) when applied, applied at, path after applying
# (each step: status, days after applying).  None for the path start means "added already there".
DATASET: list[tuple[int, str | None, str | None, int | None, tuple[int, int] | None, datetime, list[Any]]] = [
    (1, "greenhouse", "company_site", 80, (2, 5), THIS_WEEK, [("screening", 3)]),
    (2, "greenhouse", "company_site", 78, (3, 23), THIS_WEEK, [("rejected", 10)]),
    (3, "greenhouse", "referral", 90, (1, 0), THIS_WEEK, [("screening", 2), ("interviewing", 6)]),
    (4, "greenhouse", "company_site", 76, (3, 0), THIS_WEEK, []),
    (5, "greenhouse", "company_site", 75, (6, 0), THIS_WEEK, [("ghosted", 22)]),
    (6, "greenhouse", "linkedin", 58, (10, 0), LAST_WEEK, [("rejected", 5)]),
    (7, "adzuna", "linkedin", 35, (20, 0), LAST_WEEK, []),
    (8, "adzuna", "linkedin", 30, (40, 0), LAST_WEEK, []),
    (9, "adzuna", "email", 56, (0, 3), LAST_WEEK, [("screening", 4)]),
    (10, "remotive", "company_site", None, None, LAST_WEEK, []),
    (11, "remotive", "company_site", 20, (31, 0), THREE_WEEKS_AGO, [("ghosted", 21)]),
    (12, "remotive", None, 45, (8, 0), THREE_WEEKS_AGO, [("screening", 7)]),
    (13, None, "referral", None, None, THREE_WEEKS_AGO, "interviewing"),
    (14, "adzuna", "linkedin", 65, (30, 0), THREE_WEEKS_AGO, [("withdrawn", 3)]),
]


def _seed(session: Session) -> None:
    for _n, source, method, score, age, applied_at, path in DATASET:
        posted = applied_at - timedelta(days=age[0], hours=age[1]) if age else None
        snapshot = {
            "title": "Writer",
            "company": "Acme",
            "discovery_source": source,
            "score_at_apply": score,
            "best_posted_at_at_apply": posted.isoformat() if posted else None,
        }
        status = path if isinstance(path, str) else (path[-1][0] if path else "applied")
        app = Application(
            status=status,
            applied_at=applied_at,
            method=method,
            snapshot=snapshot,
            created_at=applied_at,
            updated_at=applied_at,
        )
        session.add(app)
        session.flush()
        if isinstance(path, str):
            session.add(
                ApplicationEvent(application_id=app.id, from_status=None, to_status=path, at=applied_at)
            )
            continue
        session.add(
            ApplicationEvent(application_id=app.id, from_status=None, to_status="applied", at=applied_at)
        )
        previous = "applied"
        for step, days in path:
            at = applied_at + timedelta(days=days)
            session.add(ApplicationEvent(application_id=app.id, from_status=previous, to_status=step, at=at))
            previous = step
    for _ in range(2):  # saved only: not in any rate
        session.add(Application(status="saved", snapshot={"title": "Later"}, created_at=NOW, updated_at=NOW))
        session.flush()
    session.commit()


def _rows(rows: list[RateRow]) -> dict[str, tuple[int, int, bool]]:
    return {r.key: (r.n, r.responses, r.low) for r in rows}


def test_AT_INS_01_response_rates_match_hand_computed_values(ctx: AppContext) -> None:
    """AT-INS-01: response rates by source, method, score bucket and posting-age bucket equal the
    hand-computed values; cells with n < 5 are marked low."""
    with ctx.session_factory() as session:
        _seed(session)
        insights = compute_insights(session, NOW, UTC)
    assert (insights.total, insights.sent, insights.responses) == (16, 14, 7)
    assert insights.overall.percent == "50%"
    # source: greenhouse 1-6 (resp 1,2,3,6); adzuna 7,8,9,14 (resp 9); remotive 10-12 (resp 12); by hand 13
    assert _rows(insights.by_source) == {
        "greenhouse": (6, 4, False),
        "adzuna": (4, 1, True),
        "remotive": (3, 1, True),
        "_unknown": (1, 1, True),
    }
    assert [r.label for r in insights.by_source] == ["Greenhouse", "Adzuna", "Remotive", "Added by hand"]
    assert insights.by_source[0].percent == "67%"
    # method: company_site 1,2,4,5,10,11 (resp 1,2); linkedin 6,7,8,14 (resp 6); referral 3,13;
    # email 9; not recorded 12
    assert _rows(insights.by_method) == {
        "company_site": (6, 2, False),
        "linkedin": (4, 1, True),
        "referral": (2, 2, True),
        "email": (1, 1, True),
        "_unknown": (1, 1, True),
    }
    # score at apply: strong 1-5 (75 counts as strong; resp 1,2,3); good 6,9,14; caution 7 (35), 12;
    # ghost 8, 11; no score 10, 13
    assert _rows(insights.by_bucket) == {
        "strong": (5, 3, False),
        "good": (3, 2, True),
        "caution": (2, 1, True),
        "ghost": (2, 0, True),
        "_unknown": (2, 1, True),
    }
    assert [r.key for r in insights.by_bucket] == ["strong", "good", "caution", "ghost", "_unknown"]
    assert insights.by_bucket[0].percent == "60%"
    # posting age in whole days: 0-3 -> 1 (2d5h), 2 (3d23h), 3, 4 (3d), 9 (3h); 4-7 -> 5; 8-14 -> 6, 12;
    # 15-30 -> 7 (20d), 14 (30d); 31+ -> 8 (40d), 11 (31d); unknown -> 10, 13
    assert _rows(insights.by_age) == {
        "0-3": (5, 4, False),
        "4-7": (1, 0, True),
        "8-14": (2, 2, True),
        "15-30": (2, 0, True),
        "31+": (2, 0, True),
        "_unknown": (2, 1, True),
    }
    assert insights.by_age[0].percent == "80%"


def test_AT_INS_01_funnel_weekly_and_time_to_response(ctx: AppContext) -> None:
    """Funnel counts by status, applications per week (12 weeks), median days to first reply."""
    with ctx.session_factory() as session:
        _seed(session)
        insights = compute_insights(session, NOW, UTC)
    funnel = {row.status: (row.now, row.reached) for row in insights.funnel}
    assert funnel == {
        "saved": (2, 16),
        "applied": (4, 14),
        "screening": (3, 5),
        "interviewing": (2, 2),
        "offer": (0, 0),
        "accepted": (0, 0),
        "rejected": (2, None),
        "ghosted": (2, None),
        "withdrawn": (1, None),
    }
    assert len(insights.weekly) == 12
    assert insights.weekly[-1].start.isoformat() == "2026-12-07"
    assert insights.weekly[0].start.isoformat() == "2026-09-21"
    assert [w.count for w in insights.weekly] == [0, 0, 0, 0, 0, 0, 0, 0, 4, 0, 5, 5]
    assert insights.max_week == 5
    assert insights.weekly[-1].label == "Dec 7"
    # first replies (days after applying): greenhouse 3, 10, 2, 5 -> median 4; adzuna 4; remotive 7.
    # Application 13 was added already interviewing, so it has no measurable wait.
    assert [(r.key, r.n, r.median_days, r.low) for r in insights.time_to_response] == [
        ("greenhouse", 4, 4.0, True),
        ("adzuna", 1, 4.0, True),
        ("remotive", 1, 7.0, True),
    ]


def test_AT_INS_01_page_shows_n_and_greys_out_small_cells(ctx: AppContext) -> None:
    """The page shows n next to every rate and greys out (with words, not only colour) n < 5."""
    with ctx.session_factory() as session:
        _seed(session)
    with TestClient(create_app(ctx), base_url="http://127.0.0.1:8765") as client:
        html = client.get("/insights").text
    source_table = html.split('id="by-source-table"', 1)[1].split("</table>", 1)[0]
    greenhouse = re.search(r'<tr class="rate" data-key="greenhouse">(.*?)</tr>', source_table, re.S)
    assert greenhouse is not None
    assert "67%" in greenhouse.group(1) and "n=6" in greenhouse.group(1)
    assert "too few to judge" not in greenhouse.group(1)
    adzuna = re.search(r'<tr class="rate rate--low" data-key="adzuna">(.*?)</tr>', source_table, re.S)
    assert adzuna is not None
    assert "25%" in adzuna.group(1) and "n=4" in adzuna.group(1)
    assert "fewer than 5, too few to judge" in adzuna.group(1)
    assert html.count("n=") >= 4 + 5 + 5 + 6 + 3
    assert 'width="66.7"' in source_table  # the bar is an SVG attribute, not an inline style
    assert "<strong>14</strong> sent" in html and "(50%)" in html


def test_empty_insights_and_source_yield(ctx: AppContext) -> None:
    """With no applications the page explains itself; source yield counts the last 4 weeks."""
    with ctx.session_factory() as session:
        for days, source, confidence in [
            (2, "greenhouse", "exact"),
            (9, "greenhouse", "exact"),
            (40, "greenhouse", "exact"),
            (3, "remotive", "approx"),
        ]:
            insert_job(
                session, source=source, posted=NOW - timedelta(days=days), now=NOW, confidence=confidence
            )
        first = session.get(Job, 1)
        assert first is not None
        first.verified = True
        session.commit()
        insights = compute_insights(session, NOW, UTC)
    assert insights.total == 0 and insights.by_source == []
    rows = {(y.source, y.total, y.verified, y.exact) for y in insights.source_yield}
    assert rows == {("greenhouse", 2, 1, 2), ("remotive", 1, 0, 0)}
    greenhouse = insights.source_yield[0]
    assert (greenhouse.per_week, greenhouse.verified_share, greenhouse.exact_share) == (0.5, "50%", "100%")
    with TestClient(create_app(ctx), base_url="http://127.0.0.1:8765") as client:
        html = client.get("/insights").text
    assert "No applications yet" in html and "Source yield" in html


def test_age_buckets_edges() -> None:
    assert [age_bucket(d) for d in (0, 3, 4, 7, 8, 14, 15, 30, 31, 400, None)] == [
        "0-3",
        "0-3",
        "4-7",
        "4-7",
        "8-14",
        "8-14",
        "15-30",
        "15-30",
        "31+",
        "31+",
        "_unknown",
    ]
