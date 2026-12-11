"""People you know and referrals (ROADMAP item 9) in the browser: added, changed and removed with the
keyboard alone under the strict CSP, and axe-core on the page with someone on it, in every theme."""

from __future__ import annotations

import re

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Browser, Dialog, Page, expect


def test_people_keyboard_only(page_strict: Page, demo_server: str) -> None:
    """Add a person at a new company, move the referral on, then remove them, with the keyboard."""
    page = page_strict
    page.goto(demo_server + "/people")
    add = page.locator("#add-contact")
    add.get_by_label("Company").focus()
    page.keyboard.type("Wayfarer Press")
    page.keyboard.press("Tab")
    expect(add.get_by_label("Name")).to_be_focused()
    page.keyboard.type("Jo Park")
    page.keyboard.press("Tab")
    page.keyboard.type("Content lead")
    add.get_by_label("Referral").focus()
    page.keyboard.type("Ask")  # type-ahead picks "Asked for a referral" (ArrowDown opens the menu on macOS)
    expect(add.get_by_label("Referral")).to_have_value("asked")
    add.get_by_role("button", name="Add person").focus()
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/people\?added=\d+#contact-\d+"))
    expect(page.locator("#people-notice")).to_have_text("Added Jo Park.")
    person = page.locator("li.contact", has_text="Jo Park")
    expect(person).to_contain_text("Content lead")
    expect(person.locator(".badge")).to_have_text("Asked for a referral")

    person.locator("summary", has_text="Edit").focus()
    page.keyboard.press("Enter")
    referral = person.get_by_label("Referral")
    expect(referral).to_be_visible()
    referral.focus()
    page.keyboard.type("Agr")  # type-ahead: "Agreed to refer me"
    expect(referral).to_have_value("agreed")
    person.get_by_role("button", name="Save Jo Park").focus()
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/people\?saved=\d+#contact-\d+"))
    expect(page.locator("li.contact", has_text="Jo Park").locator(".badge")).to_have_text(
        "Agreed to refer me"
    )

    def accept(dialog: Dialog) -> None:
        assert dialog.message == "Remove Jo Park from your list? This can't be undone."
        dialog.accept()

    page.once("dialog", accept)
    page.get_by_role("button", name="Remove Jo Park").focus()
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/people\?removed=1#people-notice"))
    expect(page.locator("#people-notice")).to_have_text("Removed.")
    expect(page.locator("li.contact", has_text="Jo Park")).to_have_count(0)


@pytest.mark.parametrize("theme", ["terminal", "neon-noir", "synthwave", "light"])
def test_AT_A11Y_01_people_page(browser: Browser, demo_server: str, theme: str) -> None:
    """AT-A11Y-01 for the People page (ROADMAP item 9) with someone on it and the Edit form open, in
    every theme: 0 serious or critical violations."""
    scheme = "light" if theme == "light" else "dark"
    context = browser.new_context(bypass_csp=True, color_scheme=scheme)  # type: ignore[arg-type]
    try:
        page = context.new_page()
        page.goto(demo_server + "/people")
        add = page.locator("#add-contact")
        add.get_by_label("Company").fill(f"Axe Check {theme}")
        add.get_by_label("Name").fill(f"Sam {theme}")
        add.get_by_label("How to reach them").fill("sam@example.com")
        add.get_by_role("button", name="Add person").click()
        page.wait_for_url(re.compile(r"/people\?added="))
        if theme != "terminal":
            page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
        page.locator("li.contact", has_text=f"Sam {theme}").locator("summary").click()
        page.evaluate("document.fonts.ready.then(() => true)")
        results = Axe().run(page)
        serious = [v for v in results.response["violations"] if v["impact"] in ("serious", "critical")]
        assert not serious, results.generate_report()
    finally:
        context.close()
