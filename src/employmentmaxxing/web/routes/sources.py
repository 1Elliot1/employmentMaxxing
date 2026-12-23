"""Sources page and refresh controls (FR-1101, FR-207).

- `GET /sources`: one card per connector (state, last run, budget, cooldown, errors, Run now).
- `POST /sources/{id}/enabled`: turn a source on or off.
- `POST /sources/{id}/run` and `POST /refresh`: start a background refresh.
- `GET /sources/list` and `GET /refresh/status`: partials polled every 2 s while a refresh runs;
  they answer HTTP 286 once it's over, which tells HTMX to stop polling.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from employmentmaxxing.connectors.plugins import scraper_policy
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.ingest.refresh_manager import RefreshManager, RefreshState
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import last_full_refresh, next_refresh_at
from employmentmaxxing.settings_store import setup_pending
from employmentmaxxing.sources_status import (
    KIND_LABELS,
    any_watched,
    overall_status,
    plugin_state,
    source_card,
    source_cards,
)
from employmentmaxxing.web.deps import get_context, get_templates, refresh_state
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
STOP_POLLING = 286

STATUS_LABELS = {
    "ok": "Working",
    "partial": "Partly working",
    "failed": "Failed",
    "rate_limited": "Rate limited",
    "refused": "Turned the app away",
    "skipped": "Skipped",
    "never": "Not run yet",
    "off": "Off",
    "needs_setup": "Needs setup",
    "no_companies": "No companies yet",
    "running": "Running",
}
# P-023: in the header, next to "Last refresh 5 minutes ago", "Working" read as "still busy".
HEADER_LABELS = STATUS_LABELS | {"ok": "OK", "partial": "Some sources failed"}


def refresh_manager(request: Request) -> RefreshManager:
    """The app's single refresh manager."""
    return cast(RefreshManager, request.app.state.refresh_manager)


def refresh_context(ctx: AppContext, state: RefreshState) -> dict[str, Any]:
    """What the header's refresh widget needs."""
    with ctx.session_factory() as session:
        status, when = overall_status(session)
    if state.error:
        status = "failed"
    return {
        "refresh": state,
        "last_status": status,
        "last_refresh_at": when,
        "status_labels": STATUS_LABELS,
        "header_labels": HEADER_LABELS,
    }


def next_refresh(request: Request, ctx: AppContext) -> dict[str, Any]:
    """P-053: when the scheduler's next refresh is due, for the cards' "Next run". With no scheduler
    (a test app, or `serve` without one), or before Setup is saved (P-171), `next_refresh` is None and
    the cards say "When you refresh"."""
    if not getattr(request.app.state, "scheduler_enabled", False):
        return {"next_refresh": None, "next_refresh_due": False}
    now = ctx.clock.now()
    interval = timedelta(hours=ctx.settings.refresh_interval_hours)
    with ctx.session_factory() as session:
        if last_full_refresh(session) is None and setup_pending(session, ctx.paths):
            return {"next_refresh": None, "next_refresh_due": False}
        due: datetime = next_refresh_at(session, interval, now, refresh_manager(request).failed_at())
    return {"next_refresh": due, "next_refresh_due": due <= now}


def _list_context(request: Request, ctx: AppContext, state: RefreshState) -> dict[str, Any]:
    with ctx.session_factory() as session:
        cards = source_cards(session, ctx.settings, ctx.secrets, ctx.contact_email, ctx.clock.now())
        plugin = plugin_state(session, ctx.settings)
    groups = [
        (label, [c for c in cards if c.kind == kind])
        for kind, label in KIND_LABELS.items()
        if kind != "scraper"
    ]
    return {
        "groups": [(label, items) for label, items in groups if items],
        "nobody_watched": not any(c.watched for c in cards if c.kind == "ats"),
        "plugin": plugin,
        "plugin_sites": [c for c in cards if c.kind == "scraper"],
        "state": state,
        "status_labels": STATUS_LABELS,
        **next_refresh(request, ctx),
    }


@router.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """All sources, grouped by kind."""
    state = refresh_state(request)
    return templates.TemplateResponse(
        request, "pages/sources.html", {"active": "sources", **_list_context(request, ctx, state)}
    )


@router.get("/sources/list", response_class=HTMLResponse)
def sources_list(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """The card list (polled while a refresh runs)."""
    state = refresh_manager(request).snapshot()
    return templates.TemplateResponse(
        request,
        "partials/sources_list.html",
        _list_context(request, ctx, state),
        status_code=200 if state.running else STOP_POLLING,
    )


@router.post("/sources/plugin/on", response_class=HTMLResponse)
def plugin_on(
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    acknowledge: Annotated[str, Form()] = "",
    sites: Annotated[list[str] | None, Form()] = None,
) -> Response:
    """Turn the scraper plugin on: needs the notice acknowledged, and turns on the chosen sites."""
    notice = None
    if not scraper_policy.installed():
        notice = f"The scraper plugin isn't installed. Install it with: {scraper_policy.INSTALL_HINT}"
    elif acknowledge != "yes":
        notice = "Tick the box to confirm you've read the notice, then turn the plugin on."
    else:
        chosen = set(sites or [])
        with ctx.session_factory() as session, session.begin():
            scraper_policy.acknowledge(session, ctx.clock.now())
            for cls in REGISTRY.values():
                if cls.kind == "scraper":
                    set_source_enabled(session, cls.id, cls.id in chosen)
    if not wants_partial(request):
        return RedirectResponse("/sources", status_code=303)
    context = _list_context(request, ctx, refresh_manager(request).snapshot())
    context["plugin_notice"] = notice
    return templates.TemplateResponse(request, "partials/sources_list.html", context)


@router.post("/sources/plugin/off", response_class=HTMLResponse)
def plugin_off(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """ "Disable all": every scraper site off, and the plugin needs your OK again before it runs."""
    with ctx.session_factory() as session, session.begin():
        scraper_policy.withdraw(session)
        for cls in REGISTRY.values():
            if cls.kind == "scraper":
                set_source_enabled(session, cls.id, False)
    if not wants_partial(request):
        return RedirectResponse("/sources", status_code=303)
    context = _list_context(request, ctx, refresh_manager(request).snapshot())
    context["plugin_notice"] = "The scraper plugin is off. Nothing will be read from those sites."
    return templates.TemplateResponse(request, "partials/sources_list.html", context)


@router.post("/sources/{source_id}/enabled", response_class=HTMLResponse)
def source_toggle(
    source_id: str,
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    enabled: Annotated[str, Form()] = "",
) -> Response:
    """Turn one source on or off."""
    cls = REGISTRY.get(source_id)
    if cls is None:
        return HTMLResponse("Unknown source.", status_code=404)
    with ctx.session_factory() as session, session.begin():
        set_source_enabled(session, source_id, enabled == "on")
    if not wants_partial(request):
        return RedirectResponse("/sources", status_code=303)
    state = refresh_manager(request).snapshot()
    with ctx.session_factory() as session:
        card = source_card(session, cls, ctx.settings, ctx.secrets, ctx.contact_email, ctx.clock.now())
        nobody_watched = not any_watched(session)
    return templates.TemplateResponse(
        request,
        "partials/source_card.html",
        {
            "card": card,
            "state": state,
            "status_labels": STATUS_LABELS,
            "nobody_watched": nobody_watched,
            **next_refresh(request, ctx),
        },
    )


@router.post("/sources/{source_id}/run", response_class=HTMLResponse)
def source_run(source_id: str, request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Run one source now (its "Run now" button)."""
    if source_id not in REGISTRY:
        return HTMLResponse("Unknown source.", status_code=404)
    manager = refresh_manager(request)
    started = manager.start([source_id])
    if not wants_partial(request):
        return RedirectResponse("/sources", status_code=303)
    context = _list_context(request, ctx, manager.snapshot())
    if not started:
        context["notice"] = "A refresh is already running. Try this source again when it finishes."
    response = templates.TemplateResponse(request, "partials/sources_list.html", context)
    if started:
        response.headers["HX-Trigger"] = "refresh-started"  # wakes the header widget
    return response


@router.post("/refresh", response_class=HTMLResponse)
def refresh_all(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Refresh every enabled source now (the header button)."""
    manager = refresh_manager(request)
    started = manager.start()
    if not wants_partial(request):
        return RedirectResponse("/sources", status_code=303)
    response = templates.TemplateResponse(
        request, "partials/refresh_status.html", refresh_context(ctx, manager.snapshot())
    )
    if started:
        response.headers["HX-Trigger"] = "refresh-started"  # wakes the Sources page list, if open
    return response


@router.get("/refresh/status", response_class=HTMLResponse)
def refresh_status(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """The header widget: polled every 2 s while a refresh runs (286 stops that when it ends), and
    once a minute when idle (`?idle=1`, always 200) so a scheduled refresh shows up (P-032)."""
    state = refresh_manager(request).snapshot()
    idle_check = request.query_params.get("idle") == "1"
    response = templates.TemplateResponse(
        request,
        "partials/refresh_status.html",
        refresh_context(ctx, state),
        status_code=200 if state.running or idle_check else STOP_POLLING,
    )
    if idle_check and state.running:  # a refresh started elsewhere: wake the Sources list too
        response.headers["HX-Trigger"] = "refresh-started"
    elif not state.running and not idle_check:
        # The poll that sees a refresh end. P-050: Search shows what it found ("refresh-finished",
        # with the count of new jobs); P-046: after a fetch of newly watched companies, the
        # Companies list shows their jobs too.
        events: dict[str, Any] = {"refresh-finished": {"new": sum(p.new for p in state.sources.values())}}
        if state.fetching:
            events["companies-changed"] = ""
        response.headers["HX-Trigger"] = json.dumps(events)
    return response
