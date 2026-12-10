"""JSON API (SPEC §6.13): jobs search, job detail and job state. Same CSRF/Host rules as the UI."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from employmentmaxxing.errors import NotFound
from employmentmaxxing.jobs import load_detail, set_state
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.search.filters import parse_filters
from employmentmaxxing.search.service import run_search
from employmentmaxxing.sources_meta import source_info
from employmentmaxxing.web.cards import build_card
from employmentmaxxing.web.deps import get_context
from employmentmaxxing.web.routes.search import blocklist, timezone_for

router = APIRouter(prefix="/api")

ContextDep = Annotated[AppContext, Depends(get_context)]


class StateChange(BaseModel):
    """Body of POST /api/jobs/{id}/state."""

    state: str
    reason: str | None = None


@router.get("/jobs")
def api_jobs(request: Request, ctx: ContextDep) -> dict[str, Any]:
    """Search with the FR-602 parameters."""
    filters = parse_filters({key: request.query_params.getlist(key) for key in request.query_params})
    now, tz = ctx.clock.now(), timezone_for(ctx)
    with ctx.session_factory() as session:
        result = run_search(
            session, filters, now=now, tz=tz, profiles=load_profiles(ctx.paths), blocklist=blocklist(ctx)
        )
        cards = [
            build_card(job, result.postings[job.id], result.states.get(job.id, "new"), now, tz).as_dict()
            for job in result.jobs
        ]
    return {
        "total": result.total,
        "page": filters.page,
        "page_size": filters.page_size,
        "pages": result.pages,
        "hint": result.hint,
        "notices": result.notices,
        "query": filters.query_string(),
        "results": cards,
    }


@router.get("/jobs/{job_id}", response_model=None)
def api_job(job_id: int, ctx: ContextDep) -> dict[str, Any] | JSONResponse:
    """One job with its postings and timeline."""
    with ctx.session_factory() as session:
        try:
            detail = load_detail(session, job_id)
        except NotFound:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        job = detail.job
        return {
            "id": job.id,
            "title": job.title,
            "company": job.company_name,
            "status": job.status,
            "best_posted_at": job.best_posted_at.isoformat(),
            "posted_confidence": job.posted_confidence,
            "posted_claims": job.posted_claims,
            "date_refreshed": job.date_refreshed,
            "verified": job.verified,
            "locations": job.locations,
            "remote_type": job.remote_type,
            "employment_type": job.employment_type,
            "seniority": job.seniority,
            "salary": {
                "min": job.salary_min,
                "max": job.salary_max,
                "currency": job.salary_currency,
                "period": job.salary_period,
                "annual_min": job.salary_annual_min,
                "annual_max": job.salary_annual_max,
                "origin": job.salary_origin,
            },
            "score": job.score,
            "score_breakdown": job.score_breakdown,
            "description_html": job.description_html,
            "apply_url": detail.apply_url,
            "state": detail.state,
            "postings": [
                {
                    "source": p.source,
                    "source_name": source_info(p.source).name,
                    "url": p.url,
                    "posted_claim_at": p.posted_claim_at.isoformat() if p.posted_claim_at else None,
                    "first_seen_at": p.first_seen_at.isoformat(),
                    "last_seen_at": p.last_seen_at.isoformat(),
                }
                for p in detail.postings
            ],
            "events": [{"kind": e.kind, "at": e.at.isoformat(), "detail": e.detail} for e in detail.events],
        }


@router.post("/jobs/{job_id}/state", response_model=None)
def api_job_state(job_id: int, change: StateChange, ctx: ContextDep) -> dict[str, Any] | JSONResponse:
    """Set seen / saved / dismissed (with an optional reason) or reset to new."""
    with ctx.session_factory() as session, session.begin():
        try:
            row = set_state(session, job_id, change.state, ctx.clock.now(), change.reason)
        except NotFound:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        return {"job_id": job_id, "state": row.state, "reason": row.dismissed_reason}
