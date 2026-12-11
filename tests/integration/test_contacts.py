"""People you know at companies, and referrals (ROADMAP item 9): the service and the pages."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from employmentmaxxing.contacts import (
    ContactForm,
    Summary,
    add_contact,
    company_for_application,
    company_for_name,
    contacts_at,
    delete_contact,
    reach_href,
    summaries,
    update_contact,
)
from employmentmaxxing.db.models import Company, Contact
from employmentmaxxing.errors import InvalidInput, NotFound
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.tracker.service import ApplicationInput, TrackerConfig, create_application, track_job
from emx_testing import insert_job

HTMX = {"HX-Request": "true", "Origin": "http://127.0.0.1:8765"}


def _company(ctx: AppContext, name: str = "Acme") -> int:
    with ctx.session_factory() as session, session.begin():
        return company_for_name(session, name, ctx.clock.now()).id


def _person(ctx: AppContext, company_id: int, **fields: str) -> int:
    with ctx.session_factory() as session, session.begin():
        return add_contact(session, company_id, ContactForm(**fields), ctx.clock.now()).id


def test_add_edit_remove_and_summaries(ctx: AppContext) -> None:
    """People are added, changed and removed; a company's summary shows the furthest referral."""
    acme, globex = _company(ctx), _company(ctx, "Globex")
    today = ctx.clock.now().date()
    jo = _person(ctx, acme, name="  Jo   Park ", role="Content lead", relationship="know")
    sam = _person(ctx, acme, name="Sam Lee", relationship="recruiter", referral="asked")
    _person(ctx, globex, name="Ana", referral="declined")
    with ctx.session_factory() as session, session.begin():
        people = contacts_at(session, acme)
        assert [(p.name, p.referral, p.asked_on) for p in people] == [
            ("Jo Park", "not_asked", None),
            ("Sam Lee", "asked", today),  # moving past "Not asked" remembers when
        ]
        assert summaries(session, [acme, globex, 999]) == {
            acme: Summary(2, "asked"),
            globex: Summary(1, "declined"),
        }
        assert Summary(2, "asked").text() == "2 people · Asked for a referral"
        assert Summary(1, "not_asked").text() == "1 person"
        later = ctx.clock.now() + timedelta(days=3)
        update_contact(
            session, jo, ContactForm(name="Jo Park", referral="agreed", asked_on="2026-12-01"), later
        )
        update_contact(session, sam, ContactForm(name="Sam Lee", referral="referred"), later)
    with ctx.session_factory() as session, session.begin():
        assert session.get_one(Contact, jo).asked_on == date(2026, 12, 1)  # a typed date wins
        assert session.get_one(Contact, sam).asked_on == today  # already asked: the date stays
        assert summaries(session, [acme])[acme].referral == "referred"
        assert delete_contact(session, jo) == acme
    with ctx.session_factory() as session, session.begin():
        assert [p.name for p in contacts_at(session, acme)] == ["Sam Lee"]
        with pytest.raises(NotFound):
            delete_contact(session, jo)
        with pytest.raises(NotFound):
            add_contact(session, 999, ContactForm(name="X"), ctx.clock.now())
        with pytest.raises(NotFound):
            update_contact(session, 999, ContactForm(name="X"), ctx.clock.now())


@pytest.mark.parametrize(
    ("form", "message"),
    [
        (ContactForm(name="   "), "Type the person's name."),
        (ContactForm(name="Jo", relationship="boss"), "Choose how you know them."),
        (ContactForm(name="Jo", referral="maybe"), "Choose where the referral stands."),
        (ContactForm(name="Jo", asked_on="last week"), "Type the date you asked as YYYY-MM-DD"),
        (ContactForm(name="J" * 201), "The name is too long (at most 200 characters)."),
        (ContactForm(name="Jo", notes="x" * 5001), "The notes is too long"),
    ],
)
def test_bad_input_is_refused(ctx: AppContext, form: ContactForm, message: str) -> None:
    """Each problem gets a plain message and nothing is saved."""
    acme = _company(ctx)
    with ctx.session_factory() as session:
        with pytest.raises(InvalidInput, match=message.replace("(", r"\(").replace(")", r"\)")):
            add_contact(session, acme, form, ctx.clock.now())
        session.rollback()
        assert contacts_at(session, acme) == []


def test_reach_links_are_safe() -> None:
    """Only an email address or an http(s) address becomes a link."""
    assert reach_href("jo@acme.example") == "mailto:jo@acme.example"
    assert reach_href(" https://example.com/in/jo ") == "https://example.com/in/jo"
    assert reach_href("javascript:alert(1)") is None
    assert reach_href("mailto:jo@acme.example?subject=hi") is None
    assert reach_href("http://example.com/a b") is None
    assert reach_href("call her on Tuesdays") is None


def test_which_company_an_application_is_with(ctx: AppContext) -> None:
    """The job's company first, else a company with the same name, else none."""
    now = ctx.clock.now()
    config = TrackerConfig.from_context(ctx)
    with ctx.session_factory() as session:  # insert_job commits, so no session.begin() here
        job = insert_job(session, source="greenhouse", posted=now, now=now, company="Initech")
        from_job = track_job(session, job.id, "applied", now, config)
        typed = create_application(session, ApplicationInput(title="Writer", company="initech"), now, config)
        unknown = create_application(
            session, ApplicationInput(title="Writer", company="Umbrella"), now, config
        )
        nameless = create_application(session, ApplicationInput(title="Writer"), now, config)
        initech = company_for_application(session, from_job)
        assert initech is not None and initech.name == "Initech"
        assert company_for_application(session, typed) == initech
        assert company_for_application(session, unknown) is None
        assert company_for_application(session, nameless) is None
        # Typing a name finds the company you have, or adds one (not watched).
        assert company_for_name(session, " INITECH ", now) == initech
        umbrella = company_for_name(session, "Umbrella", now)
        assert umbrella.id != initech.id and not umbrella.watched and not umbrella.ignored
        with pytest.raises(InvalidInput, match=r"Type the company's name\."):
            company_for_name(session, "  ", now)
        session.commit()


def test_removing_a_company_removes_its_people(ctx: AppContext) -> None:
    """The contact rows go with their company (ON DELETE CASCADE)."""
    acme = _company(ctx)
    _person(ctx, acme, name="Jo")
    with ctx.session_factory() as session, session.begin():
        session.execute(delete(Company).where(Company.id == acme))
    with ctx.session_factory() as session:
        assert session.scalars(select(Contact)).all() == []


def test_people_page_add_edit_remove(client: TestClient, ctx: AppContext) -> None:
    """The People page lists everyone by company; the forms add, change and remove people."""
    empty = client.get("/people").text
    assert "No one here yet" in empty and 'id="add-contact"' in empty
    added = client.post(
        "/people",
        data={"company": "Globex", "name": "Ana Ruiz", "role": "Recruiter", "relationship": "recruiter"},
        headers=HTMX,
    )
    assert added.status_code == 204
    ana = _only_contact(ctx, "Ana Ruiz")
    assert added.headers["HX-Redirect"] == f"/people?added={ana.id}#contact-{ana.id}"
    page = client.get(added.headers["HX-Redirect"].split("#")[0]).text
    assert '<p id="people-notice" class="notice notice--ok" role="status">Added Ana Ruiz.</p>' in page
    assert f'<a href="/people?company={ana.company_id}">Globex</a>' in page
    assert '<strong>Ana Ruiz</strong> · Recruiter <span class="muted">(Recruiter)</span>' in page

    acme = _company(ctx)
    on_company = client.post(
        "/people",
        data={"scope": str(acme), "name": "Jo Park", "referral": "asked", "reach": "jo@acme.example"},
        headers=HTMX,
    )
    jo = _only_contact(ctx, "Jo Park")
    assert on_company.headers["HX-Redirect"] == f"/people?company={acme}&added={jo.id}#contact-{jo.id}"
    acme_page = client.get(f"/people?company={acme}").text
    assert "<h1>People at Acme</h1>" in acme_page and "Ana Ruiz" not in acme_page
    assert '<a href="mailto:jo@acme.example">jo@acme.example</a>' in acme_page
    assert (
        "Asked for a referral" in acme_page
        and f'<input type="hidden" name="scope" value="{acme}">' in acme_page
    )

    edited = client.post(
        f"/people/{jo.id}",
        data={
            "scope": str(acme),
            "name": "Jo Park",
            "referral": "referred",
            "notes": "Met at **Brand Camp**",
        },
        headers=HTMX,
    )
    assert edited.headers["HX-Redirect"] == f"/people?company={acme}&saved={jo.id}#contact-{jo.id}"
    acme_page = client.get(f"/people?company={acme}&saved={jo.id}").text
    assert "Saved Jo Park." in acme_page and "Referred me" in acme_page
    assert "Met at <strong>Brand Camp</strong>" in acme_page

    removed = client.post(f"/people/{jo.id}/delete", data={"scope": str(acme)}, headers=HTMX)
    assert removed.headers["HX-Redirect"] == f"/people?company={acme}&removed=1#people-notice"
    assert "No one at Acme yet" in client.get(f"/people?company={acme}&removed=1").text
    assert client.post(f"/people/{jo.id}/delete", headers=HTMX).status_code == 404
    assert client.post(f"/people/{jo.id}", data={"name": "X"}, headers=HTMX).status_code == 404
    assert client.get("/people?company=999").status_code == 404
    assert client.post("/people", data={"company": "Globex", "name": "No token"}).status_code == 403


def test_people_form_problems_keep_what_was_typed(client: TestClient, ctx: AppContext) -> None:
    """A problem re-renders the form with the message and the typed values; nothing is saved."""
    bad = client.post(
        "/people",
        data={"company": "Globex", "name": "Ana", "role": "Recruiter", "asked_on": "soon"},
        headers=HTMX,
    )
    assert bad.status_code == 200
    assert 'role="alert"' in bad.text and "Type the date you asked as YYYY-MM-DD" in bad.text
    assert 'value="Globex"' in bad.text and 'value="Recruiter"' in bad.text
    nameless = client.post("/people", data={"company": "", "name": "Ana"}, headers=HTMX)
    assert "Type the company&#39;s name." in nameless.text
    gone = client.post("/people", data={"scope": "999", "name": "Ana"}, headers=HTMX)
    assert "That company is no longer in your list." in gone.text
    with ctx.session_factory() as session:
        assert session.scalars(select(Contact)).all() == []
        assert session.scalars(select(Company)).all() == []  # the bad add didn't leave a company behind
    acme = _company(ctx)
    jo = _person(ctx, acme, name="Jo")
    edit = client.post(f"/people/{jo}", data={"name": " ", "role": "Editor"}, headers=HTMX)
    assert f'<details id="edit-contact-{jo}" class="edit-contact" open>' in edit.text
    assert "Type the person&#39;s name." in edit.text and 'value="Editor"' in edit.text
    prefilled = client.get("/people?new_company=Hooli%20%26%20Co").text
    assert 'value="Hooli &amp; Co"' in prefilled


def test_people_show_on_companies_jobs_and_applications(client: TestClient, ctx: AppContext) -> None:
    """Companies rows, job pages and the tracker drawer say who you know there."""
    now = ctx.clock.now()
    with ctx.session_factory() as session:  # insert_job commits, so no session.begin() here
        job = insert_job(session, source="greenhouse", posted=now, now=now, company="Initech")
        other = insert_job(session, source="greenhouse", posted=now, now=now, company="Umbrella")
        app = track_job(session, job.id, "applied", now, TrackerConfig.from_context(ctx))
        manual = create_application(
            session, ApplicationInput(title="Writer", company="Hooli"), now, TrackerConfig.from_context(ctx)
        )
        for row in session.scalars(select(Company)):
            row.watched = True
        session.commit()
        job_id, other_id, app_id, manual_id, initech = job.id, other.id, app.id, manual.id, job.company_id
    _person(ctx, initech, name="Jo Park", role="Editor", referral="asked")

    companies = client.get("/companies").text
    assert (
        f'<a class="people-link" href="/people?company={initech}">1 person · Asked for a referral'
        '<span class="visually-hidden"> at Initech</span></a>'
    ) in companies
    assert "Know someone here?" in companies and '<a href="/people">People you know</a>' in companies

    job_page = client.get(f"/jobs/{job_id}").text
    assert "You know 1 person at Initech (asked for a referral)." in job_page
    assert "Know someone at Umbrella?" in client.get(f"/jobs/{other_id}").text

    drawer = client.get(f"/tracker/{app_id}", headers=HTMX).text
    assert '<h3 id="people-heading">People at Initech</h3>' in drawer
    assert "<strong>Jo Park</strong> · Editor: Asked for a referral" in drawer
    manual_drawer = client.get(f"/tracker/{manual_id}", headers=HTMX).text
    assert (
        '<a href="/people?new_company=Hooli#add-contact">Add someone you know at Hooli</a>' in manual_drawer
    )


def _only_contact(ctx: AppContext, name: str) -> Contact:
    with ctx.session_factory() as session:
        found = session.scalars(select(Contact).where(Contact.name == name)).one()
        session.expunge(found)
        return found
