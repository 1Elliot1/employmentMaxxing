"""Saved searches (FR-604, FR-801) and triage mode (FR-605, FR-606)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from employmentmaxxing.db.models import Posting, SavedSearch
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.jobs import DISMISS_REASONS, set_state
from employmentmaxxing.notify.alerts import STRONG, alert_state
from employmentmaxxing.notify.digest import digest_state
from employmentmaxxing.notify.mailer import MAIL_LABELS, missing_mail_settings
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import (
    create_saved,
    get_saved,
    list_saved,
    mark_viewed,
    search_url,
    starter_query,
    update_saved,
)
from employmentmaxxing.scheduler import last_full_refresh
from employmentmaxxing.tracker.service import TrackerConfig, application_for_job, track_job
from employmentmaxxing.triage import load_queue, show, start_queue
from employmentmaxxing.web.cards import build_card
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import blocklist, wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
TRIAGE_ACTIONS = ("save", "dismiss", "applied")


def _saved_context(ctx: AppContext) -> dict[str, Any]:
    now, tz = ctx.clock.now(), ctx.timezone()
    profiles = load_profiles(ctx.paths)
    with ctx.session_factory() as session:
        rows = list_saved(session, now=now, tz=tz, profiles=profiles, blocklist=blocklist(ctx))
        last = last_full_refresh(session)
        digest = digest_state(session)
        alert = alert_state(session)
    return {
        "active": "saved",
        "rows": rows,
        "last_refresh": last,
        "digest": digest,
        "digest_enabled": ctx.settings.digest_enabled,
        "digest_time": ctx.settings.digest_time,
        "digest_min_score": ctx.settings.digest_min_score,
        "alert": alert,
        "alert_at": datetime.fromisoformat(alert["at"]) if alert.get("at") else None,
        "alerts_enabled": ctx.settings.alerts_enabled,
        "alerts_per_day": ctx.settings.alerts_per_day,
        "strong": STRONG,
        "mail_missing": [MAIL_LABELS[name] for name in missing_mail_settings(ctx.settings, ctx.secrets)],
    }


@router.get("/saved", response_class=HTMLResponse)
def saved_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Every saved search with its new count, the email switch and actions (FR-801)."""
    return templates.TemplateResponse(request, "pages/saved.html", _saved_context(ctx))


@router.post("/saved", response_class=HTMLResponse)
def save_search(
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    name: Annotated[str, Form()] = "",
    query: Annotated[str, Form()] = "",
    notify: Annotated[str, Form()] = "",
    then: Annotated[str, Form()] = "",
) -> Response:
    """ "Save this search" on the Search page (FR-604), or Triage's one-click starter (P-020)."""
    try:
        with ctx.session_factory() as session, session.begin():
            saved = create_saved(session, name, query, ctx.clock.now(), notify=notify == "on")
            saved_id, saved_name = saved.id, saved.name
    except InvalidInput as exc:
        problem: dict[str, Any] = {"error": str(exc), "query": query, "name": name}
        return templates.TemplateResponse(request, "partials/save_search.html", problem)
    if then == "triage":  # Triage's one-click starter: straight back to Triage, now with a search
        if wants_partial(request):
            return Response(status_code=204, headers={"HX-Redirect": "/triage"})
        return RedirectResponse("/triage", status_code=303)
    if not wants_partial(request):
        return RedirectResponse("/saved", status_code=303)
    context: dict[str, Any] = {"saved_id": saved_id, "saved_name": saved_name, "query": query}
    return templates.TemplateResponse(request, "partials/save_search.html", context)


@router.get("/saved/{saved_id:int}/open")
def open_saved(saved_id: int, ctx: ContextDep) -> Response:
    """Open a saved search: resets its new count; jobs found since the last visit get a New badge."""
    with ctx.session_factory() as session, session.begin():
        try:
            saved = get_saved(session, saved_id)
        except NotFound:
            return RedirectResponse("/saved", status_code=303)
        previous = mark_viewed(saved, ctx.clock.now())
        url = search_url(saved, new_since=previous)
    return RedirectResponse(url, status_code=303)


@router.post("/saved/{saved_id:int}", response_class=HTMLResponse)
def edit_saved(
    saved_id: int,
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    name: Annotated[str | None, Form()] = None,
    notify: Annotated[str | None, Form()] = None,
    query: Annotated[str | None, Form()] = None,
) -> Response:
    """Rename, switch "Email me" on or off, or replace the filters with the Search page's."""
    try:
        with ctx.session_factory() as session, session.begin():
            saved = get_saved(session, saved_id)
            update_saved(
                session,
                saved,
                name=name,
                notify=None if notify is None else notify == "on",
                query=query,
            )
    except NotFound:
        return HTMLResponse("That saved search no longer exists.", status_code=404)
    except InvalidInput as exc:
        context = _saved_context(ctx) | {"error": str(exc)}
        return templates.TemplateResponse(request, "partials/saved_list.html", context)
    if not wants_partial(request):
        return RedirectResponse("/saved", status_code=303)
    return templates.TemplateResponse(request, "partials/saved_list.html", _saved_context(ctx))


@router.post("/saved/{saved_id:int}/delete", response_class=HTMLResponse)
def delete_saved(saved_id: int, request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Delete a saved search (its triage queue goes with it)."""
    with ctx.session_factory() as session, session.begin():
        saved = session.get(SavedSearch, saved_id)
        if saved is None:
            return HTMLResponse("That saved search no longer exists.", status_code=404)
        session.delete(saved)
    if not wants_partial(request):
        return RedirectResponse("/saved", status_code=303)
    return templates.TemplateResponse(request, "partials/saved_list.html", _saved_context(ctx))


# ---------------------------------------------------------------- triage


@router.get("/triage", response_class=HTMLResponse)
def triage_index(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Pick a saved search to triage."""
    profiles = load_profiles(ctx.paths).profiles
    starters = [  # P-020: with no saved search yet, offer one per profile in one click
        {"name": p.name, "query": query} for p in profiles if (query := starter_query(p)) is not None
    ]
    return templates.TemplateResponse(
        request, "pages/triage_index.html", _saved_context(ctx) | {"active": "triage", "starters": starters}
    )


@router.post("/triage/{saved_id:int}/start")
def triage_start(saved_id: int, request: Request, ctx: ContextDep) -> Response:
    """Snapshot the saved search's unseen jobs and show the first."""
    now, tz = ctx.clock.now(), ctx.timezone()
    with ctx.session_factory() as session, session.begin():
        try:
            saved = get_saved(session, saved_id)
        except NotFound:
            return RedirectResponse("/triage", status_code=303)
        start_queue(
            session, saved, now=now, tz=tz, profiles=load_profiles(ctx.paths), blocklist=blocklist(ctx)
        )
        mark_viewed(saved, now)
    if not wants_partial(request):
        return RedirectResponse(f"/triage/{saved_id}?pos=0", status_code=303)
    return Response(status_code=204, headers={"HX-Redirect": f"/triage/{saved_id}?pos=0"})


def _triage_context(ctx: AppContext, saved_id: int, position: int) -> dict[str, Any] | None:
    now, tz = ctx.clock.now(), ctx.timezone()
    with ctx.session_factory() as session, session.begin():
        saved = session.get(SavedSearch, saved_id)
        queue = load_queue(session, saved_id)
        if saved is None or queue is None:
            return None
        position, job = show(session, queue, position, now)
        card = None
        if job is not None:
            postings = list(
                session.scalars(select(Posting).where(Posting.job_id == job.id).order_by(Posting.id))
            )
            card = build_card(job, postings, "seen", now, tz)
            description = job.description_html
        else:
            description = ""
        return {
            "active": "triage",
            "saved": saved,
            "queue": queue,
            "pos": position,
            "card": card,
            "description": description,
            "total": len(queue.job_ids),
            "dismiss_reasons": DISMISS_REASONS,
            "message": None,
            "finished": False,
        }


@router.get("/triage/{saved_id:int}", response_class=HTMLResponse)
def triage_page(
    saved_id: int, request: Request, ctx: ContextDep, templates: TemplatesDep, pos: int = 0
) -> Response:
    """One job of the queue; opening it marks it seen (FR-606). HTMX gets just the card."""
    context = _triage_context(ctx, saved_id, pos)
    if context is None:
        return RedirectResponse("/triage", status_code=303)
    template = "partials/triage_card.html" if wants_partial(request) else "pages/triage.html"
    response = templates.TemplateResponse(request, template, context)
    response.headers["Vary"] = "HX-Request"
    return response


@router.post("/triage/{saved_id:int}/act", response_class=HTMLResponse)
def triage_act(
    saved_id: int,
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    job_id: Annotated[int, Form()],
    action: Annotated[str, Form()],
    pos: Annotated[int, Form()] = 0,
    reason: Annotated[str | None, Form()] = None,
) -> Response:
    """Save, dismiss or mark applied, then show the next job (FR-605)."""
    if action not in TRIAGE_ACTIONS:
        return HTMLResponse("Unknown action.", status_code=400)
    now = ctx.clock.now()
    kept = False
    try:
        with ctx.session_factory() as session, session.begin():
            if action == "save":
                set_state(session, job_id, "saved", now)
            elif action == "dismiss":
                set_state(session, job_id, "dismissed", now, reason or None)
                app = application_for_job(session, job_id)
                kept = app is not None and app.status == "saved"
            else:
                track_job(session, job_id, "applied", now, TrackerConfig.from_context(ctx))
    except NotFound:
        return HTMLResponse("That job no longer exists.", status_code=404)
    context = _triage_context(ctx, saved_id, pos + 1)
    if context is None:
        return Response(status_code=204, headers={"HX-Redirect": "/triage"})
    done = {"save": "Saved", "dismiss": "Dismissed", "applied": "Marked applied"}[action]
    if kept:  # P-100: what the user typed is never removed along with the job
        done = "Dismissed. It's still in your tracker, with what you added to it"
    if pos + 1 >= context["total"]:
        context.update(card=None, finished=True, message=f"{done}. That was the last job in this queue.")
    else:
        context["message"] = f"{done}. Next job:"
    response = templates.TemplateResponse(request, "partials/triage_card.html", context)
    response.headers["HX-Push-Url"] = f"/triage/{saved_id}?pos={context['pos']}"
    return response
