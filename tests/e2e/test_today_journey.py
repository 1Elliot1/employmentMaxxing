"""The Today page in a real browser (ROADMAP item 6): from Today into triage and back, keyboard only."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect

from employmentmaxxing.demo_tracker import DEMO_SAVED_SEARCH


def _tab_to(page: Page, predicate: str, limit: int = 200) -> None:
    """Press Tab until the focused element matches a JS predicate (given `el`)."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if page.evaluate(
            f"(() => {{ const el = document.activeElement; return !!(el && ({predicate})); }})()"
        ):
            return
    raise AssertionError(f"Tab never reached an element where {predicate}")


def _new_count(text: str) -> int:
    match = re.search(re.escape(DEMO_SAVED_SEARCH) + r": (\d+)\+? new", text)
    assert match, text
    return int(match.group(1))


def test_today_to_triage_and_back_keyboard_only(page_strict: Page, jobs_only_server: str) -> None:
    """Today lists the demo saved search's new jobs; Enter on its Triage button starts triage, `a` marks
    one applied, and back on Today the goal counts it and the search still lists the jobs not seen yet
    (P-035: starting Triage used to empty Today)."""
    page = page_strict
    page.goto(jobs_only_server + "/today")
    expect(page.get_by_role("heading", level=1)).to_have_text("Today")
    expect(page.get_by_role("link", name="Today", exact=True)).to_have_attribute("aria-current", "page")
    goal = page.locator(".today-goal")
    expect(goal).to_contain_text("0 of 5")
    triage = page.get_by_role("region", name="New jobs to triage")
    expect(triage).to_contain_text(DEMO_SAVED_SEARCH)
    before = _new_count(triage.inner_text())

    _tab_to(page, "el.tagName === 'BUTTON' && el.textContent.trim().startsWith('Triage')")
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/triage/\d+\?pos=0$"))
    page.keyboard.press("a")
    expect(page.locator("#triage-card")).to_contain_text("Marked applied")

    page.goto(jobs_only_server + "/today")
    expect(goal).to_contain_text("1 of 5")
    expect(goal).to_contain_text("4 to go.")
    expect(page.locator(".goal-day--today .goal-day__count")).to_have_text("1")
    expect(triage).to_contain_text(DEMO_SAVED_SEARCH)
    after = _new_count(triage.inner_text())
    assert 0 < after < before, (before, after)  # the seen jobs left the count; the rest are still there
