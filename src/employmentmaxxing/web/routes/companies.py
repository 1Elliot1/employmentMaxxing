"""Companies page: watchlist tabs, add by URL, watch/ignore/approve/remove (FR-301..303)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from employmentmaxxing.companies import (
    TABS,
    add_company,
    check_company,
    list_companies,
    remove_company,
    update_company,
)
from employmentmaxxing.errors import NotFound
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.search.service import matching_jobs_by_company
from employmentmaxxing.sources_meta import source_info
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import timezone_for, wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]


def http_client(request: Request) -> HttpClient:
    """A fresh outbound client (tests swap the factory for a mocked transport)."""
    factory = request.app.state.http_factory
    client: HttpClient = factory()
    return client


@router.get("/companies", response_class=HTMLResponse)
def companies_page(
    request: Request, ctx: ContextDep, templates: TemplatesDep, tab: str = "watched"
) -> Response:
    """Watched / Discovered / Ignored tabs (FR-302)."""
    tab = tab if tab in TABS else "watched"
    profiles = [p for p in load_profiles(ctx.paths).profiles if p.enabled]
    with ctx.session_factory() as session:
        matching = matching_jobs_by_company(session, profiles, now=ctx.clock.now(), tz=timezone_for(ctx))
        rows = list_companies(session, tab, matching)
        counts = {name: len(list_companies(session, name)) for name in TABS}
    return templates.TemplateResponse(
        request,
        "pages/companies.html",
        {"active": "companies", "tab": tab, "rows": rows, "counts": counts, "source_info": source_info},
    )


@router.post("/companies/check", response_class=HTMLResponse)
async def company_check(
    request: Request, ctx: ContextDep, templates: TemplatesDep, url: Annotated[str, Form()]
) -> Response:
    """Step 1 of "Add company": detect the board and count its jobs; nothing is saved yet."""
    async with http_client(request) as http:
        result = await check_company(ctx, url, http, resolver=request.app.state.resolver)
    return templates.TemplateResponse(
        request, "partials/company_check.html", {"result": result, "url": url, "source_info": source_info}
    )


@router.post("/companies/add", response_class=HTMLResponse)
async def company_add(
    request: Request, ctx: ContextDep, templates: TemplatesDep, url: Annotated[str, Form()]
) -> Response:
    """Step 2: confirm with one API call and save the company as watched."""
    async with http_client(request) as http:
        result = await add_company(ctx, url, http, resolver=request.app.state.resolver)
    if result.ok:
        if wants_partial(request):
            return Response(status_code=204, headers={"HX-Redirect": "/companies?tab=watched"})
        return RedirectResponse("/companies?tab=watched", status_code=303)
    return templates.TemplateResponse(
        request, "partials/company_check.html", {"result": result, "url": url, "source_info": source_info}
    )


@router.post("/companies/{company_id}/{action}")
def company_action(company_id: int, action: str, request: Request, ctx: ContextDep) -> Response:
    """Watch, unwatch, ignore, approve, unignore or remove."""
    with ctx.session_factory() as session, session.begin():
        try:
            if action == "remove":
                remove_company(session, company_id)
            else:
                update_company(session, company_id, action)
        except NotFound:
            return HTMLResponse("That company is no longer in your list.", status_code=404)
        except ValueError:
            return HTMLResponse("Unknown action.", status_code=400)
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse("/companies", status_code=303)
