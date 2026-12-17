"""Patch round 4 in the browser (docs/PROBLEMS.md P-034, P-026): Saved searches fits a phone, and
Setup's sources step is short."""

from __future__ import annotations

from playwright.sync_api import Browser, expect


def test_P034_saved_searches_fit_a_phone_and_stay_a_table_on_a_desktop(
    browser: Browser, demo_server: str
) -> None:
    """At 375 px nothing runs off the right: each search is a card with Email me and its actions on
    screen. At desktop width it's still a table."""
    phone = browser.new_context(viewport={"width": 375, "height": 812})
    try:
        page = phone.new_page()
        page.goto(demo_server + "/saved")
        row = page.locator(".saved-table tbody tr").first
        expect(row).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        scroller = page.locator("#saved-list .table-scroll")
        assert scroller.evaluate("el => el.scrollWidth <= el.clientWidth")
        for control in (
            row.get_by_role("button", name="Email me", exact=False),
            row.get_by_role("link", name="Open", exact=False),
            row.get_by_role("button", name="Delete", exact=False),
        ):
            box = control.first.bounding_box()
            assert box is not None and box["x"] + box["width"] <= 375, f"{box} runs off the screen"
        assert row.evaluate("el => getComputedStyle(el).display") == "block"
        notify = row.locator(".saved-table__notify")
        assert "Email me" in notify.evaluate("el => getComputedStyle(el, '::before').content")
    finally:
        phone.close()
    desktop = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = desktop.new_page()
        page.goto(demo_server + "/saved")
        row = page.locator(".saved-table tbody tr").first
        assert row.evaluate("el => getComputedStyle(el).display") == "table-row"
        expect(page.get_by_role("columnheader", name="Email me")).to_be_visible()
    finally:
        desktop.close()


def test_P026_setup_sources_step_folds_the_company_boards(browser: Browser, empty_server: str) -> None:
    """The company boards are one closed line that opens on a click; the plugin notice is folded."""
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = context.new_page()
        page.goto(empty_server + "/setup")
        boards = page.locator("details.setup-boards")
        assert boards.evaluate("el => el.open") is False
        expect(page.get_by_label("Greenhouse")).to_be_hidden()
        expect(page.get_by_label("Remotive", exact=False)).to_be_visible()
        boards.locator("summary").click()
        expect(page.get_by_label("Greenhouse")).to_be_visible()
        expect(page.locator("details.setup-notice .notice")).to_be_hidden()
        expect(page.get_by_label("Turn on the scraper plugin")).to_be_disabled()
    finally:
        context.close()
