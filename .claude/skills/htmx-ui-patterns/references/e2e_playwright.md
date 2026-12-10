# E2E with Playwright (pytest-playwright)

Marker: `@pytest.mark.e2e`. Install the browsers once: `uv run playwright install chromium`.

## 1. Live server fixture (`tests/e2e/conftest.py`)
Start the real app against a temporary data dir with demo data. Disable the scheduler so it doesn't run refreshes mid-test (add a `--no-scheduler` serve option for this). Because the default pytest options include `--disable-socket`, E2E tests must opt back in to sockets so they can reach localhost.

```python
import socket, subprocess, sys, time, urllib.request
import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pytest_collection_modifyitems(items):
    for item in items:
        if "e2e" in item.keywords:
            item.add_marker(pytest.mark.enable_socket)  # pytest-socket opt-in for localhost


@pytest.fixture(scope="session")
def live_server(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("employmentmaxxing-e2e")
    port = _free_port()
    subprocess.run(
        [sys.executable, "-m", "employmentmaxxing", "demo", "--data-dir", str(data_dir)], check=True
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "employmentmaxxing",
            "serve",
            "--data-dir",
            str(data_dir),
            "--port",
            str(port),
            "--no-scheduler",
        ]
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{base}/api/health", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    else:
        proc.terminate()
        raise RuntimeError("server did not start")
    yield base
    proc.terminate()
    proc.wait(timeout=10)
```

## 2. Fail any test that triggers a CSP violation or JS error
```python
@pytest.fixture
def page_strict(page):
    problems: list[str] = []
    page.on(
        "console",
        lambda msg: (
            problems.append(msg.text)
            if msg.type == "error" and "Content Security Policy" in msg.text
            else None
        ),
    )
    page.on("pageerror", lambda exc: problems.append(str(exc)))
    yield page
    assert not problems, f"CSP violations / JS errors: {problems}"
```
Use `page_strict` in every journey test (E2E-01…05), so a stray inline script fails loudly (AT-SEC-01).

## 3. Accessibility scan (AT-A11Y-01)
Option A: the `axe-playwright-python` package (bundles axe-core; check its current API when you add it):
```python
from axe_playwright_python.sync_playwright import Axe


@pytest.mark.e2e
@pytest.mark.parametrize(
    "path", ["/search", "/jobs/1", "/tracker", "/tracker?view=table", "/companies", "/settings"]
)
def test_AT_A11Y_01_axe(browser, live_server, path):
    context = browser.new_context(bypass_csp=True)  # axe injects a script; our CSP would block it
    page = context.new_page()
    page.goto(live_server + path)
    results = Axe().run(page)
    serious = [v for v in results.response["violations"] if v["impact"] in ("serious", "critical")]
    assert not serious, results.generate_report()
```
Option B: vendor `axe.min.js` into `tests/e2e/vendor/` and use `page.add_script_tag(path=...)` in a `bypass_csp=True` context, then `page.evaluate("axe.run()")`.

`bypass_csp=True` is **only** for the axe context. Every other test runs with the real CSP.

## 4. Keyboard-only journey (AT-A11Y-02, AT-TRACK-07)
Drive the app with `page.keyboard.press("Tab")`, `Enter` and arrow keys only. Assert focus with `page.evaluate("document.activeElement.id")`. Move a tracker card with the "Move to" `<select>` (not drag). Then assert the card appears in the new column.

## 5. Drag and drop (AT-TRACK-07)
`page.drag_and_drop("#app-3", "[data-kanban-column=applied]")`, then wait for the HTMX swap (`page.wait_for_selector("[data-kanban-column=applied] #app-3")`) and reload to confirm it persisted.

## 6. Stable selectors
Prefer roles and labels (`page.get_by_role("button", name="Save")`, `page.get_by_label("Posted within")`). That doubles as an accessibility check. Add `data-testid` only where no accessible name exists.
