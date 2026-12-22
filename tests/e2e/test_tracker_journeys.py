"""Tracker journeys in a real browser: E2E-03 and AT-TRACK-07 (drag and drop, keyboard only)."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect

MAX_TABS = 400


def test_E2E_03_triage_to_tracker(page_strict: Page, jobs_only_server: str) -> None:
    """E2E-03: save 2 jobs, dismiss 1 (too senior), mark 1 applied -> the Tracker shows 1 Saved and
    1 Applied, with a follow-up due date."""
    page = page_strict
    base = jobs_only_server
    page.goto(base + "/search")
    cards = page.locator("article.card")
    expect(cards.nth(2)).to_be_visible()
    ids = [cards.nth(i).get_attribute("id") for i in range(3)]
    titles = [page.locator(f"#{card_id} h2 a").inner_text() for card_id in ids]
    first, second, third = (page.locator(f"#{card_id}") for card_id in ids)

    first.get_by_role("button", name="Save", exact=True).click()
    expect(first.get_by_role("button", name="Saved")).to_be_visible()
    second.get_by_role("button", name="Save", exact=True).click()
    expect(second.get_by_role("button", name="Saved")).to_be_visible()
    third.get_by_label("Reason for dismissing this job").select_option("too_senior")
    third.get_by_role("button", name="Dismiss").click()
    expect(third).to_contain_text("Dismissed (Too senior)")
    first.get_by_role("button", name="Mark applied").click()
    expect(first).to_contain_text("In your tracker: Applied")
    expect(first).to_contain_text("Follow up due")

    page.get_by_role("navigation", name="Main").get_by_role("link", name="Tracker").click()
    page.wait_for_url(base + "/tracker")
    saved = page.locator("[data-kanban-column=saved] li.app-card")
    applied = page.locator("[data-kanban-column=applied] li.app-card")
    expect(saved).to_have_count(1)
    expect(applied).to_have_count(1)
    expect(page.locator("li.app-card")).to_have_count(2)
    expect(saved.first.locator("h3")).to_have_text(titles[1])
    expect(applied.first.locator("h3")).to_have_text(titles[0])
    expect(applied.first).to_contain_text(re.compile(r"Follow up: due [A-Z][a-z]{2} \d{1,2}, \d{4}"))


def test_AT_TRACK_07_drag_a_card_to_another_column(page_strict: Page, demo_server: str) -> None:
    """AT-TRACK-07 (drag): dropping a card on another column changes its status, and it sticks."""
    page = page_strict
    page.goto(demo_server + "/tracker")
    card = page.locator("[data-kanban-column=saved] li.app-card").first
    card_id = card.get_attribute("id")
    assert card_id
    # Start with the top of the board on screen, so Playwright needn't scroll mid-drag (a scroll
    # between mouse-down and the first move would start the drag on whatever card is then under it).
    page.locator("#col-saved").evaluate("heading => heading.scrollIntoView({block: 'start'})")
    with page.expect_request(lambda r: r.url.endswith("/status")) as sent:
        page.drag_and_drop(
            f"#{card_id}",
            "[data-kanban-column=screening]",
            source_position={"x": 5, "y": 5},
            target_position={"x": 20, "y": 10},
        )
    assert sent.value.url.endswith(f"/tracker/{card_id.removeprefix('app-')}/status")
    assert sent.value.post_data == "status=screening"
    expect(page.locator(f"[data-kanban-column=screening] #{card_id}")).to_be_visible()
    expect(page.locator(f"[data-kanban-column=saved] #{card_id}")).to_have_count(0)
    page.reload()
    expect(page.locator(f"[data-kanban-column=screening] #{card_id}")).to_be_visible()


def test_AT_TRACK_07_keyboard_only_move(page_strict: Page, demo_server: str) -> None:
    """AT-TRACK-07 (keyboard): Tab to a card's "Move to" menu, pick a status with the keyboard,
    Tab to Move, press Enter. The card moves and keeps keyboard focus; no mouse involved."""
    page = page_strict
    page.goto(demo_server + "/tracker")
    card_id = page.locator("[data-kanban-column=applied] li.app-card").first.get_attribute("id")
    assert card_id
    menu_id = "move-" + card_id.removeprefix("app-")
    for _ in range(MAX_TABS):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.id") == menu_id:
            break
    else:
        raise AssertionError(f"Tab never reached #{menu_id}")
    expect(page.locator(f"#{menu_id}")).to_have_accessible_name(re.compile(r"^Move to \(for .+\)$"))
    page.keyboard.press("i")  # type-ahead: the only status starting with I
    assert page.evaluate("document.activeElement.value") == "interviewing"
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.textContent").startswith("Move")
    with page.expect_response(lambda r: r.url.endswith("/status") and r.status == 200):
        page.keyboard.press("Enter")
    expect(page.locator(f"[data-kanban-column=interviewing] #{card_id}")).to_be_visible()
    expect(page.locator(f"#{menu_id}")).to_be_focused()
    page.reload()
    expect(page.locator(f"[data-kanban-column=interviewing] #{card_id}")).to_be_visible()


def test_P099_P101_typed_notes_and_moved_cards_survive_the_open_details(
    page_strict: Page, demo_server: str
) -> None:
    """With an application's details open: moving its card and then saving a note leaves the card
    where it was put; Enter in a field only saves; "Save and mark ... done" saves the note too."""
    page = page_strict
    page.goto(demo_server + "/tracker")
    link = page.locator("[data-kanban-column=applied] li.app-card h3 a").first
    app_id = (link.get_attribute("href") or "").rsplit("/", 1)[1]
    link.click()
    drawer = page.locator("#drawer")
    drawer.get_by_label("Next step", exact=True).fill("Send portfolio")
    drawer.get_by_label("Next step due").fill("2027-01-15")
    drawer.get_by_role("button", name="Save changes").click()
    expect(drawer.get_by_role("status")).to_have_text("Saved.")

    drawer.get_by_role("textbox", name="Notes").fill("Spoke to Dana")
    page.locator(f"#move-{app_id}").select_option("interviewing")
    page.locator(f"#app-{app_id}").get_by_role("button", name=re.compile("^Move")).click()
    moved = page.locator(f"[data-kanban-column=interviewing] #app-{app_id}")
    expect(moved).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith(f"/tracker/{app_id}") and r.status == 200):
        drawer.get_by_label("Tags").press("Enter")
    expect(drawer.get_by_label("Status")).to_have_value("interviewing")
    expect(drawer.get_by_role("textbox", name="Notes")).to_have_value("Spoke to Dana")
    expect(drawer.get_by_label("Next step", exact=True)).to_have_value("Send portfolio")
    expect(moved).to_be_visible()

    drawer.get_by_role("textbox", name="Notes").fill("Spoke to Dana, sent it")
    drawer.get_by_role("button", name="Save and mark “Send portfolio” done").click()
    expect(drawer.get_by_label("Next step", exact=True)).to_have_value("")
    expect(drawer.get_by_role("textbox", name="Notes")).to_have_value("Spoke to Dana, sent it")
    expect(drawer.get_by_role("button", name=re.compile("done$"))).to_have_count(0)


def test_tracker_drawer_table_and_insights(page_strict: Page, demo_server: str) -> None:
    """The drawer opens beside the board and closes back to its card; table view and Insights render."""
    page = page_strict
    page.goto(demo_server + "/tracker")
    link = page.locator("[data-kanban-column=applied] li.app-card h3 a").first
    title = link.inner_text()
    link.click()
    drawer = page.locator("#drawer")
    expect(drawer.get_by_role("heading", level=2)).to_have_text(title)
    expect(drawer.get_by_role("heading", level=2)).to_be_focused()
    expect(drawer).to_contain_text("History")
    drawer.get_by_role("button", name="Close").click()
    expect(drawer).to_be_empty()
    expect(link).to_be_focused()
    page.get_by_role("link", name="Table").click()
    expect(page.locator("table.tracker-table tbody tr").first).to_be_visible()
    page.goto(demo_server + "/insights")
    expect(page.get_by_role("heading", name="Response rate by where you found the job")).to_be_visible()
    expect(page.locator("tr.rate--low").first).to_contain_text("too few to judge")
