"""The setup wizard (FR-101): profiles, locations, sources and keys, scraper notice, cadence, email.

It writes `role_profiles.yaml` (profiles), `config.toml` (cadence, contact email), `.env` (keys)
and the per-source on/off switches. Saved keys are never sent back to the browser: the form only
says that one is saved. `/` sends a first-time visitor here until setup has been saved once.

Saving also gives each picked profile a saved search (P-020), turns on a keyed source whose key was
just pasted (P-025), and opens Search with the first picked profile applied (P-019).
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from employmentmaxxing.connectors.base import BaseConnector
from employmentmaxxing.connectors.plugins import scraper_policy
from employmentmaxxing.connectors.registry import REGISTRY
from employmentmaxxing.db.models import SavedSearch
from employmentmaxxing.errors import ConfigError
from employmentmaxxing.ingest.orchestrator import set_source_enabled, source_enabled
from employmentmaxxing.profiles import (
    REMOTE_LABELS,
    REMOTE_MODES,
    RoleProfile,
    load_profiles,
    save_profiles,
    starter_profiles,
)
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.saved_searches import NAME_LIMIT, create_saved, starter_query
from employmentmaxxing.settings_store import (
    apply_to_context,
    check_secrets,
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
KEY_FIELDS = (
    ("adzuna", "ADZUNA_APP_ID", "Adzuna app id"),
    ("adzuna", "ADZUNA_APP_KEY", "Adzuna app key"),
    ("usajobs", "USAJOBS_API_KEY", "USAJOBS API key"),
)
DEFAULT_SCRAPER_SITES = ("linkedin", "indeed")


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


def lacks_keys(cls: type[BaseConnector], secrets: dict[str, str]) -> bool:
    """A source that needs a key that isn't saved yet."""
    return any(not secrets.get(name) for name in cls.policy.needs_secrets)


def _form_context(ctx: AppContext, errors: list[str] | None = None) -> dict[str, Any]:
    with ctx.session_factory() as session:
        first_run = not setup_done(session)
        # P-025: on the first run, a source still waiting for its key starts unticked.
        sources: list[dict[str, Any]] = [
            {
                "cls": cls,
                "enabled": source_enabled(session, cls) and not (first_run and lacks_keys(cls, ctx.secrets)),
            }
            for cls in REGISTRY.values()
            if cls.kind != "scraper"  # the plugin has its own question, with its notice
        ]
        plugin_on = scraper_policy.acknowledged_at(session) is not None
    return {
        "active": "setup",
        "profiles_error": load_profiles(ctx.paths).error,
        "choices": _choices(ctx),
        "remote_labels": REMOTE_LABELS,
        # P-026: the company-board systems fold into one line; the job sites stay listed.
        "boards": [item for item in sources if item["cls"].kind == "ats"],
        "job_sites": [item for item in sources if item["cls"].kind != "ats"],
        "key_fields": [(source, name, label, name in ctx.secrets) for source, name, label in KEY_FIELDS],
        "signup": {cls.id: cls.policy.signup_url for cls in REGISTRY.values() if cls.policy.signup_url},
        # P-115: an interval of the user's own, set in Settings, is one of the choices.
        "cadences": sorted({*CADENCES, ctx.settings.refresh_interval_hours}),
        "refresh_interval_hours": ctx.settings.refresh_interval_hours,
        "contact_email": ctx.settings.contact_email or "",
        "locations": "",
        "remote": "keep",
        "removing": (),
        "scraper_notice": scraper_policy.NOTICE,
        "scraper_installed": scraper_policy.installed(),
        "scraper_on": plugin_on,
        "first_run": first_run,
        "errors": errors or [],
    }


def _keep_choices(context: dict[str, Any], form: FormData) -> None:
    """P-109: after a mistake the form shows everything as it was sent, not as it was saved."""
    chosen, sources = form.getlist("profiles"), form.getlist("sources")
    for row in context["choices"]:
        row["checked"] = row["profile"].id in chosen
    for item in (*context["boards"], *context["job_sites"]):
        item["enabled"] = item["cls"].id in sources
    for name in ("contact_email", "locations", "remote"):
        context[name] = str(form.get(name) or "")
    context["scraper_on"] = form.get("scraper") == "on"
    context["removing"] = [name for _, name, _ in KEY_FIELDS if form.get(f"remove_{name}")]
    hours = str(form.get("refresh_interval_hours") or "")
    if hours in {str(choice) for choice in context["cadences"]}:
        context["refresh_interval_hours"] = int(hours)
    if any(str(form.get(name) or "").strip() for _, name, _ in KEY_FIELDS):
        context["errors"].append("Paste your keys again too: for safety, the page doesn't show them back.")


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
            check_secrets(keys)  # P-110: checked before anything is saved
            settings = save_settings(ctx.paths, {"contact_email": email, "refresh_interval_hours": cadence})
            secrets = save_secrets(ctx.paths, keys) if keys else None
            save_profiles(ctx.paths, profiles)
        except ConfigError as exc:
            errors.append(_plain(str(exc)))
        else:
            apply_to_context(ctx, settings, secrets)
            enabled = {str(v) for v in form.getlist("sources")} | _just_keyed(ctx, keys)
            with ctx.session_factory() as session, session.begin():
                for source_id, cls in REGISTRY.items():
                    if cls.kind != "scraper":
                        set_source_enabled(session, source_id, source_id in enabled)
                _apply_scraper_choice(session, form.get("scraper") == "on", ctx.clock.now())
                _starter_searches(session, profiles, chosen, ctx.clock.now())
                mark_setup_done(session)
            target = _landing(profiles, chosen)
            if wants_partial(request):
                return Response(status_code=204, headers={"HX-Redirect": target})
            return RedirectResponse(target, status_code=303)
    context = _form_context(ctx, errors)
    _keep_choices(context, form)
    template = "partials/setup_form.html" if wants_partial(request) else "pages/setup.html"
    return templates.TemplateResponse(
        request, template, context, status_code=200 if wants_partial(request) else 400
    )


def _build_profiles(
    ctx: AppContext, chosen: list[str], locations_text: str, remote: str, errors: list[str]
) -> list[RoleProfile]:
    """The user's profiles plus chosen starters; checked = enabled; locations/remote applied to checked."""
    loaded = load_profiles(ctx.paths)
    if loaded.error:  # P-097: saving would replace the file, and with it every profile in it
        errors.append("Nothing was saved: your profiles file has to be fixed first.")
        return []
    own = list(loaded.profiles) if loaded.is_user_file else []
    have = {p.id for p in own}
    extra = [p for p in starter_profiles() if p.id in chosen and p.id not in have]
    if BLANK_ID in chosen and BLANK_ID not in have:
        extra.append(RoleProfile(id=BLANK_ID, name="My profile"))
    if not chosen:
        errors.append("Pick at least one role profile (or the blank one) so there's something to look for.")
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


def _just_keyed(ctx: AppContext, keys: dict[str, str | None]) -> set[str]:
    """P-025: sources whose key was pasted in this save and that now have every key they need."""
    typed = {name for name, value in keys.items() if value}
    return {
        source_id
        for source_id, cls in REGISTRY.items()
        if typed & set(cls.policy.needs_secrets) and not lacks_keys(cls, ctx.secrets)
    }


def _starter_searches(
    session: Session, profiles: list[RoleProfile], chosen: list[str], now: datetime
) -> None:
    """P-020: a saved search for each picked profile that has none, so Today, Triage and Saved
    searches have something to show: its Strong and Good jobs from the last two weeks."""
    have = set(session.scalars(select(SavedSearch.profile_id)))
    for profile in profiles:
        query = starter_query(profile)
        if profile.id in chosen and profile.id not in have and query is not None:
            create_saved(session, profile.name[:NAME_LIMIT], query, now)


def _landing(profiles: list[RoleProfile], chosen: list[str]) -> str:
    """P-019: Search with the first picked profile applied, so the first results are about the job."""
    by_id = {p.id: p for p in profiles}
    first = next((by_id[i] for i in chosen if i in by_id and starter_query(by_id[i])), None)
    params = {"welcome": "1"} | ({"profile": first.id} if first else {})
    return f"/search?{urlencode(params)}"


def _apply_scraper_choice(session: Session, wanted: bool, now: datetime) -> None:
    """Step 4: ticking the box (shown with the notice) acknowledges it and turns on LinkedIn and
    Indeed; leaving it unticked turns every scraper site off. Not installed: nothing changes."""
    if not scraper_policy.installed():
        return
    if wanted:
        if scraper_policy.acknowledged_at(session) is None:
            scraper_policy.acknowledge(session, now)
            for site in DEFAULT_SCRAPER_SITES:
                set_source_enabled(session, site, True)
        return
    scraper_policy.withdraw(session)
    for source_id, cls in REGISTRY.items():
        if cls.kind == "scraper":
            set_source_enabled(session, source_id, False)


def _plain(message: str) -> str:
    """ConfigError text for people ("contact_email doesn't..." -> "Your email doesn't...")."""
    text = message.replace("contact_email", "your email")
    return text[:1].upper() + text[1:]
