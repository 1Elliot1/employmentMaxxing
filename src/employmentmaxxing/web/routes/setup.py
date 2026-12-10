"""The setup wizard (FR-101): profiles, locations, sources and keys, scraper notice, cadence, email.

It writes `role_profiles.yaml` (profiles), `config.toml` (cadence, contact email), `.env` (keys)
and the per-source on/off switches. Saved keys are never sent back to the browser: the form only
says that one is saved. `/` sends a first-time visitor here until setup has been saved once.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.ingest.orchestrator import set_source_enabled, source_enabled
from employmentmaxxing.profiles import (
    REMOTE_MODES,
    RoleProfile,
    load_profiles,
    save_profiles,
    starter_profiles,
)
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.settings_store import (
    apply_to_context,
    mark_setup_done,
    save_secrets,
    save_settings,
    setup_done,
)
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]

BLANK_ID = "my-profile"
CADENCES = (3, 6, 12, 24)
REMOTE_LABELS = {
    "remote_only": "Remote only",
    "remote_or_hybrid": "Remote or hybrid",
    "onsite_ok": "Remote, hybrid or on-site in my locations",
    "any": "Anything",
}
KEY_FIELDS = (
    ("adzuna", "ADZUNA_APP_ID", "Adzuna app id"),
    ("adzuna", "ADZUNA_APP_KEY", "Adzuna app key"),
    ("usajobs", "USAJOBS_API_KEY", "USAJOBS API key"),
)
SCRAPER_NOTICE = (
    "This optional plugin reads public, logged-out job listings from LinkedIn, Indeed and similar sites. "
    "Those sites' terms prohibit automated access, and they may block your IP address temporarily. "
    "EmploymentMaxxing never uses your accounts or passwords. Use it sparingly, for personal job "
    "searching only. You can turn it off at any time."
)


def _choices(ctx: AppContext) -> list[dict[str, Any]]:
    """Every profile the wizard offers: the user's own (checked when enabled), then unused starters."""
    loaded = load_profiles(ctx.paths)
    own = list(loaded.profiles) if loaded.is_user_file else []
    have = {p.id for p in own}
    rows = [{"profile": p, "checked": p.enabled, "own": True} for p in own]
    rows += [{"profile": p, "checked": False, "own": False} for p in starter_profiles() if p.id not in have]
    if BLANK_ID not in have:
        rows.append(
            {
                "profile": RoleProfile(id=BLANK_ID, name="A blank profile I'll fill in"),
                "checked": False,
                "own": False,
            }
        )
    return rows


def _form_context(ctx: AppContext, errors: list[str] | None = None, **values: Any) -> dict[str, Any]:
    with ctx.session_factory() as session:
        sources = [{"cls": cls, "enabled": source_enabled(session, cls)} for cls in REGISTRY.values()]
        first_run = not setup_done(session)
    return {
        "active": "setup",
        "choices": _choices(ctx),
        "remote_labels": REMOTE_LABELS,
        "sources": sources,
        "key_fields": [(source, name, label, name in ctx.secrets) for source, name, label in KEY_FIELDS],
        "signup": {cls.id: cls.policy.signup_url for cls in REGISTRY.values() if cls.policy.signup_url},
        "cadences": CADENCES,
        "refresh_interval_hours": ctx.settings.refresh_interval_hours,
        "contact_email": values.get("contact_email", ctx.settings.contact_email or ""),
        "locations": values.get("locations", ""),
        "scraper_notice": SCRAPER_NOTICE,
        "first_run": first_run,
        "errors": errors or [],
    }


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """The wizard, pre-filled with the current setup."""
    return templates.TemplateResponse(request, "pages/setup.html", _form_context(ctx))


@router.post("/setup", response_class=HTMLResponse)
async def setup_save(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Save everything in one go; any problem re-shows the form with plain-language errors."""
    form = await request.form()
    chosen = [str(v) for v in form.getlist("profiles")]
    locations_text = str(form.get("locations") or "")
    email = str(form.get("contact_email") or "").strip()
    errors: list[str] = []
    profiles = _build_profiles(ctx, chosen, locations_text, str(form.get("remote") or "keep"), errors)
    try:
        cadence = int(str(form.get("refresh_interval_hours") or ctx.settings.refresh_interval_hours))
    except ValueError:
        cadence, errors = ctx.settings.refresh_interval_hours, [*errors, "Pick how often to refresh."]
    keys: dict[str, str | None] = {}
    for _source, name, _label in KEY_FIELDS:
        typed = str(form.get(name) or "").strip()
        if typed:
            keys[name] = typed
        elif form.get(f"remove_{name}"):
            keys[name] = None
    if not errors:
        try:
            settings = save_settings(ctx.paths, {"contact_email": email, "refresh_interval_hours": cadence})
            secrets = save_secrets(ctx.paths, keys) if keys else None
            save_profiles(ctx.paths, profiles)
        except ConfigError as exc:
            errors.append(_plain(str(exc)))
        else:
            apply_to_context(ctx, settings, secrets)
            enabled = {str(v) for v in form.getlist("sources")}
            with ctx.session_factory() as session, session.begin():
                for source_id in REGISTRY:
                    set_source_enabled(session, source_id, source_id in enabled)
                mark_setup_done(session)
            if wants_partial(request):
                return Response(status_code=204, headers={"HX-Redirect": "/search?welcome=1"})
            return RedirectResponse("/search?welcome=1", status_code=303)
    context = _form_context(ctx, errors, contact_email=email, locations=locations_text)
    for row in context["choices"]:
        row["checked"] = row["profile"].id in chosen
    template = "partials/setup_form.html" if wants_partial(request) else "pages/setup.html"
    return templates.TemplateResponse(
        request, template, context, status_code=200 if wants_partial(request) else 400
    )


def _build_profiles(
    ctx: AppContext, chosen: list[str], locations_text: str, remote: str, errors: list[str]
) -> list[RoleProfile]:
    """The user's profiles plus chosen starters; checked = enabled; locations/remote applied to checked."""
    loaded = load_profiles(ctx.paths)
    own = list(loaded.profiles) if loaded.is_user_file else []
    have = {p.id for p in own}
    extra = [p for p in starter_profiles() if p.id in chosen and p.id not in have]
    if BLANK_ID in chosen and BLANK_ID not in have:
        extra.append(RoleProfile(id=BLANK_ID, name="My profile"))
    if not chosen:
        errors.append(
            "Pick at least one role profile (or the blank one) so EmploymentMaxxing knows what to look for."
        )
    places = tuple(dict.fromkeys(p.strip() for p in re.split(r"[;\n]", locations_text) if p.strip()))
    if remote != "keep" and remote not in REMOTE_MODES:
        errors.append("Pick a remote preference from the list.")
        remote = "keep"
    result = []
    for profile in [*own, *extra]:
        picked = profile.id in chosen
        updated = replace(profile, enabled=picked)
        if picked and places:
            updated = replace(updated, locations=places)
        if picked and remote != "keep":
            updated = replace(updated, remote=remote)
        result.append(updated)
    return result


def _plain(message: str) -> str:
    """ConfigError text for people ("contact_email doesn't..." -> "Your email doesn't...")."""
    text = message.replace("contact_email", "your email")
    return text[:1].upper() + text[1:]
