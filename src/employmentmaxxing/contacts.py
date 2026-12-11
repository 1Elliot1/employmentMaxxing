"""People at a company and referrals (ROADMAP item 9).

Who you know at a company, recruiters you've talked to and hiring managers, with whether you've
asked for a referral. Shown on the Companies page and in the Tracker's application drawer. Local
only: nothing here is sent anywhere.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from employmentmaxxing.db.models import Application, Company, Contact, Job
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.normalize.company import company_key

RELATIONSHIPS: dict[str, str] = {
    "know": "Someone I know",
    "recruiter": "Recruiter",
    "hiring_manager": "Hiring manager",
    "other": "Other",
}
REFERRALS: dict[str, str] = {
    "not_asked": "Not asked",
    "asked": "Asked for a referral",
    "agreed": "Agreed to refer me",
    "referred": "Referred me",
    "declined": "Couldn't refer me",
}
# Which referral state the company row shows when several people differ: the furthest along.
_REFERRAL_ORDER = ("referred", "agreed", "asked", "declined", "not_asked")
LIMITS = {"name": 200, "role": 200, "reach": 300, "notes": 5000}
_EMAIL = re.compile(r"^[^@\s/:]+@[^@\s/:]+\.[^@\s/:]+$")


@dataclass(frozen=True)
class ContactForm:
    """What the add/edit form sends, before checking."""

    name: str = ""
    role: str = ""
    relationship: str = "know"
    reach: str = ""
    referral: str = "not_asked"
    asked_on: str = ""
    notes: str = ""


@dataclass(frozen=True)
class Summary:
    """The Companies-row line: how many people, and the furthest referral state."""

    count: int
    referral: str

    def text(self) -> str:
        """'2 people · Asked for a referral'."""
        people = "1 person" if self.count == 1 else f"{self.count} people"
        return people if self.referral == "not_asked" else f"{people} · {REFERRALS[self.referral]}"


def _clean(form: ContactForm) -> dict[str, object]:
    values: dict[str, object] = {
        key: " ".join(str(getattr(form, key)).split()) for key in ("name", "role", "reach")
    }
    values["notes"] = form.notes.strip()
    if not values["name"]:
        raise InvalidInput("Type the person's name.")
    for key, limit in LIMITS.items():
        if len(str(values[key])) > limit:
            raise InvalidInput(f"The {key} is too long (at most {limit} characters).")
    if form.relationship not in RELATIONSHIPS:
        raise InvalidInput("Choose how you know them.")
    if form.referral not in REFERRALS:
        raise InvalidInput("Choose where the referral stands.")
    asked: date | None = None
    if form.asked_on.strip():
        try:
            asked = date.fromisoformat(form.asked_on.strip())
        except ValueError as exc:
            raise InvalidInput("Type the date you asked as YYYY-MM-DD, or leave it empty.") from exc
    values.update(relationship=form.relationship, referral=form.referral, asked_on=asked)
    return values


def add_contact(session: Session, company_id: int, form: ContactForm, now: datetime) -> Contact:
    """Add a person at a company (caller commits). Raises InvalidInput or NotFound."""
    if session.get(Company, company_id) is None:
        raise NotFound(f"no company {company_id}")
    values = _clean(form)
    if values["referral"] != "not_asked" and values["asked_on"] is None:
        values["asked_on"] = now.date()  # asking is what moved it on: remember when, unless told
    contact = Contact(company_id=company_id, created_at=now, updated_at=now, **values)
    session.add(contact)
    session.flush()
    return contact


def update_contact(session: Session, contact_id: int, form: ContactForm, now: datetime) -> Contact:
    """Change a person's details (caller commits). Raises InvalidInput or NotFound."""
    contact = session.get(Contact, contact_id)
    if contact is None:
        raise NotFound(f"no contact {contact_id}")
    values = _clean(form)
    if values["referral"] != "not_asked" and values["asked_on"] is None:
        values["asked_on"] = contact.asked_on or now.date()  # keep the date it was first asked
    for key, value in values.items():
        setattr(contact, key, value)
    contact.updated_at = now
    return contact


def delete_contact(session: Session, contact_id: int) -> int:
    """Remove a person; returns their company's id (caller commits). Raises NotFound."""
    contact = session.get(Contact, contact_id)
    if contact is None:
        raise NotFound(f"no contact {contact_id}")
    company_id = contact.company_id
    session.delete(contact)
    return company_id


def contacts_at(session: Session, company_id: int) -> list[Contact]:
    """Everyone at a company, by name."""
    return list(
        session.scalars(
            select(Contact).where(Contact.company_id == company_id).order_by(func.lower(Contact.name))
        )
    )


def summaries(session: Session, company_ids: Iterable[int]) -> dict[int, Summary]:
    """Company id -> its people summary, for companies that have anyone."""
    ids = list(company_ids)
    states: dict[int, list[str]] = {}
    for company_id, referral in session.execute(
        select(Contact.company_id, Contact.referral).where(Contact.company_id.in_(ids))
    ):
        states.setdefault(int(company_id), []).append(str(referral))
    return {
        company_id: Summary(len(found), min(found, key=_referral_rank))
        for company_id, found in states.items()
    }


def _referral_rank(state: str) -> int:
    return _REFERRAL_ORDER.index(state) if state in _REFERRAL_ORDER else len(_REFERRAL_ORDER)


def company_for_application(session: Session, application: Application) -> Company | None:
    """The company an application is with: its job's company, else one with the same name."""
    if application.job_id is not None:
        job = session.get(Job, application.job_id)
        if job is not None and job.company_id is not None:
            return session.get(Company, job.company_id)
    name = str((application.snapshot or {}).get("company") or "")
    return company_named(session, name) if name else None


def company_named(session: Session, name: str) -> Company | None:
    """The company with this name (by its normalized key), preferring one you watch."""
    key = company_key(name)
    if not key:
        return None
    return session.scalars(
        select(Company).where(Company.company_key == key).order_by(Company.watched.desc(), Company.id)
    ).first()


def company_for_name(session: Session, name: str, now: datetime) -> Company:
    """The company with this name, created (not watched) if there's none yet. Raises InvalidInput."""
    cleaned = " ".join(name.split())
    if not cleaned or not company_key(cleaned):
        raise InvalidInput("Type the company's name.")
    if len(cleaned) > 200:
        raise InvalidInput("The company name is too long (at most 200 characters).")
    found = company_named(session, cleaned)
    if found is not None:
        return found
    company = Company(name=cleaned, company_key=company_key(cleaned), created_at=now)
    session.add(company)
    session.flush()
    return company


def form_from(values: Mapping[str, str]) -> ContactForm:
    """A ContactForm from submitted form fields (unknown fields ignored)."""
    fields = ContactForm.__dataclass_fields__
    return ContactForm(**{key: str(values.get(key, "")) for key in fields if key in values})


def reach_href(reach: str) -> str | None:
    """A safe link for 'how to reach them': mailto for an email, an http(s) address as is, else none."""
    value = reach.strip()
    if _EMAIL.match(value):
        return f"mailto:{value}"
    if value.lower().startswith(("https://", "http://")) and " " not in value:
        return value
    return None
