"""The Settings page (FR-1103, FR-105): data folder, backups and restore, setup export/import,
job export, preferences (time zone, reminder days, theme, refresh, email digest) and
"Delete all data" with typed confirmation (AT-PRIV-02)."""

from __future__ import annotations

import json
from typing import Annotated, Any, cast
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile

from employmentmaxxing.data_admin import (
    CONFIRM_WORDS,
    create_backup,
    delete_all_data,
    export_jobs_csv,
    export_setup,
    import_setup,
    list_backups,
    restore_backup,
)
from employmentmaxxing.demo import demo_loaded, remove_demo, sample_job_ids
from employmentmaxxing.errors import ConfigError, InvalidInput, NotFound
from employmentmaxxing.ingest.refresh_manager import RefreshManager
from employmentmaxxing.notify.mailer import PASSWORD_KEY
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.settings_store import apply_to_context, save_secrets, save_settings
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
MAX_SETUP_BYTES = 2 * 1024 * 1024
COMMON_ZONES = (
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Phoenix",
    "America/Los_Angeles",
    "America/Anchorage",
    "Pacific/Honolulu",
    "America/Toronto",
    "America/Vancouver",
    "Europe/London",
    "Europe/Dublin",
    "Europe/Berlin",
    "Europe/Paris",
    "Asia/Kolkata",
    "Asia/Singapore",
    "Asia/Tokyo",
    "Australia/Sydney",
    "UTC",
)
INT_FIELDS = (
    "refresh_interval_hours",
    "followup_days",
    "ghost_after_days",
    "stale_after_days",
    "daily_goal",
    "digest_min_score",
    "smtp_port",
    "scraper_min_interval_hours",
)
TEXT_FIELDS = (
    "timezone",
    "theme",
    "digest_time",
    "digest_to",
    "smtp_host",
    "smtp_security",
    "smtp_username",
    "smtp_from",
)


def _manager(request: Request) -> RefreshManager:
    return cast(RefreshManager, request.app.state.refresh_manager)


def _context(ctx: AppContext, **extra: Any) -> dict[str, Any]:
    zones = list(COMMON_ZONES)
    if ctx.settings.timezone not in ("local", "", *zones):
        zones.insert(0, ctx.settings.timezone)
    return {
        "active": "settings",
        "s": ctx.settings,
        "data_dir": ctx.paths.data_dir,
        "backups": list_backups(ctx),
        "zones": zones,
        "password_set": bool(ctx.secrets.get(PASSWORD_KEY)),
        "confirm_words": CONFIRM_WORDS,
        "sample_jobs": _sample_jobs(ctx),
        "notice": None,
        "problem": None,
        **extra,
    }


def _sample_jobs(ctx: AppContext) -> int | None:
    """How many sample jobs there are, or None when no sample data was loaded."""
    with ctx.session_factory() as session:
        count = len(sample_job_ids(session))
        return count if count or demo_loaded(session) else None


def _render(request: Request, templates: Jinja2Templates, ctx: AppContext, **extra: Any) -> Response:
    template = "partials/settings_body.html" if wants_partial(request) else "pages/settings.html"
    status = 400 if extra.get("problem") and not wants_partial(request) else 200
    return templates.TemplateResponse(request, template, _context(ctx, **extra), status_code=status)


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Everything about your data and preferences."""
    return templates.TemplateResponse(request, "pages/settings.html", _context(ctx))


@router.post("/settings/preferences", response_class=HTMLResponse)
async def save_preferences(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Save the preferences form (validated as a whole; nothing changes if any value is wrong)."""
    form = await request.form()
    updates: dict[str, Any] = {}
    try:
        for name in INT_FIELDS:
            raw = str(form.get(name) or "").strip()
            if raw:
                if not raw.isdigit():
                    raise ConfigError(f"{name.replace('_', ' ')} must be a whole number")
                updates[name] = int(raw)
        for name in TEXT_FIELDS:
            if name in form:
                updates[name] = str(form.get(name) or "").strip()
        updates["digest_enabled"] = form.get("digest_enabled") == "on"
        if (
            updates.get("timezone")
            and updates["timezone"] != "local"
            and updates["timezone"] not in available_timezones()
        ):
            raise ConfigError(f"unknown time zone {updates['timezone']!r}")
        settings = save_settings(ctx.paths, updates)
        password = str(form.get("smtp_password") or "").replace(" ", "")
        secrets = None
        if password:
            secrets = save_secrets(ctx.paths, {PASSWORD_KEY: password})
        elif form.get("remove_smtp_password"):
            secrets = save_secrets(ctx.paths, {PASSWORD_KEY: None})
    except ConfigError as exc:
        return _render(request, templates, ctx, problem=f"Nothing was saved: {exc}.")
    apply_to_context(ctx, settings, secrets)
    return _render(request, templates, ctx, notice="Saved. New settings are in effect now.")


@router.post("/settings/backup", response_class=HTMLResponse)
def backup_now(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Back up now."""
    info = create_backup(ctx)
    return _render(request, templates, ctx, notice=f"Backup saved: {info.name}.")


@router.post("/settings/restore/{name}", response_class=HTMLResponse)
def restore(name: str, request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Restore a backup (the current state is backed up first)."""
    if _manager(request).is_running():
        return _render(
            request, templates, ctx, problem="A refresh is running. Restore again when it finishes."
        )
    try:
        restore_backup(ctx, name)
    except NotFound:
        return _render(request, templates, ctx, problem="That backup no longer exists.")
    except InvalidInput as exc:
        return _render(request, templates, ctx, problem=str(exc).capitalize() + ".")
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": "/settings?restored=1"})
    return RedirectResponse("/settings?restored=1", status_code=303)


@router.post("/settings/remove-sample", response_class=HTMLResponse)
def remove_sample(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Remove the made-up sample jobs and what was attached to them (real data stays)."""
    if _manager(request).is_running():
        return _render(request, templates, ctx, problem="A refresh is running. Try again when it finishes.")
    removed = remove_demo(ctx)
    parts = [f"{removed.jobs} sample job{'' if removed.jobs == 1 else 's'}"]
    if removed.applications:
        parts.append(f"{removed.applications} tracker entr{'y' if removed.applications == 1 else 'ies'}")
    if removed.saved_searches:
        parts.append("the sample saved search")
    if removed.companies:
        parts.append(f"{removed.companies} made-up compan{'y' if removed.companies == 1 else 'ies'}")
    listed = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]
    return _render(request, templates, ctx, notice=f"Removed {listed}. Your own data wasn't touched.")


@router.get("/settings/setup.json")
def download_setup(ctx: ContextDep) -> Response:
    """Export my setup: profiles, watched companies, saved searches. Never keys or passwords."""
    with ctx.session_factory() as session:
        data = export_setup(session, ctx)
    day = ctx.clock.now().astimezone(ctx.timezone()).date().isoformat()
    return Response(
        content=json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="employmentmaxxing-setup-{day}.json"'},
    )


@router.post("/settings/setup", response_class=HTMLResponse)
async def upload_setup(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Import a setup file: adds companies and saved searches; replaces profiles only if ticked."""
    form = await request.form(max_files=1, max_fields=10)
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        return _render(request, templates, ctx, problem="Choose a setup file first.")
    raw = await upload.read(MAX_SETUP_BYTES + 1)
    try:
        if len(raw) > MAX_SETUP_BYTES:
            raise InvalidInput("that file is too big for a setup export", "file")
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise InvalidInput("that file isn't an EmploymentMaxxing setup export", "file") from None
        with ctx.session_factory() as session, session.begin():
            result = import_setup(session, ctx, data, replace_profiles=form.get("replace_profiles") == "on")
    except (InvalidInput, ConfigError) as exc:
        return _render(request, templates, ctx, problem=str(exc)[:1].upper() + str(exc)[1:] + ".")
    parts = [
        f"{result.companies_added} companies added",
        f"{result.companies_updated} now watched",
        f"{result.searches_added} saved searches added",
    ]
    if result.profiles_replaced:
        parts.append("role profiles replaced")
    return _render(request, templates, ctx, notice="Setup imported: " + ", ".join(parts) + ".")


@router.get("/settings/jobs.csv")
def download_jobs(ctx: ContextDep) -> Response:
    """Every job as CSV, for your own records."""
    with ctx.session_factory() as session:
        text = export_jobs_csv(session)
    day = ctx.clock.now().astimezone(ctx.timezone()).date().isoformat()
    return Response(
        content=("\ufeff" + text).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="employmentmaxxing-jobs-{day}.csv"'},
    )


@router.post("/settings/delete-all", response_class=HTMLResponse)
async def delete_everything(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Delete all data after the confirmation words are typed exactly (AT-PRIV-02)."""
    form = await request.form()
    if _manager(request).is_running():
        return _render(request, templates, ctx, problem="A refresh is running. Try again when it finishes.")
    try:
        delete_all_data(ctx, str(form.get("confirm") or ""))
    except InvalidInput as exc:
        return _render(request, templates, ctx, problem=f"Nothing was deleted. {exc}")
    apply_to_context(ctx, save_settings(ctx.paths, {}), {})
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": "/setup"})
    return RedirectResponse("/setup", status_code=303)
