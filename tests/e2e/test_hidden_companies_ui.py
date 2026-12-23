"""Hiding companies for good, in a real browser (P-113, P-162)."""

from __future__ import annotations

from playwright.sync_api import Page, expect


def test_hide_a_company_from_the_search_page(page_strict: Page, demo_server: str) -> None:
    """From Search to the Settings list and back; the "Saved" message is in view (P-162)."""
    page = page_strict
    page.goto(demo_server + "/search?posted_within=any&company_include=globex")
    expect(page.locator("article.card").first).to_contain_text("Globex")
    for summary in page.locator("#filters details:not([open]) > summary").all():
        summary.click()
    page.get_by_role("link", name="add it in Settings").click()
    names = page.get_by_label("Never show jobs from")
    expect(names).to_be_in_viewport()
    names.fill("Globex")
    page.get_by_role("button", name="Save companies to hide").click()
    message = page.get_by_text("Saved: 1 company hidden everywhere.")
    expect(message).to_be_focused()
    expect(message).to_be_in_viewport()
    page.goto(demo_server + "/search?posted_within=any&company_include=globex")
    expect(page.locator("#results")).to_contain_text("No jobs match")
    page.goto(demo_server + "/settings#hidden-companies")  # leave the shared demo as it was
    page.get_by_label("Never show jobs from").fill("")
    page.get_by_role("button", name="Save companies to hide").click()
    expect(page.get_by_text("Saved: no companies hidden everywhere.")).to_be_in_viewport()
