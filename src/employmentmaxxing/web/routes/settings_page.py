"""The Settings page (FR-1103, FR-105): data folder, backups and restore, setup export/import,
job export, preferences (time zone, reminder days, theme, refresh, email digest) and
"Delete all data" with typed confirmation (AT-PRIV-02)."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Annotated, Any, cast
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile

from employmentmaxxing.agent.manager import API_KEY as FINDER_KEY
from employmentmaxxing.agent.pricing import MODELS, dollars
from employmentmaxxing.agent.spend import month_spent_micro_usd
from employmentmaxxing.backups import BackupInfo, check_copy_dir, copy_backup, own_copy_folder
from employmentmaxxing.backups import list_backups as backups_in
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
from employmentmaxxing.errors import (
    BackupError,
    ConfigError,
    DatabaseDamaged,
    InvalidInput,
    MigrationError,
    NotFound,
)
from employmentmaxxing.ingest.refresh_manager import RefreshManager
from employmentmaxxing.logging import get_logger
from employmentmaxxing.notify.mailer import PASSWORD_KEY
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.settings_store import (
    apply_to_context,
    check_secrets,
    company_blocklist,
    save_company_blocklist,
    save_secrets,
    save_settings,
)
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import wants_partial

log = get_logger(__name__)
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
    "alerts_per_day",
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
    "board_finder_model",
)
# form field -> (setting, label, lowest and highest cents)
DOLLAR_FIELDS = {
    "board_finder_monthly_dollars": ("board_finder_monthly_cents", "the monthly limit", 10, 5000),
    "board_finder_run_dollars": ("board_finder_run_cents", "the limit per company", 5, 500),
}
_DOLLARS = re.compile(r"^\$?(\d{1,4})(?:\.(\d{1,2}))?$")
_ANTHROPIC_KEY = re.compile(r"^sk-ant-[A-Za-z0-9_-]{20,190}$")


def _cents(raw: str, label: str, low: int, high: int) -> int:
    """ "2", "2.5" or "$2.50" as cents, within [low, high]; ConfigError otherwise."""
    match = _DOLLARS.match(raw)
    cents = -1 if match is None else int(match.group(1)) * 100 + int((match.group(2) or "0").ljust(2, "0"))
    if not low <= cents <= high:
        raise ConfigError(f"{label} must be an amount from ${low / 100:.2f} to ${high / 100:.2f}, like 2.00")
    return cents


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
        "backup_copy": _copy_status(ctx),
        "backup_problem": ctx.backup_problem,
        "zones": zones,
        "password_set": bool(ctx.secrets.get(PASSWORD_KEY)),
        "finder_key_set": bool(ctx.secrets.get(FINDER_KEY)),
        "finder_models": MODELS,
        "finder_spent": dollars(month_spent_micro_usd(ctx)),
        "confirm_words": CONFIRM_WORDS,
        "sample_jobs": _sample_jobs(ctx),
        "hidden_companies": _hidden_companies(ctx),
        "notice": None,
        "problem": None,
        **extra,
    }


def _copy_status(ctx: AppContext) -> dict[str, Any] | None:
    """The copy folder, whether it can be reached now, and its newest backup."""
    chosen = ctx.settings.backup_copy_dir
    if not chosen:
        return None
    if not Path(chosen).is_dir():
        return {"dir": chosen, "reachable": False, "newest": None}
    folder = own_copy_folder(ctx.paths, chosen)
    copies = backups_in(folder)
    return {"dir": folder, "reachable": True, "newest": copies[0] if copies else None}


def _copied_note(info: BackupInfo) -> str:
    if info.copied is None:
        return ""
    if info.copied:
        return " A copy is in your copy folder too."
    return " It couldn't be copied to your copy folder (is it connected?); it's in the data folder."


def _hidden_companies(ctx: AppContext) -> tuple[str, ...]:
    with ctx.session_factory() as session:
        return company_blocklist(session)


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
        for name, (key, label, low, high) in DOLLAR_FIELDS.items():
            raw = str(form.get(name) or "").strip()
            if raw:
                updates[key] = _cents(raw, label, low, high)
        updates["digest_enabled"] = form.get("digest_enabled") == "on"
        updates["alerts_enabled"] = form.get("alerts_enabled") == "on"
        updates["board_finder_enabled"] = form.get("board_finder_enabled") == "on"
        if (
            updates.get("timezone")
            and updates["timezone"] != "local"
            and updates["timezone"] not in available_timezones()
        ):
            raise ConfigError(f"unknown time zone {updates['timezone']!r}")
        finder_key = str(form.get("anthropic_api_key") or "").strip()
        if finder_key and not _ANTHROPIC_KEY.match(finder_key):
            raise ConfigError("that doesn't look like an Anthropic API key (they start with sk-ant-)")
        password = str(form.get("smtp_password") or "").replace(" ", "")
        secret_updates: dict[str, str | None] = {}
        if password:
            secret_updates[PASSWORD_KEY] = password
        elif form.get("remove_smtp_password"):
            secret_updates[PASSWORD_KEY] = None
        if finder_key:
            secret_updates[FINDER_KEY] = finder_key
        elif form.get("remove_anthropic_api_key"):
            secret_updates[FINDER_KEY] = None
        check_secrets(secret_updates)
        settings = save_settings(ctx.paths, updates)
        secrets = save_secrets(ctx.paths, secret_updates) if secret_updates else None
    except ConfigError as exc:
        return _render(request, templates, ctx, problem=f"Nothing was saved: {exc}.")
    apply_to_context(ctx, settings, secrets)
    return _render(request, templates, ctx, notice="Saved. New settings are in effect now.")


@router.post("/settings/hidden-companies", response_class=HTMLResponse)
async def save_hidden_companies(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Companies never shown, one per line (FR-602, P-113)."""
    form = await request.form()
    try:
        with ctx.session_factory() as session, session.begin():
            names = save_company_blocklist(session, str(form.get("companies") or "").splitlines())
    except ConfigError as exc:
        return _render(request, templates, ctx, problem=f"Nothing was saved: {exc}.")
    count = f"{len(names)} compan{'y' if len(names) == 1 else 'ies'}" if names else "no companies"
    return _render(request, templates, ctx, notice=f"Saved: {count} hidden everywhere.")


@router.post("/settings/backup", response_class=HTMLResponse)
def backup_now(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Back up now."""
    try:
        info = create_backup(ctx)
    except (DatabaseDamaged, OSError, sqlite3.Error) as exc:
        log.exception("backup by hand failed")
        problem = f"No backup was made: {exc}. The backups you already have are kept."
        return _render(request, templates, ctx, problem=problem)
    return _render(request, templates, ctx, notice=f"Backup saved: {info.name}.{_copied_note(info)}")


@router.post("/settings/backup-copy", response_class=HTMLResponse)
async def save_copy_folder(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Set or clear the folder every backup is also copied to (D-109)."""
    form = await request.form()
    try:
        folder = check_copy_dir(str(form.get("backup_copy_dir") or ""), ctx.paths)
        settings = save_settings(ctx.paths, {"backup_copy_dir": folder or ""})
    except ConfigError as exc:
        return _render(request, templates, ctx, problem=f"Nothing was saved: {exc}.")
    apply_to_context(ctx, settings, None)
    if folder is None:
        return _render(request, templates, ctx, notice="Backups are now kept in the data folder only.")
    newest = list_backups(ctx)
    copied = copy_backup(ctx.paths, newest[0].path, folder) if newest else True
    done = " Your newest backup was copied there now." if newest and copied else ""
    if not copied:
        done = " Your newest backup couldn't be copied there; check the folder can be written to."
    return _render(request, templates, ctx, notice=f"Every backup will also be copied to {folder}.{done}")


@router.post("/settings/restore/{name}", response_class=HTMLResponse)
def restore(name: str, request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Restore a backup (the current state is backed up first)."""
    if _manager(request).is_running():
        return _render(
            request, templates, ctx, problem="A refresh is running. Restore again when it finishes."
        )
    try:
        kept = restore_backup(ctx, name)
    except NotFound:
        return _render(request, templates, ctx, problem="That backup no longer exists.")
    except (BackupError, ConfigError, InvalidInput, MigrationError) as exc:
        problem = f"That backup couldn't be restored: {exc}. Your data is as it was before."
        return _render(request, templates, ctx, problem=problem)
    url = "/settings?restored=" + ("damaged" if kept is not None and kept.damaged else "1")
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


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
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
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
        left = delete_all_data(ctx, str(form.get("confirm") or ""))
    except InvalidInput as exc:
        return _render(request, templates, ctx, problem=f"Nothing was deleted. {exc}")
    apply_to_context(ctx, save_settings(ctx.paths, {}), {})
    if left:
        names = ", ".join(str(path) for path in left)
        problem = (
            f"Your data was deleted, except for this, which another program is using: {names}. "
            "Close that program, then delete it yourself."
        )
        return _render(request, templates, ctx, problem=problem)
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": "/setup"})
    return RedirectResponse("/setup", status_code=303)
