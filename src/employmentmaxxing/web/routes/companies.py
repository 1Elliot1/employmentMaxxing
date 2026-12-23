"""Companies page: watchlist tabs, add by URL, watch/ignore/approve/remove (FR-301..303)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from employmentmaxxing.agent.manager import finder_ready, limits_for
from employmentmaxxing.agent.pricing import dollars
from employmentmaxxing.bulk_add import BulkAddManager, BulkState, parse_links
from employmentmaxxing.companies import (
    TABS,
    add_company,
    board_url_for,
    check_company,
    list_companies,
    remove_company,
    rename_company,
    update_company,
)
from employmentmaxxing.connectors.ats.jsonld import MAX_JOB_PAGES
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.contacts import summaries
from employmentmaxxing.db.models import Company
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.hiring_patterns import company_patterns
from employmentmaxxing.ingest.cooldown import resting
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.orchestrator import source_enabled
from employmentmaxxing.ingest.refresh_manager import RefreshManager
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.search.service import matching_jobs_by_company
from employmentmaxxing.sources_meta import source_info
from employmentmaxxing.web.deps import get_context, get_templates, refresh_state
from employmentmaxxing.web.routes.search import go_to, timezone_for, wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]


def http_client(request: Request) -> HttpClient:
    """A fresh outbound client (tests swap the factory for a mocked transport)."""
    factory = request.app.state.http_factory
    client: HttpClient = factory()
    return client


def refresh_manager(request: Request) -> RefreshManager:
    """The app's single refresh manager (it fetches newly watched companies' jobs, P-046)."""
    manager: RefreshManager = request.app.state.refresh_manager
    return manager


def _list_context(request: Request, ctx: AppContext, tab: str) -> dict[str, object]:
    """The tabs and the table: the parts the page swaps in when companies change (P-049)."""
    profiles = [p for p in load_profiles(ctx.paths).profiles if p.enabled]
    manager = refresh_manager(request)
    state = refresh_state(request)
    fetching = set(manager.pending()) | (set(state.fetching) if state.running else set())
    with ctx.session_factory() as session:
        matching = matching_jobs_by_company(session, profiles, now=ctx.clock.now(), tz=timezone_for(ctx))
        rows = list_companies(session, tab, matching)
        counts = {name: len(list_companies(session, name)) for name in TABS}
        shown = [row.company.id for row in rows]
        people = summaries(session, shown)
        patterns = company_patterns(session, shown)
    return {
        "tab": tab,
        "rows": rows,
        "counts": counts,
        "people": people,
        "patterns": patterns,
        "fetching": fetching,
        "source_info": source_info,
    }


@router.get("/companies", response_class=HTMLResponse)
def companies_page(
    request: Request, ctx: ContextDep, templates: TemplatesDep, tab: str = "watched"
) -> Response:
    """Watched / Discovered / Ignored tabs (FR-302)."""
    tab = tab if tab in TABS else "watched"
    with ctx.session_factory() as session:
        renamed = _renamed_notice(session, request)
        added = _added_notice(session, request, ctx.clock.now())
    return templates.TemplateResponse(
        request,
        "pages/companies.html",
        {
            "active": "companies",
            "renamed": renamed,
            "added": added,
            **_list_context(request, ctx, tab),
            **_bulk_context(_bulk(request).snapshot(), ctx),
        },
    )


@router.get("/companies/list", response_class=HTMLResponse)
def companies_list(
    request: Request, ctx: ContextDep, templates: TemplatesDep, tab: str = "watched"
) -> Response:
    """The tabs and table alone, swapped in when companies are added or their jobs come in
    (the "companies-changed" event, P-049)."""
    tab = tab if tab in TABS else "watched"
    return templates.TemplateResponse(request, "partials/company_list.html", _list_context(request, ctx, tab))


def _count(value: str | None) -> int | None:
    return int(value) if value is not None and value.isdigit() else None


def _added_notice(session: Session, request: Request, now: datetime) -> dict[str, object] | None:
    """The "Watching …" line after adding one company, saying when its jobs come in (P-046)."""
    company_id = _count(request.query_params.get("added"))
    company = session.get(Company, company_id) if company_id is not None else None
    if company is None:
        return None
    jobs = (company.ats_meta or {}).get("confirmed_job_count")
    own_page = company.ats_type == "jsonld"  # read one job at a time, and only so many of them
    return {
        "name": company.name,
        "jobs": min(jobs, MAX_JOB_PAGES) if own_page and jobs else jobs,
        "own_page": own_page,
        "queued": request.query_params.get("queued") == "1",
        "source_off": next(iter(sources_off(session, [company])), None),
        "system": REGISTRY[company.ats_type].policy.display_name if company.ats_type in REGISTRY else None,
        "rest": resting(session, company.ats_type or "", now),
        "board_url": board_url_for(company),
    }


def sources_off(session: Session, companies: Iterable[Company]) -> list[str]:
    """The job board systems of these companies that are turned off: nothing is read there (P-078)."""
    systems = {company.ats_type for company in companies if company.ats_type in REGISTRY}
    off = (REGISTRY[ats] for ats in sorted(systems) if ats and not source_enabled(session, REGISTRY[ats]))
    return [cls.policy.display_name for cls in off]


def _renamed_notice(session: Session, request: Request) -> dict[str, object] | None:
    """The "Renamed to …" line after a rename: the company's current name and what was updated."""
    company_id = _count(request.query_params.get("renamed"))
    company = session.get(Company, company_id) if company_id is not None else None
    if company is None:
        return None
    jobs, apps = _count(request.query_params.get("jobs")), _count(request.query_params.get("apps"))
    return {"name": company.name, "jobs": jobs, "apps": apps or 0}


STOP_POLLING = 286  # tells HTMX to stop polling once the list is done


def _bulk(request: Request) -> BulkAddManager:
    manager: BulkAddManager = request.app.state.bulk_manager
    return manager


def _bulk_context(state: BulkState, ctx: AppContext, notice: str | None = None) -> dict[str, object]:
    ids = [item.company_id for item in state.items if item.status == "added" and item.company_id]
    with ctx.session_factory() as session:
        off = sources_off(session, session.scalars(select(Company).where(Company.id.in_(ids))))
    return {"bulk": state, "bulk_notice": notice, "sources_off": off}


@router.post("/companies/bulk", response_class=HTMLResponse)
def company_bulk_start(
    request: Request, ctx: ContextDep, templates: TemplatesDep, links: Annotated[str, Form()] = ""
) -> Response:
    """Add several companies at once: start checking the pasted links in the background."""
    manager = _bulk(request)
    parsed = parse_links(links)
    notice = None
    if manager.is_running():
        notice = "A list is already being checked. Here is its progress; add more when it's done."
    elif not parsed.urls and not parsed.problems:
        notice = "Paste at least one website, careers page or job board address, one per line."
    else:
        manager.start(parsed)
    if not wants_partial(request):
        return RedirectResponse("/companies#bulk-add", status_code=303)
    return templates.TemplateResponse(
        request, "partials/bulk_status.html", _bulk_context(manager.snapshot(), ctx, notice)
    )


@router.get("/companies/bulk/status", response_class=HTMLResponse)
def company_bulk_status(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Progress of the current list (the page polls this every second while it runs)."""
    state = _bulk(request).snapshot()
    response = templates.TemplateResponse(request, "partials/bulk_status.html", _bulk_context(state, ctx))
    if not state.running:
        response.status_code = STOP_POLLING
        if state.count("added"):  # P-049: show the new companies below; wake the header for their jobs
            response.headers["HX-Trigger"] = "companies-changed, refresh-started"
    return response


@router.post("/companies/check", response_class=HTMLResponse)
async def company_check(
    request: Request, ctx: ContextDep, templates: TemplatesDep, url: Annotated[str, Form()]
) -> Response:
    """Step 1 of "Add company": detect the board and count its jobs; nothing is saved yet."""
    async with http_client(request) as http:
        result = await check_company(ctx, url, http, resolver=request.app.state.resolver)
    # Detection found nothing the user can watch, for a reason Claude can work around (D-094, P-021).
    offer = finder_ready(ctx) and not result.ok and result.finder_reason is not None
    return templates.TemplateResponse(
        request,
        "partials/company_check.html",
        {
            "result": result,
            "url": url,
            "source_info": source_info,
            "offer_finder": offer,
            "finder_cap": dollars(limits_for(ctx).run_cap_micro_usd),
        },
    )


@router.post("/companies/add", response_class=HTMLResponse)
async def company_add(
    request: Request, ctx: ContextDep, templates: TemplatesDep, url: Annotated[str, Form()]
) -> Response:
    """Step 2: confirm with one API call and save the company as watched."""
    async with http_client(request) as http:
        result = await add_company(ctx, url, http, resolver=request.app.state.resolver)
    if result.ok and result.company_id is not None:
        # P-046: its jobs come in now, unless its site turned us away a moment ago (D-121).
        started = result.refused or refresh_manager(request).fetch_companies([result.company_id])
        target = f"/companies?tab=watched&added={result.company_id}" + ("" if started else "&queued=1")
        return go_to(request, target)
    return templates.TemplateResponse(
        request, "partials/company_check.html", {"result": result, "url": url, "source_info": source_info}
    )


@router.post("/companies/{company_id}/rename", response_class=HTMLResponse)
def company_rename(
    company_id: int,
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    name: Annotated[str, Form()] = "",
    update_jobs: Annotated[str, Form()] = "",
    tab: Annotated[str, Form()] = "watched",
) -> Response:
    """Change a company's display name, and optionally its jobs' and tracker entries' too."""
    tab = tab if tab in TABS else "watched"
    with ctx.session_factory() as session, session.begin():
        company = session.get(Company, company_id)
        if company is None:
            return HTMLResponse("That company is no longer in your list.", status_code=404)
        try:
            result = rename_company(session, company_id, name, update_jobs=bool(update_jobs))
        except InvalidInput as exc:
            context = {"c": company, "tab": tab, "error": str(exc), "value": name, "update_jobs": update_jobs}
            if not wants_partial(request):
                return templates.TemplateResponse(request, "partials/company_rename.html", context, 400)
            return templates.TemplateResponse(request, "partials/company_rename.html", context)
        counts = f"&jobs={result.jobs_updated}&apps={result.applications_updated}" if update_jobs else ""
    return go_to(request, f"/companies?tab={tab}&renamed={company_id}{counts}#rename-notice")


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
    if action in ("watch", "approve"):  # a discovered company: get its jobs now too (P-046)
        refresh_manager(request).fetch_companies([company_id])
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse("/companies", status_code=303)
