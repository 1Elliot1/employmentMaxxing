"""Accessibility: AT-A11Y-01 (axe-core finds no serious or critical problems) and AT-A11Y-02
(the core journey works with the keyboard alone)."""

from __future__ import annotations

import re

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Browser, Page, expect

PAGES = [
    "/today",
    "/search?posted_within=any",
    "/jobs/1",
    "/tracker",
    "/tracker?view=table",
    "/companies",
    "/settings",
    "/saved",
    "/insights",
    "/sources",
]


@pytest.mark.parametrize("path", PAGES)
@pytest.mark.parametrize("theme", ["terminal", "neon-noir", "synthwave", "light"])
def test_AT_A11Y_01_axe_finds_no_serious_problems(
    browser: Browser, demo_server: str, path: str, theme: str
) -> None:
    """AT-A11Y-01: axe-core on Today, Search, Job detail, Tracker (board and table), Companies, Settings
    (and the other main pages), in every theme (terminal red, Neon Noir, Synthwave, light): 0
    serious or critical violations.

    axe injects a script, so only this context bypasses the CSP; every other test runs under it.
    The demo server uses the default theme (terminal); the other runs switch the page's theme
    attribute the way the Settings choice does."""
    scheme = "light" if theme == "light" else "dark"
    context = browser.new_context(bypass_csp=True, color_scheme=scheme)  # type: ignore[arg-type]
    try:
        page = context.new_page()
        page.goto(demo_server + path)
        if theme != "terminal":
            page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
        page.evaluate("document.fonts.ready.then(() => true)")
        results = Axe().run(page)
        serious = [v for v in results.response["violations"] if v["impact"] in ("serious", "critical")]
        assert not serious, results.generate_report()
    finally:
        context.close()


@pytest.mark.parametrize("theme", ["terminal", "neon-noir", "synthwave", "light"])
def test_AT_A11Y_01_rename_company_form(browser: Browser, demo_server: str, theme: str) -> None:
    """AT-A11Y-01 for the Companies page's Rename form (ROADMAP C1), opened, in every theme. The
    demo companies are on the Discovered tab, and a closed form isn't checked by the page scan."""
    scheme = "light" if theme == "light" else "dark"
    context = browser.new_context(bypass_csp=True, color_scheme=scheme)  # type: ignore[arg-type]
    try:
        page = context.new_page()
        page.goto(demo_server + "/companies?tab=discovered")
        if theme != "terminal":
            page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
        page.locator("details.rename-company summary").first.click()
        expect(page.locator("details.rename-company form").first).to_be_visible()
        page.evaluate("document.fonts.ready.then(() => true)")
        results = Axe().run(page)
        serious = [v for v in results.response["violations"] if v["impact"] in ("serious", "critical")]
        assert not serious, results.generate_report()
    finally:
        context.close()


def _tab_to(page: Page, predicate: str, limit: int = 300) -> None:
    """Press Tab until the focused element matches a JS predicate (given `el`)."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if page.evaluate(
            f"(() => {{ const el = document.activeElement; return !!(el && ({predicate})); }})()"
        ):
            return
    raise AssertionError(f"Tab never reached an element where {predicate}")


def test_AT_A11Y_02_keyboard_only_journey(page_strict: Page, jobs_only_server: str) -> None:
    """AT-A11Y-02: run a search, open a job, save it, move it to Applied and set a reminder, with
    the keyboard only."""
    page = page_strict
    page.goto(jobs_only_server + "/search?posted_within=any")
    _tab_to(page, "el.id === 'q'")
    page.keyboard.type("writer")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"q=writer"))
    expect(page.locator("article.card").first).to_be_visible()
    _tab_to(page, "el.matches('article.card h2 a')")
    title = page.evaluate("document.activeElement.textContent")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1)).to_have_text(title)
    _tab_to(page, "el.tagName === 'BUTTON' && el.textContent.trim() === 'Save'")
    page.keyboard.press("Enter")
    expect(page.get_by_role("button", name="Saved")).to_be_visible()
    _tab_to(page, "el.tagName === 'BUTTON' && el.textContent.trim() === 'Mark applied'")
    page.keyboard.press("Enter")
    expect(page.locator(".tracked")).to_contain_text("In your tracker: Applied")
    _tab_to(page, "el.matches('.tracked a')")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1)).to_have_text(title)
    _tab_to(page, "el.id === 'f-next'")
    page.keyboard.press("ControlOrMeta+a")  # select all: Cmd+A on macOS, Ctrl+A elsewhere
    page.keyboard.type("Email the hiring manager")
    _tab_to(page, "el.id === 'f-due'")
    page.keyboard.type("12312026")  # Chromium's date field takes the digits in locale order
    _tab_to(page, "el.tagName === 'BUTTON' && el.textContent.trim() === 'Save changes'")
    page.keyboard.press("Enter")
    expect(page.locator("#application-detail")).to_contain_text("Saved.")
    expect(page.locator("#application-detail .chips")).to_contain_text(
        "Email the hiring manager: due Dec 31, 2026"
    )
