"""CSV export and the three-step import (upload → map columns → report), FR-908; and Insights
(FR-1001..1004)."""

from __future__ import annotations

import re
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile

from employmentmaxxing.errors import InvalidInput
from employmentmaxxing.insights import AGE_BUCKETS, LOW_N, compute_insights
from employmentmaxxing.pay import MIN_JOBS, money, pay_ranges
from employmentmaxxing.profiles import load_profiles
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.csv_io import (
    FIELDS,
    MAX_UPLOAD_BYTES,
    export_csv,
    import_rows,
    read_csv,
    suggest_mapping,
)
from employmentmaxxing.tracker.service import TrackerConfig
from employmentmaxxing.web.deps import get_context, get_templates

router = APIRouter()

ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]
_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,64}")
UPLOAD_TTL = timedelta(days=1)


@router.get("/tracker/export.csv")
def export_applications(ctx: ContextDep) -> Response:
    """Download every application as CSV (UTF-8 with a byte-order mark so Excel reads accents)."""
    with ctx.session_factory() as session:
        text = export_csv(session)
    day = ctx.clock.now().astimezone(ctx.timezone()).date().isoformat()
    return Response(
        content=("\ufeff" + text).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="employmentmaxxing-applications-{day}.csv"'},
    )


def _uploads_dir(ctx: AppContext) -> Path:
    folder = ctx.paths.data_dir / "imports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _clean_old_uploads(ctx: AppContext) -> None:
    cutoff = (ctx.clock.now() - UPLOAD_TTL).timestamp()
    for old in _uploads_dir(ctx).glob("*.csv"):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)


def _upload_path(ctx: AppContext, token: str) -> Path | None:
    if not _TOKEN.fullmatch(token or ""):
        return None
    path = _uploads_dir(ctx) / f"{token}.csv"
    return path if path.is_file() else None


@router.get("/tracker/import", response_class=HTMLResponse)
def import_page(request: Request, templates: TemplatesDep) -> Response:
    """Step 1: choose a CSV file."""
    return templates.TemplateResponse(
        request, "pages/tracker_import.html", {"active": "tracker", "error": None}
    )


def _step(request: Request, templates: Jinja2Templates, name: str, context: dict[str, object]) -> Response:
    return templates.TemplateResponse(
        request, f"partials/import_{name}.html", {"active": "tracker", **context}
    )


@router.post("/tracker/import", response_class=HTMLResponse)
async def import_upload(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Step 2: read the file and suggest which column holds which field."""
    form = await request.form(max_files=1, max_fields=20)
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        return _step(request, templates, "upload", {"error": "Choose a CSV file first."})
    data = await upload.read(MAX_UPLOAD_BYTES + 1)
    try:
        parsed = read_csv(data)
    except InvalidInput as exc:
        return _step(request, templates, "upload", {"error": str(exc)})
    _clean_old_uploads(ctx)
    token = secrets.token_urlsafe(24)
    (_uploads_dir(ctx) / f"{token}.csv").write_bytes(data)
    context = {
        "token": token,
        "filename": upload.filename,
        "parsed": parsed,
        "fields": FIELDS,
        "mapping": suggest_mapping(parsed.headers),
        "error": None,
    }
    return _step(request, templates, "mapping", context)


@router.post("/tracker/import/confirm", response_class=HTMLResponse)
async def import_confirm(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Step 3: import with the chosen mapping and report what happened, row by row."""
    form = await request.form()
    token = str(form.get("token") or "")
    path = _upload_path(ctx, token)
    if path is None:
        return _step(
            request, templates, "upload", {"error": "That upload has expired. Choose the file again."}
        )
    parsed = read_csv(path.read_bytes())
    mapping: dict[str, int | None] = {}
    for spec in FIELDS:
        raw = str(form.get(f"map_{spec.key}") or "")
        mapping[spec.key] = int(raw) if raw.isdigit() and int(raw) < len(parsed.headers) else None
    if not any(mapping.get(key) is not None for key in ("title", "company", "url")):
        context = {
            "token": token,
            "filename": str(form.get("filename") or "your file"),
            "parsed": parsed,
            "fields": FIELDS,
            "mapping": mapping,
            "error": "Choose the column for at least one of: job title, company, link.",
        }
        return _step(request, templates, "mapping", context)
    with ctx.session_factory() as session, session.begin():
        report = import_rows(session, parsed, mapping, ctx.clock.now(), TrackerConfig.from_context(ctx))
    path.unlink(missing_ok=True)
    response = _step(request, templates, "report", {"report": report})
    return response


@router.get("/insights", response_class=HTMLResponse)
def insights_page(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Funnel, weekly applications, response rates, source yield (FR-1001..1004) and pay ranges."""
    profiles = load_profiles(ctx.paths).profiles
    with ctx.session_factory() as session:
        insights = compute_insights(session, ctx.clock.now(), ctx.timezone())
        ranges = pay_ranges(session, profiles, ctx.clock.now())
    context = {
        "active": "insights",
        "insights": insights,
        "low_n": LOW_N,
        "age_buckets": AGE_BUCKETS,
        "pay_ranges": ranges,
        "pay_min": MIN_JOBS,
        "money": money,
    }
    return templates.TemplateResponse(request, "pages/insights.html", context)
