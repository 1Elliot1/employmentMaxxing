"""End-to-end journeys (docs/ACCEPTANCE.md §3.14) in a real browser against a real server."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect


def test_E2E_01_first_run_load_sample_data(page_strict: Page, empty_server: str) -> None:
    """E2E-01: wizard (Copywriting & Content, Remote (US), scraper off) -> sample data -> 20+ results."""
    page = page_strict
    page.goto(empty_server + "/")
    expect(page).to_have_url(empty_server + "/setup")
    expect(page.get_by_role("heading", level=1)).to_contain_text("Welcome")
    page.get_by_label("Copywriting & Content").check()
    page.get_by_label("Locations, one per line").fill("Remote (US)")
    scraper = page.get_by_label("Turn on the scraper plugin")
    expect(scraper).to_be_disabled()
    expect(scraper).not_to_be_checked()
    page.get_by_role("button", name="Save and start searching").click()
    page.wait_for_url(re.compile(r"/search\?welcome=1&profile=copywriting-content$"))  # P-019
    expect(page.get_by_text("You're set up.")).to_be_visible()
    expect(page.get_by_role("heading", name="No jobs yet")).to_be_visible()
    page.get_by_role("button", name="Load sample data").click()
    page.wait_for_url(empty_server + "/search?sort=newest")  # every sample job, not just the profile's
    cards = page.locator("article.card")
    expect(cards.first).to_be_visible()
    assert cards.count() >= 20
    for index in range(cards.count()):
        posted = cards.nth(index).locator("time.posted")
        expect(posted).to_contain_text("Posted")
        assert posted.get_attribute("datetime")
        assert posted.get_attribute("title")


def test_E2E_02_date_first_search(page_strict: Page, demo_server: str) -> None:
    """E2E-02: Posted within 3 days + Remote + min score 55 -> every card is <= 3 days old and scores >= 55;
    opening one shows the score breakdown."""
    page = page_strict
    page.goto(demo_server + "/search")
    with page.expect_response(lambda r: "/search?" in r.url and r.status == 200):
        page.get_by_label("Posted within").select_option("3d")
    with page.expect_response(lambda r: "remote=remote" in r.url and r.status == 200):
        page.get_by_label("Remote", exact=True).check()
    with page.expect_response(lambda r: "min_score=55" in r.url and r.status == 200):
        page.get_by_label("Minimum Real Job Score (0-100)").fill("55")
        page.get_by_label("Minimum Real Job Score (0-100)").press("Tab")
    expect(page).to_have_url(re.compile(r"posted_within=3d.*remote=remote.*min_score=55"))
    cards = page.locator("article.card")
    expect(cards.first).to_be_visible()
    count = cards.count()
    assert count >= 1
    for index in range(count):
        card = cards.nth(index)
        age = float(card.get_attribute("data-age-days") or "99")
        assert age <= 3.0, f"card {index} is {age} days old"
        expect(card.locator("ul.chips")).to_contain_text("Remote")
        chip = card.locator("li.score")
        score = int(re.search(r"Score (\d+)", chip.inner_text()).group(1))  # type: ignore[union-attr]
        assert score >= 55, f"card {index} scores {score}"
        assert re.search(r"Score \d+ · (Strong|Good)", chip.inner_text())
        assert (chip.get_attribute("title") or "").startswith(f"Real Job Score {score}")
    first_title = cards.first.locator("h2 a")
    title = first_title.inner_text()
    first_title.click()
    expect(page.get_by_role("heading", level=1)).to_have_text(title)
    expect(page.get_by_role("heading", name="Real Job Score")).to_be_visible()
    breakdown = page.locator("ul.breakdown li")
    expect(breakdown.first).to_be_visible()
    assert breakdown.count() >= 1
    expect(page.locator("ul.breakdown")).to_contain_text("Posted")
    expect(page.get_by_role("heading", name="Where it's posted")).to_be_visible()


def test_save_and_dismiss_from_results(page_strict: Page, demo_server: str) -> None:
    """Save and Dismiss work through HTMX (same-origin + CSRF header) without a page reload."""
    page = page_strict
    page.goto(demo_server + "/search")
    save = page.get_by_role("button", name="Save", exact=True)  # the demo has saved some already
    card_id = page.locator("article.card").filter(has=save).first.get_attribute("id")
    card = page.locator(f"#{card_id}")
    card.get_by_role("button", name="Save", exact=True).click()
    expect(card.get_by_role("button", name="Saved")).to_be_visible()
    card.get_by_label("Reason for dismissing this job").select_option("too_senior")
    card.get_by_role("button", name="Dismiss").click()
    expect(card).to_contain_text("Dismissed (Too senior)")
    page.reload()
    expect(page.locator("article.card").first).to_be_visible()
    assert page.locator(f"#{card_id}").count() == 0  # dismissed jobs are hidden by default (AT-SEARCH-11)


def test_query_language_hint_in_the_browser(page_strict: Page, demo_server: str) -> None:
    page = page_strict
    page.goto(demo_server + "/search?posted_within=any")
    with page.expect_response(lambda r: "q=" in r.url and r.status == 200):
        page.get_by_label("Search jobs", exact=True).fill('"unclosed')
        page.get_by_label("Search jobs", exact=True).press("Enter")
    expect(page.locator("#results")).to_contain_text("searched for the words instead")


def test_E2E_04_add_company_by_url(page_strict: Page, mocked_server: str) -> None:
    """E2E-04: paste a Greenhouse URL (mocked API) -> detect -> confirm -> watched with its job count."""
    page = page_strict
    page.goto(mocked_server + "/companies")
    expect(page.get_by_role("heading", name="No watched companies yet")).to_be_visible()
    page.get_by_label("Company website, careers page or job board address").fill(
        "https://boards.greenhouse.io/acme"
    )
    page.get_by_role("button", name="Find job board").click()
    expect(page.locator("#check-result")).to_contain_text("Found Acme on Greenhouse with 4 open job(s).")
    page.get_by_role("button", name="Watch Acme").click()
    page.wait_for_url(re.compile(r"/companies\?tab=watched&added=\d+$"))
    row = page.locator("tr", has_text="Acme")
    expect(row).to_contain_text("Greenhouse")
    # P-046: its jobs are fetched at once, and the list updates itself when they're in (P-049).
    expect(row.locator("td").nth(2)).to_have_text("4")
    expect(page.get_by_role("link", name="Watched (1)")).to_be_visible()


def test_rename_company_keyboard_only(page_strict: Page, mocked_server: str) -> None:
    """ROADMAP C1: watch a company, then rename it with the keyboard alone (open the Rename
    control, type the name, tick "also use it for jobs", save) under the strict CSP."""
    page = page_strict
    page.goto(mocked_server + "/companies")
    page.get_by_label("Company website, careers page or job board address").fill(
        "https://boards.greenhouse.io/acme"
    )
    page.get_by_role("button", name="Find job board").click()
    page.get_by_role("button", name="Watch Acme").click()
    page.wait_for_url(re.compile(r"/companies\?tab=watched&added=\d+$"))
    page.locator("summary", has_text="Rename").focus()
    page.keyboard.press("Enter")
    name = page.get_by_label("New name for Acme")
    expect(name).to_be_visible()
    page.keyboard.press("Tab")
    expect(name).to_be_focused()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type("Acme Inc")
    page.keyboard.press("Tab")
    page.keyboard.press("Space")
    expect(page.get_by_label("Also use it for jobs already found and in your Tracker")).to_be_checked()
    page.keyboard.press("Tab")
    expect(page.get_by_role("button", name="Save name")).to_be_focused()
    page.keyboard.press("Enter")
    # Its 4 jobs were fetched as soon as it was watched (P-046), so the rename updates them too.
    page.wait_for_url(re.compile(r"/companies\?tab=watched&renamed=\d+&jobs=4&apps=0"))
    expect(page.get_by_role("status").filter(has_text="Renamed to")).to_have_text(
        "Renamed to \u201cAcme Inc\u201d. 4 jobs and 0 Tracker entries updated."
    )
    expect(page.locator("tr", has_text="Acme Inc")).to_contain_text("Greenhouse")


def test_E2E_05_sources_health_and_run_now(page_strict: Page, failing_source_server: str) -> None:
    """E2E-05: a failing source shows red status and an expandable error; "Run now" retries it."""
    page = page_strict
    page.goto(failing_source_server + "/sources")
    card = page.locator("#source-greenhouse")
    expect(card).to_contain_text("Not run yet")
    card.get_by_role("button", name="Run now Greenhouse").click()
    card = page.locator("#source-greenhouse")
    expect(card).to_have_class(re.compile(r"source-card--failed"), timeout=20_000)
    expect(card.locator(".badge--fail")).to_have_text("Failed")
    details = card.get_by_text("Show error details (1)")
    expect(card.get_by_text("HTTP 500 after 4 tries")).to_be_hidden()
    details.click()
    expect(card.get_by_text("HTTP 500 after 4 tries")).to_be_visible()
    expect(page.locator("#refresh-status")).to_contain_text("Failed")
    card.get_by_role("button", name="Run now Greenhouse").click()
    card = page.locator("#source-greenhouse")
    expect(card).to_have_class(re.compile(r"source-card--ok"), timeout=20_000)
    expect(card.locator(".badge--ok")).to_have_text("Working")
    expect(card).to_contain_text("4 new")


def test_form_submitted_right_after_a_swap_waits_for_htmx(page_strict: Page, jobs_only_server: str) -> None:
    """HTMX wires up swapped-in content a moment after inserting it. A form submitted in that gap
    (here: Mark applied straight after Save) must be held back and sent through HTMX, not posted
    by the browser itself, which the CSRF check refuses with a 403 page. The gap is widened to
    800 ms so the test is certain to land in it."""
    page = page_strict
    page.goto(jobs_only_server + "/search?posted_within=any")
    page.locator("article.card h2 a").first.click()
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    page.evaluate("htmx.config.defaultSettleDelay = 800")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("button", name="Saved")).to_be_visible()
    applied = page.get_by_role("button", name="Mark applied")
    expect(applied).to_be_visible()
    assert applied.evaluate("el => !!el.closest('.htmx-added')")
    applied.click()
    expect(page.locator(".tracked")).to_contain_text("In your tracker: Applied")
    assert "/track" not in page.url
