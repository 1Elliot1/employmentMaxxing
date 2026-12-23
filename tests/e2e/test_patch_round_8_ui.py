"""Patch round 8 in the browser (docs/PROBLEMS.md P-102, P-105, P-106): a key held down acts once,
a second change on People shows, and a refused YAML file says what's wrong."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

from playwright.sync_api import Page, expect

from employmentmaxxing.runtime import open_context
from employmentmaxxing.saved_searches import create_saved
from emx_testing import insert_job


def _triage_of_five(data_dir: Path) -> int:
    ctx = open_context(data_dir, log_to_file=False)
    try:
        with ctx.session_factory() as session:
            now = ctx.clock.now()
            for n in range(5):
                insert_job(
                    session, source="lever", posted=now - timedelta(hours=n + 1), now=now, title=f"Writer {n}"
                )
            saved = create_saved(session, "Writers", "q=title:writer&posted_within=any", now)
            session.commit()
            return int(saved.id)
    finally:
        ctx.close()


def test_P105_holding_a_triage_key_acts_once(
    page_strict: Page, mocked_server_and_data: tuple[str, Path]
) -> None:
    """Holding "d" dismisses one job, not the whole queue; holding "j" still skims through it."""
    url, data_dir = mocked_server_and_data
    _triage_of_five(data_dir)
    page = page_strict
    page.goto(url + "/triage")
    page.get_by_role("button", name="Triage \u201cWriters\u201d").click()
    position = page.locator(".triage-position")
    expect(position).to_have_text("Job 1 of 5")

    page.keyboard.down("d")
    expect(position).to_have_text("Job 2 of 5")
    for _ in range(6):  # what a browser sends while the key stays down
        page.keyboard.down("d")
        page.wait_for_timeout(100)
    expect(position).to_have_text("Job 2 of 5")
    page.keyboard.up("d")
    page.keyboard.press("d")
    expect(position).to_have_text("Job 3 of 5")

    page.keyboard.down("j")
    expect(position).to_have_text("Job 4 of 5")
    page.keyboard.down("j")
    expect(position).to_have_text("Job 5 of 5")
    page.keyboard.up("j")


def test_P102_every_change_on_people_shows(
    page_strict: Page, mocked_server_and_data: tuple[str, Path]
) -> None:
    url, _ = mocked_server_and_data
    page = page_strict
    page.goto(url + "/people")
    for name in ("Jo Park", "Kim Lee"):
        add = page.locator("#add-contact")
        add.get_by_label("Company").fill("Wayfarer Press")
        add.get_by_label("Name").fill(name)
        add.get_by_role("button", name="Add person").click()
        expect(page.locator("#people-notice")).to_have_text(f"Added {name}.")

    for role in ("Content lead", "Head of content"):  # the same person twice: the same address
        person = page.locator("li.contact", has_text="Jo Park")
        person.locator("summary", has_text="Edit").click()
        person.get_by_label("Their job").fill(role)
        person.get_by_role("button", name="Save Jo Park").click()
        expect(page.locator("li.contact", has_text="Jo Park")).to_contain_text(role)
        expect(page.locator("li.contact", has_text="Jo Park").locator("details[open]")).to_have_count(0)

    page.on("dialog", lambda dialog: dialog.accept())
    for name in ("Jo Park", "Kim Lee"):
        page.get_by_role("button", name=f"Remove {name}").click()
        expect(page.locator("li.contact", has_text=name)).to_have_count(0)
    expect(page.locator("#people-notice")).to_have_text("Removed.")


def test_P106_the_yaml_editor_says_what_is_wrong(page_strict: Page, demo_server: str) -> None:
    page = page_strict
    page.goto(demo_server + "/profiles/yaml")
    page.get_by_label("role_profiles.yaml").fill("profiles:\n  - id: [unclosed\n")
    page.get_by_role("button", name="Save").click()
    notice = page.locator(".notice--problem")
    expect(notice).to_contain_text(re.compile(r"Not saved: role_profiles\.yaml is not valid YAML \(line \d"))
    expect(page.get_by_label("role_profiles.yaml")).to_have_value(re.compile("unclosed"))
