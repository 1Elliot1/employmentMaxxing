"""A save that fails says so, and the message stays on show (docs/PROBLEMS.md P-173)."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import Page, Route, expect


def test_P173_a_failed_save_stays_on_show(page: Page, mocked_server_and_data: tuple[str, Path]) -> None:
    """Setup's button is at the bottom of a long page: the message is in view there, the header's own
    requests don't take it away, and the next thing the user does clears it."""
    url, _ = mocked_server_and_data
    failing = True

    def setup(route: Route) -> None:
        if route.request.method == "POST" and failing:
            route.fulfill(status=500, body="")
        else:
            route.continue_()

    page.route("**/setup", setup)
    page.goto(url + "/setup")
    page.get_by_label("Copywriting & Content").check()
    page.get_by_role("button", name="Save and start searching").click()
    message = page.get_by_role("alert").filter(has_text="Something went wrong (error 500)")
    expect(message).to_be_in_viewport()

    with page.expect_response("**/refresh/status*"):  # what a page asks by itself: a timer's request...
        page.evaluate("htmx.ajax('GET', '/refresh/status?idle=1', '#refresh-status')")
    with page.expect_response("**/refresh/status*"):  # ...and one of the app's own events
        page.evaluate("document.body.dispatchEvent(new CustomEvent('refresh-started'))")
    page.wait_for_timeout(200)
    expect(message).to_be_in_viewport()

    failing = False
    page.get_by_role("button", name="Save and start searching").click()
    page.wait_for_url("**/search?**")


def test_P173_not_responding_goes_away_when_it_answers(
    page: Page, mocked_server_and_data: tuple[str, Path]
) -> None:
    """ "Isn't responding" is taken back by the first request that gets through."""
    url, _ = mocked_server_and_data
    page.goto(url + "/search")
    page.route("**/refresh/status*", lambda route: route.abort())
    page.evaluate("htmx.ajax('GET', '/refresh/status?idle=1', '#refresh-status').catch(() => {})")
    message = page.get_by_role("alert").filter(has_text="The app isn't responding")
    expect(message).to_be_visible()
    page.unroute("**/refresh/status*")
    page.evaluate("htmx.ajax('GET', '/refresh/status?idle=1', '#refresh-status')")
    expect(message).to_be_hidden()
