"""Role profile editor (FR-103): a form per profile, plus the whole file as YAML.

Everything is validated with the same parser the app loads profiles with, so a bad edit shows a
plain-language error and leaves `role_profiles.yaml` untouched. Until the user has a file, the
bundled starters are shown and the first save creates it.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.datastructures import FormData
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from employmentmaxxing.domain import EmploymentType, Seniority
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.profiles import (
    REMOTE_LABELS,
    REMOTE_MODES,
    REMOTE_SCOPES,
    ProfilesResult,
    RoleProfile,
    dump_profiles,
    load_profiles,
    parse_profile,
    profile_to_dict,
    save_profiles,
    save_profiles_text,
)
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import searches_by_profile
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]

LIST_FIELDS = ("title_any", "title_exclude", "keywords_any", "keywords_exclude", "locations")
SOURCE_LISTS = (
    ("api_queries", "Search terms for job APIs (Adzuna, USAJOBS, Himalayas, Jobicy)"),
    ("himalayas_queries", "Himalayas searches"),
    ("remotive_categories", "Remotive categories (e.g. writing, marketing, devops)"),
    ("jobicy_industries", "Jobicy industries (e.g. copywriting, marketing, cybersecurity)"),
    ("wwr_categories", "We Work Remotely categories (e.g. sales-and-marketing, all-other)"),
    ("usajobs_category_codes", "USAJOBS job series codes (e.g. 1082)"),
    ("workday_search_terms", "Workday board searches"),
)
SENIORITY_LABELS = {
    "intern": "Intern",
    "entry": "Entry level",
    "mid": "Mid level",
    "senior": "Senior",
    "lead_plus": "Lead, manager and above",
}


def _done(request: Request, to: str = "/profiles") -> Response:
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": to})
    return RedirectResponse(to, status_code=303)


def _editable(ctx: AppContext) -> tuple[ProfilesResult, list[RoleProfile]]:
    loaded = load_profiles(ctx.paths)
    return loaded, list(loaded.profiles)


@router.get("/profiles", response_class=HTMLResponse)
def profiles_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Every profile with a short summary."""
    loaded = load_profiles(ctx.paths)
    with ctx.session_factory() as session:
        used_by = searches_by_profile(session)
    return templates.TemplateResponse(
        request,
        "pages/profiles.html",
        {
            "active": "profiles",
            "loaded": loaded,
            "used_by": used_by,
            "seniority_labels": SENIORITY_LABELS,
            "remote_labels": REMOTE_LABELS,
        },
    )


@router.get("/profiles/yaml", response_class=HTMLResponse)
def profiles_yaml(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """The whole file as text (the bundled starters until the user has a file)."""
    loaded = load_profiles(ctx.paths)
    text = dump_profiles(loaded.profiles)
    if loaded.is_user_file:  # shown even when it isn't valid UTF-8, so it can be fixed here
        text = loaded.path.read_text(encoding="utf-8", errors="replace")
    return templates.TemplateResponse(
        request, "pages/profiles_yaml.html", {"active": "profiles", "text": text, "error": loaded.error}
    )


@router.post("/profiles/yaml", response_class=HTMLResponse)
async def profiles_yaml_save(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Save hand-edited YAML if it's valid; otherwise show why and keep the old file."""
    text = str((await request.form()).get("text") or "")
    try:
        save_profiles_text(ctx.paths, text)
    except ConfigError as exc:
        return templates.TemplateResponse(
            request,
            "pages/profiles_yaml.html",
            {"active": "profiles", "text": text, "error": f"Not saved: {exc}"},
            status_code=200 if wants_partial(request) else 400,  # HTMX shows only a 200 (P-106)
        )
    return _done(request)


@router.get("/profiles/new", response_class=HTMLResponse)
def profile_new(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """An empty form."""
    blank = RoleProfile(id="", name="", remote="any", remote_scope="any")
    return _form(request, templates, profile_to_dict(blank), is_new=True)


@router.get("/profiles/{profile_id}", response_class=HTMLResponse)
def profile_edit(profile_id: str, request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """The form for one profile."""
    profile = load_profiles(ctx.paths).get(profile_id)
    if profile is None:
        return HTMLResponse("That profile doesn't exist.", status_code=404)
    return _form(request, templates, profile_to_dict(profile), is_new=False)


@router.post("/profiles/{profile_id}", response_class=HTMLResponse)
async def profile_save(
    profile_id: str, request: Request, ctx: ContextDep, templates: TemplatesDep
) -> Response:
    """Create (`/profiles/new`) or update one profile."""
    loaded, profiles = _editable(ctx)
    is_new = profile_id == "new"
    form = await request.form()
    data, errors = _from_form(form)
    existing = None if is_new else loaded.get(profile_id)
    if not is_new and existing is None:
        return HTMLResponse("That profile doesn't exist.", status_code=404)
    if existing is not None:
        data["id"] = existing.id
        data["sources"] = {**existing.sources, **data["sources"]}  # keep keys the form doesn't show
    elif not data["id"]:
        data["id"] = _slug(str(data["name"]))
    if loaded.error:
        errors.append("Your profiles file has an error. Fix it in the YAML editor first.")
    if is_new and any(p.id == data["id"] for p in profiles):
        errors.append(f"There is already a profile with the id {data['id']!r}.")
    if not errors:
        try:
            profile = parse_profile(data)
            updated = [profile if p.id == profile.id else p for p in profiles]
            if is_new:
                updated.append(profile)
            save_profiles(ctx.paths, updated)
        except ConfigError as exc:
            errors.append(str(exc))
        else:
            return _done(request)
    return _form(request, templates, data, is_new=is_new, errors=errors)


@router.post("/profiles/{profile_id}/{action}", response_class=HTMLResponse)
def profile_action(profile_id: str, action: str, request: Request, ctx: ContextDep) -> Response:
    """Turn a profile on or off, or delete it."""
    loaded, profiles = _editable(ctx)
    if loaded.error:
        return HTMLResponse("Fix the profiles file first (Profiles → Edit as YAML).", status_code=409)
    target = loaded.get(profile_id)
    if target is None:
        return HTMLResponse("That profile doesn't exist.", status_code=404)
    if action == "toggle":
        profiles = [replace(p, enabled=not p.enabled) if p.id == profile_id else p for p in profiles]
    elif action == "delete":
        profiles = [p for p in profiles if p.id != profile_id]
    else:
        return HTMLResponse("Unknown action.", status_code=400)
    save_profiles(ctx.paths, profiles)
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse("/profiles", status_code=303)


def _form(
    request: Request,
    templates: Jinja2Templates,
    data: dict[str, Any],
    *,
    is_new: bool,
    errors: list[str] | None = None,
) -> Response:
    context = {
        "active": "profiles",
        "data": data,
        "is_new": is_new,
        "errors": errors or [],
        "list_fields": LIST_FIELDS,
        "source_lists": SOURCE_LISTS,
        "seniority_labels": SENIORITY_LABELS,
        "seniorities": [s.value for s in Seniority],
        "employment_types": [t.value for t in EmploymentType if t.value != "unknown"],
        "remote_modes": REMOTE_MODES,
        "remote_labels": REMOTE_LABELS,
        "remote_scopes": REMOTE_SCOPES,
    }
    return templates.TemplateResponse(
        request,
        "pages/profile_edit.html",
        context,
        status_code=400 if errors and not wants_partial(request) else 200,
    )


def _from_form(form: FormData) -> tuple[dict[str, Any], list[str]]:
    """Form fields -> the mapping `parse_profile` validates. Number problems become messages."""
    errors: list[str] = []

    def lines(name: str) -> list[str]:
        return [line.strip() for line in str(form.get(name) or "").splitlines() if line.strip()]

    def number(name: str, label: str) -> int | None:
        text = str(form.get(name) or "").strip().replace(",", "")
        if not text:
            return None
        if not text.isdigit():
            errors.append(f"{label} must be a whole number, or left empty.")
            return None
        return int(text)

    # Only fields the form actually sent change; anything else in `sources` is kept as it was.
    sources: dict[str, Any] = {
        key: lines(f"sources.{key}") for key, _label in SOURCE_LISTS if f"sources.{key}" in form
    }
    if "sources.adzuna_category" in form:
        sources["adzuna_category"] = str(form.get("sources.adzuna_category") or "").strip() or None
    if form.get("sources.shown"):  # an unticked checkbox sends nothing, so the form says it was shown
        sources["problogger"] = form.get("sources.problogger") == "on"
        sources["superpath"] = form.get("sources.superpath") == "on"
        sources["hackernews"] = form.get("sources.hackernews") == "on"
    data: dict[str, Any] = {
        "id": str(form.get("id") or "").strip(),
        "name": str(form.get("name") or "").strip(),
        "enabled": form.get("enabled") == "on",
        **{field: lines(field) for field in LIST_FIELDS},
        "seniority_exclude": [str(v) for v in form.getlist("seniority_exclude")],
        "employment_types": [str(v) for v in form.getlist("employment_types")],
        "max_years_required": number("max_years_required", "Most years of experience"),
        "min_salary": number("min_salary", "Minimum salary"),
        "remote": str(form.get("remote") or "any"),
        "remote_scope": str(form.get("remote_scope") or "any"),
        "sources": sources,
    }
    if not data["name"]:
        errors.append("Give the profile a name.")
    return data, errors


def _slug(name: str) -> str:
    """ "Copywriting & Content" -> "copywriting-content"."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "profile"
