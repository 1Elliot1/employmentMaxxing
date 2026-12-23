"""JSON API for applications (SPEC §6.13): list, create, read, update, delete, change status.

Same CSRF/Origin/Host rules as every other request (NFR-SEC-3/4)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.service import (
    ApplicationInput,
    TrackerConfig,
    change_status,
    create_application,
    delete_application,
    events_for,
    get_application,
    input_from_application,
    track_job,
    update_application,
)
from employmentmaxxing.tracker.views import load_views, parse_tracker_filters, select_views
from employmentmaxxing.web.deps import get_context

router = APIRouter(prefix="/api/applications")

ContextDep = Annotated[AppContext, Depends(get_context)]


class ApplicationBody(BaseModel):
    """Create (from `job_id`, or by hand) or update an application. Omitted fields are unchanged."""

    job_id: int | None = None
    status: str | None = None
    title: str | None = None
    company: str | None = None
    location: str | None = None
    url: str | None = None
    salary: str | None = None
    description: str | None = None
    applied_on: date | None = None
    method: str | None = None
    resume_version: str | None = None
    cover_letter: bool | None = None
    cover_letter_version: str | None = None
    referral_contact: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    salary_expectation: str | None = None
    next_action: str | None = None
    next_action_due: date | None = None
    notes: str | None = None
    tags: list[str] | None = None


class StatusBody(BaseModel):
    """POST /api/applications/{id}/status."""

    status: str
    note: str | None = None


def as_json(session: Session, app: Application) -> dict[str, Any]:
    """An application with its snapshot and history."""
    return {
        "id": app.id,
        "job_id": app.job_id,
        "status": app.status,
        "applied_at": app.applied_at.isoformat() if app.applied_at else None,
        "method": app.method,
        "resume_version": app.resume_version,
        "cover_letter": app.cover_letter,
        "cover_letter_version": app.cover_letter_version,
        "referral_contact": app.referral_contact,
        "contact_name": app.contact_name,
        "contact_email": app.contact_email,
        "salary_expectation": app.salary_expectation,
        "next_action": app.next_action,
        "next_action_due": app.next_action_due.isoformat() if app.next_action_due else None,
        "notes": app.notes,
        "tags": list(app.tags or []),
        "snapshot": app.snapshot,
        "created_at": app.created_at.isoformat(),
        "updated_at": app.updated_at.isoformat(),
        "events": [
            {"from": e.from_status, "to": e.to_status, "at": e.at.isoformat(), "note": e.note}
            for e in events_for(session, app.id)
        ],
    }


def _merged(base: ApplicationInput, body: ApplicationBody) -> ApplicationInput:
    for key, value in body.model_dump(exclude_unset=True, exclude={"job_id"}).items():
        if value is None and key in ("status", "notes", "tags", "cover_letter"):
            continue  # these always have a value; null means "leave as is"
        setattr(base, key, value)
    if body.cover_letter is False and "cover_letter_version" not in body.model_fields_set:
        base.cover_letter_version = None  # no cover letter was sent, so none has a name
    return base


def _problem(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


@router.get("")
def list_applications(request: Request, ctx: ContextDep) -> dict[str, Any]:
    """Applications, with the tracker's filters (`status`, `method`, `tag`, `q`, dates, `sort`)."""
    filters = parse_tracker_filters({k: request.query_params.getlist(k) for k in request.query_params})
    config = TrackerConfig.from_context(ctx)
    with ctx.session_factory() as session:
        views = select_views(load_views(session, ctx.clock.now(), config), filters, config)
        apps = [as_json(session, get_application(session, v.id)) for v in views]
    return {"total": len(apps), "applications": apps}


@router.post("", status_code=201, response_model=None)
def create(body: ApplicationBody, ctx: ContextDep) -> dict[str, Any] | JSONResponse:
    """Track a job (`job_id`, status saved or applied) or add an application by hand."""
    config = TrackerConfig.from_context(ctx)
    now = ctx.clock.now()
    with ctx.session_factory() as session, session.begin():
        try:
            if body.job_id is not None:
                app = track_job(session, body.job_id, body.status or "saved", now, config)
            else:
                app = create_application(session, _merged(ApplicationInput(), body), now, config)
        except NotFound:
            return _problem(404, "Not Found")
        except InvalidInput as exc:
            return _problem(400, str(exc))
        session.flush()
        return as_json(session, app)


@router.get("/{app_id}", response_model=None)
def read(app_id: int, ctx: ContextDep) -> dict[str, Any] | JSONResponse:
    """One application."""
    with ctx.session_factory() as session:
        try:
            return as_json(session, get_application(session, app_id))
        except NotFound:
            return _problem(404, "Not Found")


@router.patch("/{app_id}", response_model=None)
def update(app_id: int, body: ApplicationBody, ctx: ContextDep) -> dict[str, Any] | JSONResponse:
    """Change some fields (a status change writes its event)."""
    with ctx.session_factory() as session, session.begin():
        try:
            app = get_application(session, app_id)
            config = TrackerConfig.from_context(ctx)
            data = _merged(input_from_application(app, config), body)
            update_application(session, app, data, ctx.clock.now(), config)
        except NotFound:
            return _problem(404, "Not Found")
        except InvalidInput as exc:
            return _problem(400, str(exc))
        session.flush()
        return as_json(session, app)


@router.delete("/{app_id}", status_code=204, response_model=None)
def remove(app_id: int, ctx: ContextDep) -> Response:
    """Delete an application and its history."""
    with ctx.session_factory() as session, session.begin():
        try:
            delete_application(session, app_id)
        except NotFound:
            return _problem(404, "Not Found")
    return Response(status_code=204)


@router.post("/{app_id}/status", response_model=None)
def set_status(app_id: int, body: StatusBody, ctx: ContextDep) -> dict[str, Any] | JSONResponse:
    """Move to any status; writes exactly one event (none if it was already there)."""
    with ctx.session_factory() as session, session.begin():
        try:
            app = get_application(session, app_id)
            change_status(
                session, app, body.status, ctx.clock.now(), TrackerConfig.from_context(ctx), body.note
            )
        except NotFound:
            return _problem(404, "Not Found")
        except InvalidInput as exc:
            return _problem(400, str(exc))
        session.flush()
        return as_json(session, app)
