"""Resume and cover-letter versions (ROADMAP item 8) in the browser, under the strict CSP: a file is
added, picked in the tracker, opened, renamed and removed; and axe-core in every theme."""

from __future__ import annotations

import re

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Browser, Dialog, Page, expect

PDF = b"%PDF-1.7 a sample resume"


def _add(page: Page, base: str, name: str, filename: str) -> None:
    page.goto(base + "/tracker/files")
    form = page.locator("#add-file")
    form.get_by_label("Name").fill(name)
    form.get_by_label("File").set_input_files({"name": filename, "mimeType": "text/plain", "buffer": PDF})
    form.get_by_role("button", name="Add version").focus()
    page.keyboard.press("Enter")


def test_resume_from_upload_to_tracker(page_strict: Page, demo_server: str) -> None:
    page = page_strict
    _add(page, demo_server, "Security focus", "photo.png")
    expect(page.locator("#add-file [role=alert]")).to_contain_text("That kind of file can't be added.")
    expect(page.locator("#add-file").get_by_label("Name")).to_have_value("Security focus")

    _add(page, demo_server, "Security focus", "Jo Park.pdf")
    page.wait_for_url(re.compile(r"/tracker/files\?added=\d+#files-notice"))
    expect(page.locator("#files-notice")).to_have_text("Added “Security focus”.")

    page.goto(demo_server + "/tracker/new")
    page.get_by_label("Job title").fill("Security Engineer")
    expect(page.locator("#resume-versions option[value='Security focus']")).to_have_count(1)
    page.get_by_label("Resume version").fill("Security focus")
    page.get_by_role("button", name="Add to tracker").click()
    page.wait_for_url(re.compile(r"/tracker/\d+$"))
    with page.expect_download() as download:
        page.locator(".sent-files a", has_text="Security focus").click()
    assert download.value.suggested_filename == "Jo Park.pdf"
    assert download.value.path().read_bytes() == PDF
    application = page.url

    page.goto(demo_server + "/tracker/files")
    item = page.locator("li.contact", has_text="Security focus")
    expect(item).to_contain_text("Used for 1 application")
    item.locator("summary", has_text="Rename").focus()
    page.keyboard.press("Enter")
    item.get_by_label("New name").fill("Cloud security")
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/tracker/files\?saved=\d+#files-notice"))
    page.goto(application)
    expect(page.get_by_label("Resume version")).to_have_value("Cloud security")

    def accept(dialog: Dialog) -> None:
        assert dialog.message == (
            "Remove the file for “Cloud security”? Used for 1 application: the name stays there, "
            "but the file can't be opened any more. This can't be undone."
        )
        dialog.accept()

    page.goto(demo_server + "/tracker/files")
    page.once("dialog", accept)
    page.get_by_role("button", name="Remove Cloud security").focus()
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/tracker/files\?removed=1#files-notice"))
    expect(page.locator("ul.unfiled")).to_contain_text(["Cloud security"])


@pytest.mark.parametrize("theme", ["terminal", "neon-noir", "synthwave", "light"])
def test_AT_A11Y_01_files_page(browser: Browser, demo_server: str, theme: str) -> None:
    """AT-A11Y-01 for the page with a file on it and its rename form open."""
    scheme = "light" if theme == "light" else "dark"
    context = browser.new_context(bypass_csp=True, color_scheme=scheme)  # type: ignore[arg-type]
    try:
        page = context.new_page()
        _add(page, demo_server, f"Version {theme}", "cv.pdf")
        page.wait_for_url(re.compile(r"added="))
        if theme != "terminal":
            page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
        page.locator("li.contact", has_text=f"Version {theme}").locator("summary").click()
        page.evaluate("document.fonts.ready.then(() => true)")
        results = Axe().run(page)
        serious = [v for v in results.response["violations"] if v["impact"] in ("serious", "critical")]
        assert not serious, results.generate_report()
    finally:
        context.close()
