"""Score jobs in the database (FR-505): gather each job's inputs, run the formula, store the result.

`rescore_jobs` is called after every refresh for the jobs it touched, nightly for every open job
(ages move buckets), and by `employmentmaxxing rescore`. Closed jobs keep their last score.
A change of 10 points or more writes a `score_changed` event (SCORING.md §4 rule 7).
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import REGISTRY, tier_of
from employmentmaxxing.db.models import Company, Job, JobEvent, Posting
from employmentmaxxing.scoring.disclosure import detect_disclosure
from employmentmaxxing.scoring.engine import ScoreInputs, ScoreResult, compute_score
from employmentmaxxing.scoring.weights import Weights
from employmentmaxxing.sources_meta import source_name

CONTRADICTION_WINDOW = timedelta(hours=48)
STALE_AFTER = timedelta(days=10)  # the default of the `stale_after_days` setting
SCORE_EVENT_DELTA = 10
CHUNK = 500
STEP = 100  # jobs per transaction when scoring in steps: well under a second each
_COMPANY_SITES = tuple(source_id for source_id in REGISTRY if tier_of(source_id) == 1)
COMPLETE_FETCH_KEY = "complete_fetch_at"


@dataclass
class RescoreStats:
    """What one rescore pass did."""

    scored: int = 0
    changed: int = 0
    events: int = 0


def age_days(best_posted_at: datetime, now: datetime) -> int:
    """Whole days since the best posting date (SCORING.md §1)."""
    return math.floor((now - best_posted_at) / timedelta(days=1))


def provides_full_description(source: str | None) -> bool:
    """Whether a source carries whole descriptions (unknown sources are assumed to)."""
    cls = REGISTRY.get(source or "")
    return cls.policy.provides_full_description if cls is not None else True


def _posted_evidence(job: Job, tz: tzinfo = UTC) -> str:
    claim = next(
        (
            c
            for c in job.posted_claims
            if datetime.fromisoformat(c["earliest_at"]) == job.best_posted_at
            or datetime.fromisoformat(c["at"]) == job.best_posted_at
        ),
        None,
    )
    day = job.best_posted_at.astimezone(tz).date().isoformat()  # the date the user sees
    if claim is None:
        return f"first seen {day}"
    return f"posted {day} ({claim['confidence'].replace('_', ' ')}) on {source_name(claim['source'])}"


def _salary_evidence(job: Job) -> str:
    low, high = job.salary_min, job.salary_max
    if low is None and high is None:
        return ""
    numbers = [f"{v:,.0f}" for v in (low, high) if v is not None]
    span = "-".join(dict.fromkeys(numbers))
    return (
        f"{span} {job.salary_currency or ''} per {job.salary_period or 'year'} ({job.salary_origin})".replace(
            "  ", " "
        )
    )


def _board_checks(session: Session, company_ids: Collection[int]) -> dict[int, tuple[datetime, str]]:
    """company id -> (last complete board fetch, board name), matching companies by company_key."""
    if not company_ids:
        return {}
    keys = dict(
        session.execute(select(Company.id, Company.company_key).where(Company.id.in_(company_ids))).all()
    )
    latest: dict[str, tuple[datetime, str]] = {}
    boards = session.scalars(
        select(Company).where(Company.ats_type.is_not(None), Company.company_key.in_(set(keys.values())))
    )
    for company in boards:
        stamp = (company.ats_meta or {}).get(COMPLETE_FETCH_KEY)
        if not stamp:
            continue
        when = datetime.fromisoformat(stamp)
        name = f"{source_name(company.ats_type or '')} board for {company.name}"
        if company.company_key not in latest or when > latest[company.company_key][0]:
            latest[company.company_key] = (when, name)
    return {cid: latest[key] for cid, key in keys.items() if key in latest}


def _mass_locations(session: Session) -> dict[tuple[int | None, str], int]:
    """(company, normalized title) -> distinct locations among open jobs, for the big ones only."""
    rows = session.execute(
        select(Job.company_id, Job.normalized_title, func.count(func.distinct(Job.primary_location_key)))
        .where(Job.status == "open")
        .group_by(Job.company_id, Job.normalized_title)
        .having(func.count(func.distinct(Job.primary_location_key)) >= 2)
    ).all()
    return {(company_id, title): count for company_id, title, count in rows}


def _titles_on_boards(session: Session) -> set[tuple[int | None, str]]:
    """(company, normalized title) of every job open on its employer's own site (P-151)."""
    rows = session.execute(
        select(Job.company_id, Job.normalized_title)
        .join(Posting, Posting.job_id == Job.id)
        .where(Job.status == "open", Posting.closed_at.is_(None), Posting.source.in_(_COMPANY_SITES))
        .distinct()
    )
    return {(company_id, title) for company_id, title in rows}


def on_company_site(posting: Posting, seen_since: datetime) -> bool:
    """FR-503: the posting shows its job is on the employer's own site: it comes from there, it isn't
    closed, and it has been seen since `seen_since` (P-060: a board nobody reads proves nothing)."""
    return tier_of(posting.source) == 1 and posting.closed_at is None and posting.last_seen_at >= seen_since


def job_inputs(
    job: Job,
    postings: list[Posting],
    now: datetime,
    board_check: tuple[datetime, str] | None = None,
    mass_locations: int = 1,
    tz: tzinfo = UTC,
    stale_after: timedelta = STALE_AFTER,
    title_on_board: bool = False,
) -> tuple[ScoreInputs, str]:
    """The formula's inputs for one job, plus the disclosure kind found in its text."""
    live_tier1 = [p for p in postings if on_company_site(p, now - stale_after)]
    contradicted = (
        not live_tier1
        and not title_on_board
        and not any(tier_of(p.source) == 1 for p in postings)
        and board_check is not None
        and now - board_check[0] <= CONTRADICTION_WINDOW
    )
    canonical = next(
        (p for p in postings if p.id == job.canonical_posting_id), postings[0] if postings else None
    )
    text = f"{job.title}\n{job.description_text}"
    disclosure = detect_disclosure(text)
    checked = ""
    if board_check is not None:
        hours = max(int((now - board_check[0]) / timedelta(hours=1)), 0)
        checked = f"{board_check[1]} checked {hours} h ago; this job isn't on it"
    inputs = ScoreInputs(
        age_days=age_days(job.best_posted_at, now),
        posted_confidence=job.posted_confidence,
        today=now.date(),
        posted_evidence=_posted_evidence(job, tz),
        verified=bool(live_tier1),
        verified_evidence=f"listed on {source_name(live_tier1[0].source)}" if live_tier1 else "",
        contradicted=contradicted,
        contradicted_evidence=checked,
        salary_origin=job.salary_origin,
        salary_evidence=_salary_evidence(job),
        disclosure=disclosure.kind,
        disclosure_evidence=f'says "{disclosure.evidence}"' if disclosure.evidence else "",
        fill_by_date=disclosure.fill_by_date,
        text=text,
        repost_count=job.repost_count,
        description_length=len(job.description_text or ""),
        provides_full_description=provides_full_description(canonical.source if canonical else None),
        mass_locations=mass_locations,
        is_staffing=job.is_staffing,
    )
    return inputs, disclosure.kind


def _chunks(ids: list[int], size: int) -> Iterator[list[int]]:
    for start in range(0, len(ids), size):
        yield ids[start : start + size]


def rescore_jobs(
    session: Session,
    now: datetime,
    weights: Weights,
    job_ids: Collection[int] | None = None,
    tz: tzinfo = UTC,
    stale_after: timedelta = STALE_AFTER,
    in_steps: bool = False,
) -> RescoreStats:
    """Score open and stale jobs (all, or just `job_ids`). The caller commits, unless `in_steps`: then
    every `STEP` jobs are saved as they're done, so a click that saves something never waits for
    thousands of jobs to be scored (P-172).

    Closed jobs keep their last score; one that was never scored gets scored once.
    """
    stats = RescoreStats()
    query = select(Job.id).where((Job.status != "closed") | Job.score.is_(None))
    if job_ids is not None:
        if not job_ids:
            return stats
        query = query.where(Job.id.in_(list(job_ids)))
    ids = list(session.scalars(query.order_by(Job.id)))
    mass = _mass_locations(session)
    on_boards = _titles_on_boards(session)
    for chunk in _chunks(ids, STEP if in_steps else CHUNK):
        jobs = list(session.scalars(select(Job).where(Job.id.in_(chunk))))
        postings: dict[int, list[Posting]] = defaultdict(list)
        for posting in session.scalars(select(Posting).where(Posting.job_id.in_(chunk)).order_by(Posting.id)):
            postings[posting.job_id].append(posting)
        checks = _board_checks(session, {j.company_id for j in jobs if j.company_id is not None})
        for job in jobs:
            board = checks.get(job.company_id) if job.company_id is not None else None
            opening = (job.company_id, job.normalized_title)
            inputs, kind = job_inputs(
                job,
                postings[job.id],
                now,
                board,
                mass.get(opening, 1),
                tz,
                stale_after,
                title_on_board=opening in on_boards,
            )
            result = compute_score(inputs, weights)
            stats.events += _store(session, job, inputs, kind, result, now)
            stats.scored += 1
        if in_steps:
            session.commit()
    stats.changed = stats.events
    return stats


def _store(
    session: Session, job: Job, inputs: ScoreInputs, kind: str, result: ScoreResult, now: datetime
) -> int:
    events = 0
    if inputs.contradicted and not job.contradicted:
        session.add(
            JobEvent(
                job_id=job.id, kind="contradicted", at=now, detail={"evidence": inputs.contradicted_evidence}
            )
        )
    job.contradicted = inputs.contradicted
    job.verified = inputs.verified
    job.disclosure = kind
    job.fill_by_date = inputs.fill_by_date
    old = job.score
    if old is not None and abs(result.score - old) >= SCORE_EVENT_DELTA:
        session.add(
            JobEvent(job_id=job.id, kind="score_changed", at=now, detail={"from": old, "to": result.score})
        )
        events += 1
    job.score = result.score
    job.score_breakdown = result.breakdown()
    return events
