"""Tracker pages: kanban/table, the application drawer, manual entry, and job → tracker actions
(FR-901..907)."""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from employmentmaxxing.contacts import REFERRALS, company_for_application, contacts_at
from employmentmaxxing.db.models import Application, Job
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.sources_meta import source_name
from employmentmaxxing.tracker.documents import library, sent_with
from employmentmaxxing.tracker.notes import render_notes
from employmentmaxxing.tracker.service import (
    ApplicationInput,
    TrackerConfig,
    change_status,
    complete_next_action,
    create_application,
    delete_application,
    events_for,
    get_application,
    input_from_application,
    input_from_form,
    track_job,
    update_application,
)
from employmentmaxxing.tracker.snapshots import empty_snapshot
from employmentmaxxing.tracker.statuses import KANBAN_COLUMNS, METHODS, STATUSES
from employmentmaxxing.tracker.views import (
    SORTS,
    TrackerFilters,
    accept_ghost,
    attention,
    build_board,
    load_views,
    parse_tracker_filters,
    select_views,
    snooze_ghost,
)
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.job_actions import actions_context
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]

# What the board can change while an application's details are open: its status, and the applied
# date and next step that go with it. The details form sends along what it showed ("was_...").
STEP_FIELDS = ("next_action", "next_action_due")
BOARD_FIELDS = ("status", "applied_on", *STEP_FIELDS)


def _filters_from(request: Request) -> TrackerFilters:
    """Filters from this request, or (for HTMX actions) from the page the user is looking at."""
    if request.method == "GET":
        return parse_tracker_filters({k: request.query_params.getlist(k) for k in request.query_params})
    current = request.headers.get("hx-current-url", "")
    if urlsplit(current).path == "/tracker":
        return parse_tracker_filters(parse_qs(urlsplit(current).query))
    return TrackerFilters()


def _body_context(ctx: AppContext, filters: TrackerFilters, moved: int | None = None) -> dict[str, Any]:
    config = TrackerConfig.from_context(ctx)
    now = ctx.clock.now()
    with ctx.session_factory() as session:
        views = load_views(session, now, config)
    chosen = select_views(views, filters, config)
    return {
        "active": "tracker",
        "filters": filters,
        "board": build_board(chosen),
        "rows": chosen,
        "attention": attention(views),
        "total": len(views),
        "shown": len(chosen),
        "statuses": STATUSES,
        "methods": METHODS,
        "sorts": SORTS,
        "columns": KANBAN_COLUMNS,
        "moved": moved,
        "today": config.today(now),
        "followup_days": config.followup_days,
        "source_name": source_name,
    }


def _render_body(
    request: Request, ctx: AppContext, templates: Jinja2Templates, moved: int | None = None
) -> Response:
    context = _body_context(ctx, _filters_from(request), moved)
    response = templates.TemplateResponse(request, "partials/tracker_body.html", context)
    response.headers["Vary"] = "HX-Request"
    return response


@router.get("/tracker", response_class=HTMLResponse)
def tracker_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Kanban or table, with the due/ghost strip and filters (FR-907)."""
    if wants_partial(request):
        return _render_body(request, ctx, templates)
    context = _body_context(ctx, _filters_from(request))
    response = templates.TemplateResponse(request, "pages/tracker.html", context)
    response.headers["Vary"] = "HX-Request"
    return response


def _after_action(request: Request, ctx: AppContext, templates: Jinja2Templates, app_id: int) -> Response:
    if not wants_partial(request):
        return RedirectResponse("/tracker", status_code=303)
    if request.headers.get("hx-target") == "application-detail":
        response = _render_detail(request, ctx, templates, app_id, saved="Saved.")
        response.headers["HX-Trigger"] = "tracker-changed"  # the board behind the drawer refreshes
        return response
    return _render_body(request, ctx, templates, moved=app_id)


@router.post("/tracker/{app_id:int}/status", response_class=HTMLResponse)
def move_application(
    app_id: int,
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    status: Annotated[str, Form()],
) -> Response:
    """Move a card (drag and drop, or the "Move to" menu). Writes one event (FR-901)."""
    config = TrackerConfig.from_context(ctx)
    with ctx.session_factory() as session, session.begin():
        try:
            change_status(session, get_application(session, app_id), status, ctx.clock.now(), config)
        except NotFound:
            return HTMLResponse("That application no longer exists.", status_code=404)
        except InvalidInput as exc:
            return HTMLResponse(str(exc), status_code=400)
    return _after_action(request, ctx, templates, app_id)


@router.post("/tracker/{app_id:int}/{action}", response_class=HTMLResponse)
def application_action(
    app_id: int, action: str, request: Request, ctx: ContextDep, templates: TemplatesDep
) -> Response:
    """Strip and drawer buttons: ghosted (accept the suggestion), later, done, delete."""
    config = TrackerConfig.from_context(ctx)
    now = ctx.clock.now()
    with ctx.session_factory() as session, session.begin():
        try:
            app = get_application(session, app_id)
            if action == "ghosted":
                accept_ghost(session, app, now, config)
            elif action == "later":
                snooze_ghost(app, now, config)
            elif action == "done":
                complete_next_action(app, now)
            elif action == "delete":
                delete_application(session, app_id)
            else:
                return HTMLResponse("Unknown action.", status_code=400)
        except NotFound:
            return HTMLResponse("That application no longer exists.", status_code=404)
    if action == "delete":
        if wants_partial(request):
            return Response(status_code=204, headers={"HX-Redirect": "/tracker"})
        return RedirectResponse("/tracker", status_code=303)
    return _after_action(request, ctx, templates, app_id)


def _detail_context(session: Session, ctx: AppContext, app: Application) -> dict[str, Any]:
    job = session.get(Job, app.job_id) if app.job_id is not None else None
    company = company_for_application(session, app)
    return {
        "active": "tracker",
        "app": app,
        "snap": empty_snapshot() | (app.snapshot or {}),
        "events": events_for(session, app.id),
        "job": job,
        "posting_closed": job is not None and job.status == "closed",
        "notes_html": render_notes(app.notes),
        "statuses": STATUSES,
        "methods": METHODS,
        "tz": ctx.timezone(),
        "source_name": source_name,
        "company": company,
        "contacts": contacts_at(session, company.id) if company is not None else [],
        "referrals": REFERRALS,
        "sent": sent_with(session, app),
        "shelves": library(session),
    }


def _render_detail(
    request: Request,
    ctx: AppContext,
    templates: Jinja2Templates,
    app_id: int,
    *,
    saved: str | None = None,
    error: InvalidInput | None = None,
    typed: dict[str, str] | None = None,
) -> Response:
    with ctx.session_factory() as session:
        try:
            app = get_application(session, app_id)
        except NotFound:
            return templates.TemplateResponse(
                request,
                "pages/error.html",
                {"status_code": 404, "message": "That application isn't in your tracker.", "details": None},
                status_code=404,
            )
        on_page = not wants_partial(request) or (
            urlsplit(request.headers.get("hx-current-url", "")).path == f"/tracker/{app_id}"
        )
        current = input_from_application(app, TrackerConfig.from_context(ctx))
        context = _detail_context(session, ctx, app) | {
            "saved": saved,
            "error": error,
            "form": current if typed is None else _keep_board_changes(_typed(typed), typed, current),
            "was": {name: getattr(current, name) for name in BOARD_FIELDS},
            "on_page": on_page,
        }
        template = "partials/application_detail.html" if wants_partial(request) else "pages/application.html"
        status = 400 if error is not None and not wants_partial(request) else 200
        return templates.TemplateResponse(request, template, context, status_code=status)


@router.get("/tracker/new", response_class=HTMLResponse)
def new_application_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Add an application by hand (FR-902)."""
    with ctx.session_factory() as session:
        shelves = library(session)
    context = {
        "active": "tracker",
        "statuses": STATUSES,
        "methods": METHODS,
        "shelves": shelves,
        "form": ApplicationInput(),
        "error": None,
    }
    return templates.TemplateResponse(request, "pages/application_new.html", context)


def _typed(values: dict[str, str]) -> ApplicationInput:
    """What was typed, to show the form again after an error (a date that didn't parse is dropped)."""
    try:
        return input_from_form(values)
    except InvalidInput:
        return input_from_form(
            {k: v for k, v in values.items() if k not in ("applied_on", "next_action_due")}
        )


def _same(a: object, b: object) -> bool:
    return " ".join(str(a or "").split()) == " ".join(str(b or "").split())


def _unaltered(values: dict[str, str], name: str) -> bool:
    """True if the user left a field as the form showed it (a form that doesn't say counts as altered)."""
    return f"was_{name}" in values and _same(values.get(name), values[f"was_{name}"])


def _keep_board_changes(
    data: ApplicationInput, values: dict[str, str], current: ApplicationInput
) -> ApplicationInput:
    """P-101: the details may have been open while the card was moved or its step marked done. A
    field the user didn't touch keeps today's value, not the one shown when the form was drawn."""
    for name in BOARD_FIELDS:
        if _unaltered(values, name):
            setattr(data, name, getattr(current, name))
    return data


def _finish_step(data: ApplicationInput, values: dict[str, str], current: ApplicationInput) -> None:
    """P-099: "Save and mark ... done" clears the step its button names. A new step typed in its
    place, or set from the board meanwhile, stays."""
    if all(
        _unaltered(values, name) and _same(getattr(current, name), values[f"was_{name}"])
        for name in STEP_FIELDS
    ):
        data.next_action = data.next_action_due = None


@router.post("/tracker/new", response_class=HTMLResponse)
async def create_manual(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Save a hand-entered application; a link that matches a known job is linked to it."""
    form = await request.form()
    values = {k: v for k, v in form.items() if isinstance(v, str)}
    try:
        data = input_from_form(values)
        with ctx.session_factory() as session, session.begin():
            app = create_application(session, data, ctx.clock.now(), TrackerConfig.from_context(ctx))
            app_id = app.id
    except InvalidInput as exc:
        with ctx.session_factory() as session:
            shelves = library(session)
        context = {
            "active": "tracker",
            "statuses": STATUSES,
            "methods": METHODS,
            "shelves": shelves,
            "form": _typed(values),
            "error": exc,
        }
        template = (
            "partials/application_form.html" if wants_partial(request) else "pages/application_new.html"
        )
        return templates.TemplateResponse(
            request, template, context, status_code=200 if wants_partial(request) else 400
        )
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": f"/tracker/{app_id}"})
    return RedirectResponse(f"/tracker/{app_id}", status_code=303)


@router.get("/tracker/{app_id:int}", response_class=HTMLResponse)
def application_page(app_id: int, request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """The application drawer: fields, history and the snapshot (FR-902, FR-906)."""
    return _render_detail(request, ctx, templates, app_id)


@router.post("/tracker/{app_id:int}", response_class=HTMLResponse)
async def save_application(
    app_id: int, request: Request, ctx: ContextDep, templates: TemplatesDep
) -> Response:
    """Save the drawer's edits (and, with its second button, mark the next step done). Tells the
    board to refresh when it is on screen."""
    form = await request.form()
    config = TrackerConfig.from_context(ctx)
    values = {k: v for k, v in form.items() if isinstance(v, str)}
    try:
        data = input_from_form(values)
        with ctx.session_factory() as session, session.begin():
            app = get_application(session, app_id)
            current = input_from_application(app, config)
            _keep_board_changes(data, values, current)
            if values.get("done"):
                _finish_step(data, values, current)
            update_application(session, app, data, ctx.clock.now(), config)
    except NotFound:
        return HTMLResponse("That application no longer exists.", status_code=404)
    except InvalidInput as exc:
        return _render_detail(request, ctx, templates, app_id, error=exc, typed=values)
    if not wants_partial(request):
        return RedirectResponse(f"/tracker/{app_id}", status_code=303)
    response = _render_detail(request, ctx, templates, app_id, saved="Saved.")
    response.headers["HX-Trigger"] = "tracker-changed"
    return response


@router.post("/jobs/{job_id}/track", response_class=HTMLResponse)
def track_from_job(
    job_id: int,
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    status: Annotated[str, Form()],
    where: Annotated[str, Form()] = "card",
) -> Response:
    """ "Mark applied" (or save) from a result card or the job page (FR-902, FR-904)."""
    with ctx.session_factory() as session, session.begin():
        try:
            track_job(session, job_id, status, ctx.clock.now(), TrackerConfig.from_context(ctx))
        except NotFound:
            return HTMLResponse("That job no longer exists.", status_code=404)
        except InvalidInput:
            return HTMLResponse("Unknown status.", status_code=400)
        session.flush()
        context = actions_context(session, job_id, where)
        if not wants_partial(request):
            return RedirectResponse(f"/jobs/{job_id}", status_code=303)
        return templates.TemplateResponse(request, "partials/job_actions.html", context)
