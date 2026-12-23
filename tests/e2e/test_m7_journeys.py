"""M7 journeys in a real browser: save a search, then triage it from the keyboard (AT-TRIAGE-01)."""

from __future__ import annotations

import re

from playwright.sync_api import Page, Route, expect


def _stay_local(page: Page) -> None:
    """Answer any request that isn't to the local app with a stub, so "open listing" goes nowhere."""

    def stub(route: Route) -> None:
        route.fulfill(status=200, content_type="text/html", body="<p>stub listing</p>")

    page.context.route(re.compile(r"^https?://(?!127\.0\.0\.1[:/])"), stub)


def _position(page: Page) -> tuple[int, int]:
    text = page.locator(".triage-position").inner_text()
    match = re.search(r"Job (\d+) of (\d+)", text)
    assert match, text
    return int(match.group(1)), int(match.group(2))


def test_AT_TRIAGE_01_keyboard_triage_persists(page_strict: Page, real_links_server: str) -> None:
    """AT-TRIAGE-01: j/k move, s saves, d dismisses, o opens the listing in a new tab, a marks
    applied, ? shows the help; what was done is stored (checked through the JSON API)."""
    demo_server = real_links_server
    page = page_strict
    _stay_local(page)
    page.goto(demo_server + "/search?posted_within=any&q=title%3Awriter")
    page.get_by_text("Save this search").click()
    page.get_by_label("Name").fill("Writers (E2E)")
    page.get_by_role("button", name="Save search").click()
    expect(page.locator("#save-search")).to_contain_text("Saved as \u201cWriters (E2E)\u201d")

    page.goto(demo_server + "/triage")
    page.get_by_role("button", name="Triage \u201cWriters (E2E)\u201d").click()
    page.wait_for_url(re.compile(r"/triage/\d+\?pos=0$"))
    first, total = _position(page)
    assert first == 1 and total >= 4
    title_one = page.locator("#triage-title").inner_text()
    id_one = int(page.locator("#triage-title a").get_attribute("href").rsplit("/", 1)[1])  # type: ignore[union-attr]

    page.keyboard.press("j")
    expect(page.locator(".triage-position")).to_have_text(f"Job 2 of {total}")
    page.keyboard.press("k")
    expect(page.locator(".triage-position")).to_have_text(f"Job 1 of {total}")
    expect(page.locator("#triage-title")).to_have_text(title_one)

    page.keyboard.press("s")
    expect(page.locator("#triage-card")).to_contain_text("Saved. Next job:")
    expect(page.locator(".triage-position")).to_have_text(f"Job 2 of {total}")
    id_two = int(page.locator("#triage-title a").get_attribute("href").rsplit("/", 1)[1])  # type: ignore[union-attr]
    page.keyboard.press("d")
    expect(page.locator("#triage-card")).to_contain_text("Dismissed. Next job:")
    id_three = int(page.locator("#triage-title a").get_attribute("href").rsplit("/", 1)[1])  # type: ignore[union-attr]

    with page.expect_popup() as popup:
        page.keyboard.press("o")
    expect(popup.value.locator("body")).to_contain_text("stub listing")
    popup.value.close()

    page.keyboard.press("a")
    expect(page.locator("#triage-card")).to_contain_text("Marked applied")
    page.keyboard.press("?")
    expect(page.locator("#triage-help")).to_have_attribute("open", "")

    page.reload()  # the URL followed along, and everything above is stored
    expect(page.locator(".triage-position")).to_have_text(f"Job 4 of {total}")
    states = {
        job_id: page.request.get(f"{demo_server}/api/jobs/{job_id}").json()["state"]
        for job_id in (id_one, id_two, id_three)
    }
    assert states[id_one] == "saved" and states[id_two] == "dismissed" and states[id_three] == "seen"
    applications = page.request.get(f"{demo_server}/api/applications?status=applied").json()["applications"]
    assert any(app["job_id"] == id_three for app in applications)


def test_saved_searches_page_counts_and_opens(page_strict: Page, demo_server: str) -> None:
    """FR-801: the saved search is listed with its filters; Open goes to Search with its banner."""
    page = page_strict
    page.goto(demo_server + "/search?posted_within=any&remote=remote")
    page.get_by_text("Save this search").click()
    page.get_by_label("Name").fill("Remote anything")
    page.get_by_label("Email me new jobs from this search (daily email and alerts)").check()
    page.get_by_role("button", name="Save search").click()
    expect(page.locator("#save-search")).to_contain_text("Saved as")
    page.goto(demo_server + "/saved")
    row = page.locator("tr", has_text="Remote anything")
    expect(row).to_contain_text("Remote")
    expect(row.get_by_role("button", name=re.compile("^On"))).to_have_attribute("aria-pressed", "true")
    row.get_by_role("link", name=re.compile("^Open")).click()
    page.wait_for_url(re.compile(r"/search\?.*saved=\d+"))
    expect(page.locator(".notice--saved")).to_contain_text("Remote anything")


def test_triage_key_pressed_right_after_a_swap_still_goes_through_htmx(
    page_strict: Page, demo_server: str
) -> None:
    """FR-605: HTMX wires up a swapped-in card a moment after inserting it. A shortcut pressed in
    that gap must wait for it, not let the browser post the form itself (which the CSRF check
    rightly refuses with a 403 page). The gap is widened to 800 ms here so the test is certain to
    land in it."""
    page = page_strict
    _stay_local(page)
    page.goto(demo_server + "/search?posted_within=any&q=title%3Amanager")
    page.get_by_text("Save this search").click()
    page.get_by_label("Name").fill("Managers (E2E)")
    page.get_by_role("button", name="Save search").click()
    expect(page.locator("#save-search")).to_contain_text("Saved as")
    page.goto(demo_server + "/triage")
    page.get_by_role("button", name="Triage \u201cManagers (E2E)\u201d").click()
    page.wait_for_url(re.compile(r"/triage/\d+\?pos=0$"))
    _, total = _position(page)
    assert total >= 3

    page.evaluate("htmx.config.defaultSettleDelay = 800")
    page.keyboard.press("j")
    expect(page.locator(".triage-position")).to_have_text(f"Job 2 of {total}")
    assert page.evaluate("document.getElementById('triage-card').classList.contains('htmx-added')")
    page.keyboard.press("s")
    expect(page.locator("#triage-card")).to_contain_text("Saved. Next job:")
    expect(page.locator(".triage-position")).to_have_text(f"Job 3 of {total}")
    assert "/act" not in page.url


def test_sample_job_in_triage_has_no_listing_to_open(page_strict: Page, demo_server: str) -> None:
    """Sample jobs are marked and offer no listing: "o" opens nothing, the card says why."""
    page = page_strict
    _stay_local(page)
    page.goto(demo_server + "/search?posted_within=any&q=title%3Aeditor")
    page.get_by_text("Save this search").click()
    page.get_by_label("Name").fill("Editors (sample check)")
    page.get_by_role("button", name="Save search").click()
    expect(page.locator("#save-search")).to_contain_text("Saved as")
    page.goto(demo_server + "/triage")
    page.get_by_role("button", name="Triage \u201cEditors (sample check)\u201d").click()
    page.wait_for_url(re.compile(r"/triage/\d+\?pos=0$"))
    card = page.locator("#triage-card")
    expect(card.locator(".badge--sample")).to_have_text("Sample")
    expect(card).to_contain_text("Sample job: no real listing")
    expect(card.get_by_role("link", name=re.compile("Open listing"))).to_have_count(0)
    pages_before = len(page.context.pages)
    page.keyboard.press("o")
    page.wait_for_timeout(300)
    assert len(page.context.pages) == pages_before
