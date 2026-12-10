"""Health check API and the status page."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select

from employmentmaxxing.db.models import Application, Company, Job
from employmentmaxxing.doctor import run_doctor
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.web.deps import get_context, get_templates

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]


@router.get("/api/health")
def api_health() -> dict[str, str]:
    """Liveness probe used by the launchers, CI and E2E tests (AT-PLAT-02)."""
    return {"status": "ok"}


@router.get("/status", response_class=HTMLResponse)
def status_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> HTMLResponse:
    """Plain-language view of the doctor checks plus basic database counts."""
    report = run_doctor(ctx.paths.data_dir, offline=True)
    with ctx.session_factory() as session:
        counts = {
            "Companies": session.scalar(select(func.count()).select_from(Company)) or 0,
            "Jobs": session.scalar(select(func.count()).select_from(Job)) or 0,
            "Applications": session.scalar(select(func.count()).select_from(Application)) or 0,
        }
    return templates.TemplateResponse(
        request,
        "pages/status.html",
        {
            "active": "status",
            "report": report,
            "counts": counts,
            "checked_at": ctx.clock.now(),
            "data_dir": str(ctx.paths.data_dir),
        },
    )
