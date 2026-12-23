"""Sample tracker data for demo mode (FR-102: every tracker status is represented).

Applications are created through the real tracker service with the clock set back, so their
histories, follow-ups, snapshots and ghost suggestions behave like a real month of applying.
Better-scoring jobs get replies more often, so the sample Insights page has something to show.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, Job, UserJobState
from employmentmaxxing.saved_searches import create_saved
from employmentmaxxing.tracker.service import (
    TrackerConfig,
    change_status,
    complete_next_action,
    track_job,
)
from employmentmaxxing.tracker.statuses import METHODS, STATUSES

APPLIED = 40
# Where an application ends up, by score band: (path of statuses after "applied", weight).
PATHS = (
    ((), 30),
    (("ghosted",), 12),
    (("rejected",), 18),
    (("screening",), 8),
    (("screening", "rejected"), 10),
    (("screening", "interviewing"), 7),
    (("screening", "interviewing", "rejected"), 6),
    (("screening", "interviewing", "offer"), 3),
    (("screening", "interviewing", "offer", "accepted"), 2),
    (("withdrawn",), 4),
)
RESUMES = ("General", "Tech focus", None)
NOTES = (
    "Tailored the portfolio links for this one.",
    "Recruiter said they hire in **batches** every two weeks.",
    "Asked about the *salary band*: no answer yet.",
    "",
    "",
)


def _path(rng: random.Random, score: int | None) -> tuple[str, ...]:
    paths = [p for p, _w in PATHS]
    weights = [w for _p, w in PATHS]
    if score is not None and score >= 75:  # strong postings answer more often
        weights = [w * (3 if p and p[0] in ("screening", "rejected") else 1) for p, w in PATHS]
    elif score is not None and score < 35:
        weights = [w * (3 if not p or p[0] == "ghosted" else 1) for p, w in PATHS]
    return rng.choices(paths, weights=weights)[0]


def _apply(
    session: Session, rng: random.Random, job: Job, now: datetime, config: TrackerConfig
) -> Application | None:
    start = job.first_seen_at + timedelta(hours=rng.uniform(2, 120))
    if start >= now - timedelta(hours=1):
        return None
    app = track_job(session, job.id, "applied", start, config)
    app.method = rng.choices(list(METHODS), weights=[45, 15, 10, 8, 10, 7, 5])[0]
    app.cover_letter = rng.random() < 0.6
    app.resume_version = RESUMES[app.id % len(RESUMES)]
    app.notes = rng.choice(NOTES)
    at = start
    for status in _path(rng, job.score):
        at = at + timedelta(days=rng.uniform(2, 9))
        if at >= now:
            break
        complete_next_action(app, at)
        change_status(session, app, status, at, config)
    due = app.next_action_due
    if (
        app.status == "applied"
        and due is not None
        and due < (now - timedelta(days=2)).date()
        and rng.random() < 0.7
    ):
        complete_next_action(app, app.updated_at)  # most follow-ups were done on time
    return app


# The sample saved search's name (remove_demo finds it by this name and its creation time).
DEMO_SAVED_SEARCH = "Writing jobs, past 2 weeks"


def add_demo_applications(
    session: Session, now: datetime, config: TrackerConfig, seed: int, sample_ids: set[int]
) -> int:
    """Track the demo's saved jobs and add ~40 applications spread over the demo period (sample
    jobs only: real jobs already in the database are left alone)."""
    rng = random.Random(seed + 2)
    in_sample = UserJobState.job_id.in_(sample_ids)
    saved = list(session.scalars(select(UserJobState.job_id).where(UserJobState.state == "saved", in_sample)))
    for job_id in saved:
        track_job(session, job_id, "saved", now - timedelta(hours=rng.uniform(1, 200)), config)
    dismissed = set(
        session.scalars(select(UserJobState.job_id).where(UserJobState.state == "dismissed", in_sample))
    )
    pool = [
        j
        for j in session.scalars(select(Job).where(Job.id.in_(sample_ids)).order_by(Job.id))
        if j.id not in dismissed and j.id not in saved and j.first_seen_at < now - timedelta(days=2)
    ]
    created = [
        app
        for job in rng.sample(pool, min(APPLIED, len(pool)))
        if (app := _apply(session, rng, job, now, config))
    ]
    missing = [s for s in STATUSES if s != "saved" and not any(a.status == s for a in created)]
    spare = [a for a in created if a.status == "applied"]
    for app, status in zip(spare, missing, strict=False):  # make sure every status shows up
        change_status(session, app, status, max(app.updated_at, now - timedelta(days=1)), config)
    return len(saved) + len(created)


def add_demo_saved_search(session: Session, now: datetime) -> None:
    """One saved search, last opened two days ago, so the demo shows new counts and triage."""
    saved = create_saved(session, DEMO_SAVED_SEARCH, "q=writer OR copywriter OR editor", now)
    saved.created_at = saved.last_viewed_at = now - timedelta(days=2)
