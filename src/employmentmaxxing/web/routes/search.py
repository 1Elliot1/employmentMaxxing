"""Search page, job detail page, job state actions and demo loading (FR-603..606, FR-701, FR-102)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Annotated
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.contacts import REFERRALS, summaries
from employmentmaxxing.db.models import Job, Posting, SavedSearch
from employmentmaxxing.demo import load_demo
from employmentmaxxing.errors import NotFound
from employmentmaxxing.hiring_patterns import job_lines
from employmentmaxxing.ingest.orchestrator import source_enabled
from employmentmaxxing.jobs import DISMISS_REASONS, load_detail, mark_seen, set_state
from employmentmaxxing.normalize.geo import metros
from employmentmaxxing.pay import pay_hint
from employmentmaxxing.profiles import ProfilesResult, load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import last_full_refresh
from employmentmaxxing.search.filters import (
    EMPLOYMENT_TYPES,
    POSTED_WITHIN_DAYS,
    SENIORITIES,
    SearchFilters,
    parse_filters,
)
from employmentmaxxing.search.service import matching_ids, run_search
from employmentmaxxing.settings_store import company_blocklist, setup_done
from employmentmaxxing.sources_meta import source_info
from employmentmaxxing.tracker.service import application_for_job, tracked_jobs
from employmentmaxxing.web.cards import build_card, posted_badge, refresh_note, salary_text, source_links
from employmentmaxxing.web.deps import get_context, get_templates, refresh_state
from employmentmaxxing.web.job_actions import actions_context

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
LAST_PROFILE_COOKIE = "em_search_profile"  # P-019: the role profile last picked on Search
LAST_PROFILE_DAYS = 365

POSTED_LABELS = {
    "1d": "Past 24 hours",
    "3d": "Past 3 days",
    "7d": "Past week",
    "14d": "Past 2 weeks",
    "30d": "Past month",
    "any": "Any time",
}
SORT_LABELS = {
    "newest": "Newest",
    "score": "Real Job Score",
    "relevance": "Best match",
    "salary": "Highest pay",
}


def wants_partial(request: Request) -> bool:
    """HTMX swap requests get a fragment; history restores and normal loads get the full page."""
    return (
        request.headers.get("hx-request") == "true"
        and request.headers.get("hx-history-restore-request") != "true"
    )


def go_to(request: Request, target: str) -> Response:
    """Send the browser to `target` after a change. When that's the page it's already on, it is loaded
    again: going to the same address with a "#part" only scrolls, and would show the old page (P-102)."""
    if not wants_partial(request):
        return RedirectResponse(target, status_code=303)
    here, there = urlsplit(request.headers.get("hx-current-url", "")), urlsplit(target)
    if (here.path, here.query) == (there.path, there.query):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return Response(status_code=204, headers={"HX-Redirect": target})


def blocklist(ctx: AppContext) -> tuple[str, ...]:
    """Companies the user never wants to see (Settings, FR-602)."""
    with ctx.session_factory() as session:
        return company_blocklist(session)


def timezone_for(ctx: AppContext) -> tzinfo:
    """The user's time zone (settings, else the computer's)."""
    return ctx.timezone()


@dataclass(frozen=True)
class SavedView:
    """The banner shown when Search was opened from a saved search (FR-606)."""

    name: str
    new_count: int | None


def _new_since(raw: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _from_saved(request: Request) -> str:
    """What the links to other pages of a saved search carry along, so "New" stays right (P-118)."""
    kept = {name: request.query_params.get(name) for name in ("saved", "new_since")}
    return "".join(f"&{urlencode({name: value})}" for name, value in kept.items() if value)


def _saved_view(
    session: Session,
    raw_id: str | None,
    new_since: datetime | None,
    *,
    filters: SearchFilters,
    now: datetime,
    tz: tzinfo,
    profiles: ProfilesResult,
    blocked: tuple[str, ...],
) -> SavedView | None:
    """The saved-search banner, with how many matching jobs were found since the last visit."""
    if not raw_id or not raw_id.isdigit():
        return None
    saved = session.get(SavedSearch, int(raw_id))
    if saved is None:
        return None
    count = None
    if new_since is not None:
        count = len(
            matching_ids(
                session,
                filters.with_page(1),
                now=now,
                tz=tz,
                profiles=profiles,
                blocklist=blocked,
                first_seen_after=new_since,
            )
        )
    return SavedView(saved.name, count)


@router.get("/", include_in_schema=False)
def index(ctx: ContextDep) -> RedirectResponse:
    """The home page is Today (ROADMAP item 6); the very first visit goes to the setup wizard (FR-101)."""
    with ctx.session_factory() as session:
        first_visit = not setup_done(session) and not ctx.paths.role_profiles_path.exists()
    return RedirectResponse("/setup" if first_visit else "/today", status_code=307)


def _welcome(request: Request, session: Session) -> str:
    """What the note after Setup says about the first refresh (P-007).

    `running` when one is under way, `soon` when the scheduler will start it on its next tick (it
    treats "never refreshed" as due), otherwise `manual`: the user presses Refresh now."""
    if refresh_state(request).running:
        return "running"
    if getattr(request.app.state, "scheduler_enabled", False) and last_full_refresh(session) is None:
        return "soon"
    return "manual"


def _remembered_profile(request: Request, profiles: ProfilesResult) -> str | None:
    """The profile last picked on Search, if it still exists and is on."""
    wanted = request.cookies.get(LAST_PROFILE_COOKIE)
    return wanted if wanted and any(p.id == wanted and p.enabled for p in profiles.profiles) else None


def _remember_profile(request: Request, response: Response, filters: SearchFilters) -> None:
    """P-019: picking a profile (or "Any") on Search is remembered for the next plain visit."""
    if "profile" not in request.query_params:
        return
    if filters.profile:
        response.set_cookie(
            LAST_PROFILE_COOKIE,
            filters.profile,
            max_age=LAST_PROFILE_DAYS * 24 * 3600,
            path="/search",
            httponly=True,
            samesite="strict",
        )
    elif request.cookies.get(LAST_PROFILE_COOKIE):
        response.delete_cookie(LAST_PROFILE_COOKIE, path="/search", httponly=True, samesite="strict")


@router.get("/search", response_class=HTMLResponse)
def search_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Search with filters; HTMX requests get just the results.

    A plain visit (the nav link, no filters at all) opens with the profile last picked here."""
    profiles = load_profiles(ctx.paths)
    if not request.query_params and not wants_partial(request):
        remembered = _remembered_profile(request, profiles)
        if remembered is not None:
            return RedirectResponse(f"/search?{urlencode({'profile': remembered})}", status_code=303)
    filters = parse_filters({key: request.query_params.getlist(key) for key in request.query_params})
    now, tz = ctx.clock.now(), timezone_for(ctx)
    blocked = blocklist(ctx)
    with ctx.session_factory() as session:
        result = run_search(session, filters, now=now, tz=tz, profiles=profiles, blocklist=blocked)
        cards = [
            build_card(job, result.postings[job.id], result.states.get(job.id, "new"), now, tz)
            for job in result.jobs
        ]
        tracked = tracked_jobs(session, [card.id for card in cards])
        new_since = _new_since(request.query_params.get("new_since"))
        if new_since is not None:  # opened from a saved search: New = found since the last visit
            for card, job in zip(cards, result.jobs, strict=True):
                card.extra["new"] = job.first_seen_at > new_since
        saved_view = _saved_view(
            session,
            request.query_params.get("saved"),
            new_since,
            filters=filters,
            now=now,
            tz=tz,
            profiles=profiles,
            blocked=blocked,
        )
        total_jobs = session.scalar(select(func.count()).select_from(Job)) or 0
        sources_on = total_jobs > 0 or any(source_enabled(session, cls) for cls in REGISTRY.values())
        known_sources = sorted(session.scalars(select(Posting.source).distinct()))
        welcome = _welcome(request, session) if request.query_params.get("welcome") else None
    context = {
        "active": "search",
        "welcome": welcome,
        "filters": filters,
        "result": result,
        "cards": cards,
        "total_jobs": total_jobs,
        "profiles": profiles,
        "posted_labels": POSTED_LABELS,
        "sort_labels": SORT_LABELS,
        "employment_types": EMPLOYMENT_TYPES,
        "seniorities": SENIORITIES,
        "sources": [source_info(s) for s in known_sources],
        "metros": list(metros()),
        "dismiss_reasons": DISMISS_REASONS,
        "posted_choices": list(POSTED_WITHIN_DAYS),
        "tracked_apps": tracked,
        "sources_on": sources_on,
        "saved_view": saved_view,
        "from_saved": _from_saved(request),
        "hidden_companies": blocked,
    }
    template = "partials/results.html" if wants_partial(request) else "pages/search.html"
    response = templates.TemplateResponse(request, template, context)
    response.headers["Vary"] = "HX-Request"
    _remember_profile(request, response, filters)
    return response


def back_link(request: Request) -> str:
    """P-022: "Back to search" returns to the search the job was opened from, filters and all.

    Only a same-site /search referrer counts; anything else is plain /search."""
    referrer = urlsplit(request.headers.get("referer") or "")
    if referrer.netloc != request.url.netloc or referrer.path != "/search" or not referrer.query:
        return "/search"
    return f"/search?{referrer.query}"


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(job_id: int, request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Job detail (FR-701). Opening it marks the job seen (FR-606)."""
    now, tz = ctx.clock.now(), timezone_for(ctx)
    with ctx.session_factory() as session, session.begin():
        try:
            detail = load_detail(session, job_id)
        except NotFound:
            return templates.TemplateResponse(
                request,
                "pages/error.html",
                {"status_code": 404, "message": "That job isn't in your list any more.", "details": None},
                status_code=404,
            )
        mark_seen(session, job_id, now)
        context = {
            "active": "search",
            "detail": detail,
            "job": detail.job,
            "posted": posted_badge(detail.job, now, tz),
            "salary": salary_text(detail.job),
            "pay_hint": pay_hint(session, detail.job, load_profiles(ctx.paths).profiles, now),
            "hiring": job_lines(session, detail.job, tz),
            "people": summaries(session, [detail.job.company_id or 0]).get(detail.job.company_id or 0),
            "referrals": REFERRALS,
            "sources": source_links(detail.postings),
            "source_info": source_info,
            "dismiss_reasons": DISMISS_REASONS,
            "board_url": detail.board_url,
            "refresh_note": refresh_note(detail.job, now),
            "tracked": application_for_job(session, job_id),
            "back_to": back_link(request),
        }
        return templates.TemplateResponse(request, "pages/job.html", context)


@router.post("/jobs/{job_id}/state", response_class=HTMLResponse)
def job_state(
    job_id: int,
    request: Request,
    ctx: ContextDep,
    templates: TemplatesDep,
    state: Annotated[str, Form()],
    reason: Annotated[str | None, Form()] = None,
    where: Annotated[str, Form()] = "card",
) -> Response:
    """Save, dismiss (with an optional reason) or reset a job; returns the updated action bar.

    Saving also puts the job in the tracker as "saved" (FR-901)."""
    with ctx.session_factory() as session, session.begin():
        try:
            set_state(session, job_id, state, ctx.clock.now(), reason or None)
        except NotFound:
            return HTMLResponse("That job no longer exists.", status_code=404)
        except ValueError:
            return HTMLResponse("Unknown action.", status_code=400)
        session.flush()
        context = actions_context(session, job_id, where)
    if not wants_partial(request):
        return RedirectResponse(f"/jobs/{job_id}", status_code=303)
    return templates.TemplateResponse(request, "partials/job_actions.html", context)


@router.post("/demo/load")
def demo_load(request: Request, ctx: ContextDep) -> Response:
    """'Load sample data' (FR-102). It opens on every sample job, whatever profile Search remembers:
    an explicit (default) sort skips the remembered-profile redirect and leaves the memory alone."""
    load_demo(ctx)
    target = "/search?sort=newest"
    if request.headers.get("hx-request") == "true":
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)
