"""Patch round 2 in the browser (docs/PROBLEMS.md P-005, P-011): Search on a phone shows results
first, and the dismiss reason stays on one line with its button."""

from __future__ import annotations

from playwright.sync_api import Browser, expect


def test_P005_filters_start_closed_on_a_phone_and_open_on_a_desktop(
    browser: Browser, demo_server: str
) -> None:
    """At 375 px the panel starts closed, so the first job is on the first screen; it still opens on a
    tap. At desktop width it stays open beside the results."""
    phone = browser.new_context(viewport={"width": 375, "height": 812})
    try:
        page = phone.new_page()
        page.goto(demo_server + "/search")
        panel = page.locator("details.filter-panel")
        assert panel.evaluate("el => el.open") is False
        first = page.locator("article.card").first
        expect(first).to_be_visible()
        box = first.bounding_box()
        assert box is not None and box["y"] < 812, f"first result starts {box} px down"
        panel.locator("summary").click()
        expect(page.get_by_label("Posted within")).to_be_visible()
    finally:
        phone.close()
    desktop = browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        page = desktop.new_page()
        page.goto(demo_server + "/search")
        assert page.locator("details.filter-panel").evaluate("el => el.open") is True
        dismiss = page.locator(".dismiss-form").first
        label, button = dismiss.locator("label"), dismiss.get_by_role("button", name="Dismiss")
        label_box, button_box = label.bounding_box(), button.bounding_box()
        assert label_box is not None and button_box is not None
        assert (
            abs(label_box["y"] + label_box["height"] / 2 - (button_box["y"] + button_box["height"] / 2)) < 8
        )
    finally:
        desktop.close()
