"""Sources page and refresh controls (FR-1101, FR-207).

- `GET /sources`: one card per connector (state, last run, budget, cooldown, errors, Run now).
- `POST /sources/{id}/enabled`: turn a source on or off.
- `POST /sources/{id}/run` and `POST /refresh`: start a background refresh.
- `GET /sources/list` and `GET /refresh/status`: partials polled every 2 s while a refresh runs;
  they answer HTTP 286 once it's over, which tells HTMX to stop polling.
"""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.ingest.orchestrator import set_source_enabled
from employmentmaxxing.ingest.refresh_manager import RefreshManager, RefreshState
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.sources_status import KIND_LABELS, overall_status, source_card, source_cards
from employmentmaxxing.web.deps import get_context, get_templates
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
    "skipped": "Skipped",
    "never": "Not run yet",
    "off": "Off",
    "needs_setup": "Needs setup",
    "running": "Running",
}


def refresh_manager(request: Request) -> RefreshManager:
    """The app's single refresh manager."""
    return cast(RefreshManager, request.app.state.refresh_manager)


def refresh_context(ctx: AppContext, state: RefreshState) -> dict[str, Any]:
    """What the header's refresh widget needs."""
    with ctx.session_factory() as session:
        status, when = overall_status(session)
    if state.error:
        status = "failed"
    return {"refresh": state, "last_status": status, "last_refresh_at": when, "status_labels": STATUS_LABELS}


def _list_context(ctx: AppContext, state: RefreshState) -> dict[str, Any]:
    with ctx.session_factory() as session:
        cards = source_cards(session, ctx.settings, ctx.secrets, ctx.contact_email, ctx.clock.now())
    groups = [(label, [c for c in cards if c.kind == kind]) for kind, label in KIND_LABELS.items()]
    return {
        "groups": [(label, items) for label, items in groups if items],
        "state": state,
        "status_labels": STATUS_LABELS,
    }


@router.get("/sources", response_class=HTMLResponse)
def sources_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """All sources, grouped by kind."""
    state = refresh_manager(request).snapshot()
    return templates.TemplateResponse(
        request, "pages/sources.html", {"active": "sources", **_list_context(ctx, state)}
    )


@router.get("/sources/list", response_class=HTMLResponse)
def sources_list(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """The card list (polled while a refresh runs)."""
    state = refresh_manager(request).snapshot()
    return templates.TemplateResponse(
        request,
        "partials/sources_list.html",
        _list_context(ctx, state),
        status_code=200 if state.running else STOP_POLLING,
    )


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
    return templates.TemplateResponse(
        request,
        "partials/source_card.html",
        {"card": card, "state": state, "status_labels": STATUS_LABELS},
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
    context = _list_context(ctx, manager.snapshot())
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
    """The header widget (polled while a refresh runs)."""
    state = refresh_manager(request).snapshot()
    return templates.TemplateResponse(
        request,
        "partials/refresh_status.html",
        refresh_context(ctx, state),
        status_code=200 if state.running else STOP_POLLING,
    )
