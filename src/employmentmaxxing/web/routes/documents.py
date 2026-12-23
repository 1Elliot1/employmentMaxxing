"""Resumes and cover letters: the files you send, by version (ROADMAP item 8, D-116).

A file is only ever offered as a download, never shown inside a page of the app.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.documents import (
    EXTENSIONS,
    KINDS,
    MAX_FILE_BYTES,
    RESUME,
    add_document,
    delete_document,
    get_document,
    library,
    rename_document,
)
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()
ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]

PAGE = "/tracker/files"
GONE = "That file is no longer here."


def _done(request: Request, notice: str) -> Response:
    target = f"{PAGE}?{notice}#files-notice"
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


def _add_form(kind: str = RESUME, name: str = "", error: str | None = None) -> dict[str, Any]:
    return {
        "kinds": KINDS,
        "kind": kind if kind in KINDS else RESUME,
        "name": name[:200],
        "accept": ",".join(f".{e}" for e in EXTENSIONS),
        "max_mb": MAX_FILE_BYTES // 1024 // 1024,
        "error": error,
    }


def _notice(session: Session, request: Request) -> str | None:
    params = request.query_params
    for key, verb in (("added", "Added"), ("saved", "Renamed to")):
        if params.get(key, "").isdigit():
            try:
                return f"{verb} “{get_document(session, int(params[key])).name}”."
            except NotFound:
                return None
    return "Removed." if params.get("removed") == "1" else None


@router.get(PAGE, response_class=HTMLResponse)
def files_page(
    request: Request, ctx: ContextDep, templates: TemplatesDep, kind: str = RESUME, name: str = ""
) -> Response:
    """Every version, how many applications used it, and names in the tracker without a file."""
    with ctx.session_factory() as session:
        context = {
            "active": "tracker",
            "shelves": library(session),
            "notice": _notice(session, request),
            **_add_form(kind, name),
        }
    return templates.TemplateResponse(request, "pages/documents.html", context)


@router.post(PAGE, response_class=HTMLResponse)
async def file_add(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Keep an uploaded file as a new version."""
    form = await request.form(max_files=1, max_fields=10)
    kind, name, upload = str(form.get("kind") or ""), str(form.get("name") or ""), form.get("file")
    with ctx.session_factory() as session:
        try:
            if not isinstance(upload, UploadFile) or not upload.filename:
                raise InvalidInput("Choose a file first.", "file")
            content = await upload.read(MAX_FILE_BYTES + 1)
            added = add_document(session, kind, name, upload.filename, content, ctx.clock.now())
            session.commit()
        except InvalidInput as exc:
            session.rollback()
            status = 200 if wants_partial(request) else 400
            context = _add_form(kind, name, str(exc))
            return templates.TemplateResponse(
                request, "partials/document_add.html", context, status_code=status
            )
        return _done(request, f"added={added.id}")


@router.get(PAGE + "/{document_id:int}/download")
def file_download(document_id: int, ctx: ContextDep) -> Response:
    """The file as it was added."""
    with ctx.session_factory() as session:
        try:
            document = get_document(session, document_id)
        except NotFound:
            return HTMLResponse(GONE, status_code=404)
        plain = document.filename.encode("ascii", "replace").decode().replace("?", "_")
        disposition = f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(document.filename)}"
        return Response(
            document.content,
            media_type="application/octet-stream",
            headers={"Content-Disposition": disposition, "Cache-Control": "no-store"},
        )


@router.post(PAGE + "/{document_id:int}", response_class=HTMLResponse)
async def file_rename(
    document_id: int, request: Request, ctx: ContextDep, templates: TemplatesDep
) -> Response:
    """Rename a version, in the tracker too."""
    name = str((await request.form()).get("name") or "")
    with ctx.session_factory() as session:
        try:
            rename_document(session, document_id, name)
            session.commit()
        except NotFound:
            return HTMLResponse(GONE, status_code=404)
        except InvalidInput as exc:
            session.rollback()
            context = {"d": get_document(session, document_id), "typed": name, "error": str(exc)}
            status = 200 if wants_partial(request) else 400
            return templates.TemplateResponse(
                request, "partials/document_rename.html", context, status_code=status
            )
    return _done(request, f"saved={document_id}")


@router.post(PAGE + "/{document_id:int}/delete", response_class=HTMLResponse)
def file_delete(document_id: int, request: Request, ctx: ContextDep) -> Response:
    """Remove a version's file. Applications keep its name."""
    with ctx.session_factory() as session, session.begin():
        try:
            delete_document(session, document_id)
        except NotFound:
            return HTMLResponse(GONE, status_code=404)
    return _done(request, "removed=1")
