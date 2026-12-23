"""The Claude board finder on the Companies page (D-094): start one search and poll its progress.

Both routes refuse unless the finder is on and an API key is saved (AT-AGENT-01). The start is a
POST, so the CSRF and Origin checks apply (AT-AGENT-10). The result is a suggestion: the user
still clicks Watch, which posts the board link to /companies/add and confirms it again.
"""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from employmentmaxxing.agent.board_finder import START_NOTES
from employmentmaxxing.agent.manager import BoardFinderManager, FinderState, finder_ready, limits_for
from employmentmaxxing.agent.pricing import dollars
from employmentmaxxing.errors import InvalidInput
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.sources_meta import source_info
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.companies import STOP_POLLING
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
NOT_READY = "Turn on the Claude board finder and save an API key in Settings first."


def _manager(request: Request) -> BoardFinderManager:
    return cast(BoardFinderManager, request.app.state.board_finder)


def _context(ctx: AppContext, state: FinderState, notice: str | None = None) -> dict[str, Any]:
    return {
        "finder": state,
        "finder_notice": notice,
        "finder_cost": dollars(state.cost_micro_usd),
        "finder_cap": dollars(limits_for(ctx).run_cap_micro_usd),
        "source_info": source_info,
    }


@router.post("/companies/find-board", response_class=HTMLResponse)
def find_board_start(
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    url: Annotated[str, Form()] = "",
    why: Annotated[str, Form()] = "",
) -> Response:
    """Start a Claude search for the job board behind one careers page. `why` is the reason the
    check found nothing; only the app's own reason keys mean anything (P-021)."""
    manager = _manager(request)
    notice = None
    started = True
    if not finder_ready(ctx):
        notice, started = NOT_READY, False
    else:
        try:
            if not manager.start(url, why if why in START_NOTES else None):
                notice = "Claude is already looking at another page. Here is that search."
        except InvalidInput as exc:
            notice, started = str(exc), False
    if not wants_partial(request):
        return RedirectResponse("/companies", status_code=303)
    state = manager.snapshot() if started else FinderState()
    # Always a 200: HTMX doesn't show the message of an error answer (P-106).
    return templates.TemplateResponse(request, "partials/board_finder.html", _context(ctx, state, notice))


@router.get("/companies/find-board/status", response_class=HTMLResponse)
def find_board_status(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Progress of the current search (the page polls this every 2 seconds while it runs)."""
    if not finder_ready(ctx):
        response = templates.TemplateResponse(
            request, "partials/board_finder.html", _context(ctx, FinderState(), NOT_READY)
        )
        response.status_code = STOP_POLLING
        return response
    state = _manager(request).snapshot()
    response = templates.TemplateResponse(request, "partials/board_finder.html", _context(ctx, state))
    if not state.running:
        response.status_code = STOP_POLLING
    return response
