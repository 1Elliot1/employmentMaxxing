"""People you know at companies, and referrals (ROADMAP item 9).

All three forms post with HTMX (the CSRF header rides on it); a problem re-renders the form with the
message and what was typed, and success sends the browser back to the list with a notice.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.contacts import (
    REFERRALS,
    RELATIONSHIPS,
    ContactForm,
    add_contact,
    company_for_name,
    delete_contact,
    form_from,
    reach_href,
    update_contact,
)
from employmentmaxxing.db.models import Company, Contact
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.notes import render_notes
from employmentmaxxing.web.deps import get_context, get_templates
from employmentmaxxing.web.routes.search import wants_partial

router = APIRouter()
ContextDep = Annotated[AppContext, Depends(get_context)]
TemplatesDep = Annotated[Jinja2Templates, Depends(get_templates)]


def _done(target: str, request: Request) -> Response:
    if wants_partial(request):
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


def _back(company_id: int | None, notice: str, contact_id: int | None = None) -> str:
    query = f"company={company_id}&" if company_id is not None else ""
    anchor = f"#contact-{contact_id}" if contact_id is not None else "#people-notice"
    return f"/people?{query}{notice}{anchor}"


def _scope(value: str) -> int | None:
    return int(value) if value.isdigit() else None


def _shared(session: Session) -> dict[str, Any]:
    names = session.scalars(select(Company.name).order_by(func.lower(Company.name))).all()
    return {
        "relationships": RELATIONSHIPS,
        "referrals": REFERRALS,
        "reach_href": reach_href,
        "render_notes": render_notes,
        "company_names": sorted(set(names), key=str.lower),
    }


def _notice(session: Session, request: Request) -> str | None:
    params = request.query_params
    for key, verb in (("added", "Added"), ("saved", "Saved")):
        if params.get(key, "").isdigit():
            contact = session.get(Contact, int(params[key]))
            return f"{verb} {contact.name}." if contact else None
    return "Removed." if params.get("removed") == "1" else None


@router.get("/people", response_class=HTMLResponse)
def people_page(
    request: Request, ctx: ContextDep, templates: TemplatesDep, company: str = "", new_company: str = ""
) -> Response:
    """Everyone you know, grouped by company; or one company's people (?company=ID)."""
    with ctx.session_factory() as session:
        only = session.get(Company, int(company)) if company.isdigit() else None
        if company and only is None:
            return templates.TemplateResponse(
                request,
                "pages/error.html",
                {"status_code": 404, "message": "That company is no longer in your list.", "details": None},
                status_code=404,
            )
        query = select(Contact, Company).join(Company, Contact.company_id == Company.id)
        if only is not None:
            query = query.where(Company.id == only.id)
        groups: dict[int, dict[str, Any]] = {}
        for contact, owner in session.execute(
            query.order_by(func.lower(Company.name), func.lower(Contact.name))
        ):
            groups.setdefault(owner.id, {"company": owner, "contacts": []})["contacts"].append(contact)
        context = {
            "active": "companies",
            "only": only,
            "groups": list(groups.values()),
            "notice": _notice(session, request),
            "form": ContactForm(),
            "company_value": new_company[:200],
            "error": None,
            **_shared(session),
        }
        return templates.TemplateResponse(request, "pages/people.html", context)


@router.post("/people", response_class=HTMLResponse)
async def person_add(request: Request, ctx: ContextDep, templates: TemplatesDep) -> Response:
    """Add someone, at a company picked by id (on its own page) or typed by name (created if new)."""
    values = {key: str(value) for key, value in (await request.form()).items()}
    form, scope = form_from(values), _scope(values.get("scope", ""))
    with ctx.session_factory() as session:
        only = session.get(Company, scope) if scope is not None else None
        try:
            if scope is not None and only is None:
                raise InvalidInput("That company is no longer in your list.")
            owner = only or company_for_name(session, values.get("company", ""), ctx.clock.now())
            contact = add_contact(session, owner.id, form, ctx.clock.now())
            session.commit()
        except InvalidInput as exc:
            session.rollback()  # a company typed for this person isn't kept either
            context = {
                "only": only,
                "form": form,
                "company_value": values.get("company", ""),
                "error": str(exc),
                **_shared(session),
            }
            status = 200 if wants_partial(request) else 400
            return templates.TemplateResponse(
                request, "partials/contact_add.html", context, status_code=status
            )
        target = _back(scope, f"added={contact.id}", contact.id)
    return _done(target, request)


@router.post("/people/{contact_id}", response_class=HTMLResponse)
async def person_edit(
    contact_id: int, request: Request, ctx: ContextDep, templates: TemplatesDep
) -> Response:
    """Change someone's details or where the referral stands."""
    values = {key: str(value) for key, value in (await request.form()).items()}
    form, scope = form_from(values), _scope(values.get("scope", ""))
    with ctx.session_factory() as session:
        try:
            contact = update_contact(session, contact_id, form, ctx.clock.now())
            session.commit()
        except NotFound:
            return HTMLResponse("That person is no longer in your list.", status_code=404)
        except InvalidInput as exc:
            session.rollback()
            current = session.get(Contact, contact_id)
            context = {"p": current, "form": form, "error": str(exc), "scope": scope, **_shared(session)}
            status = 200 if wants_partial(request) else 400
            return templates.TemplateResponse(
                request, "partials/contact_edit.html", context, status_code=status
            )
        target = _back(scope, f"saved={contact.id}", contact.id)
    return _done(target, request)


@router.post("/people/{contact_id}/delete")
async def person_delete(contact_id: int, request: Request, ctx: ContextDep) -> Response:
    """Remove someone from your list."""
    scope = _scope(str((await request.form()).get("scope", "")))
    with ctx.session_factory() as session, session.begin():
        try:
            delete_contact(session, contact_id)
        except NotFound:
            return HTMLResponse("That person is no longer in your list.", status_code=404)
    return _done(_back(scope, "removed=1"), request)
