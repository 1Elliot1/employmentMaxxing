"""The Today page (ROADMAP item 6): the daily goal, new jobs to triage, follow-ups and interviews."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.today import UPCOMING_DAYS, build_today
from employmentmaxxing.tracker.service import TrackerConfig
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import blocklist

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]


@router.get("/today", response_class=HTMLResponse)
def today_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """What to do next, on one page."""
    blocked = blocklist(ctx)
    with ctx.session_factory() as session:
        view = build_today(
            session,
            now=ctx.clock.now(),
            config=TrackerConfig.from_context(ctx),
            daily_goal=ctx.settings.daily_goal,
            profiles=load_profiles(ctx.paths),
            blocklist=blocked,
        )
    return templates.TemplateResponse(
        request,
        "pages/today.html",
        {"active": "today", "t": view, "upcoming_days": UPCOMING_DAYS, "backup_problem": ctx.backup_problem},
    )
