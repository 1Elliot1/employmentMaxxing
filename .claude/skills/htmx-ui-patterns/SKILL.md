---
name: htmx-ui-patterns
description: Conventions and copy-ready patterns for EmploymentMaxxing's server-rendered UI (FastAPI + Jinja2 + vendored HTMX) under a strict Content-Security-Policy with no inline scripts, styles or event handlers. Covers full-page vs partial responses, filter forms that sync the URL, polling progress, CSRF headers, kanban drag-and-drop with a keyboard alternative, accessibility, relative times, and Playwright E2E with axe checks. Use it whenever you create or edit a template, route that renders HTML, static JS/CSS, form, HTMX attribute or E2E test, and whenever a page breaks in the browser with a CSP error.
---

# HTMX UI patterns for EmploymentMaxxing

EmploymentMaxxing's UI is plain server-rendered HTML with HTMX for interactivity. That keeps installation free of Node and keeps the app simple for a non-technical user. The hard constraint is the CSP (SPEC NFR-SEC-2):

```
default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'
```

So **no inline `<script>`, no `style="…"` attributes, no `onclick=`/`on*=` handlers, no `hx-on:*`, no `javascript:` URLs.** This is deliberate. Job descriptions come from thousands of third-party sites, and if sanitization ever slips, the CSP is the second wall. Keeping it strict means writing UI code in a particular way, which this skill lays out.

## File layout
```
src/employmentmaxxing/web/templates/
  base.html                 # <head>, nav, flash area, htmx config meta, CSRF header, skip link
  pages/<page>.html         # full pages: extend base.html
  partials/<thing>.html     # fragments returned to HTMX requests
src/employmentmaxxing/web/static/
  vendor/htmx.min.js  vendor/Sortable.min.js  vendor/pico.min.css   # pinned versions noted in static/vendor/VERSIONS.txt
  css/app.css               # all styling, incl. .htmx-indicator rules and score-bucket classes
  js/app.js                 # all behavior: event delegation + data-* attributes
```

## base.html essentials
```html
<!doctype html>
<html lang="en" data-theme="auto">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="htmx-config"
        content='{"includeIndicatorStyles": false, "allowEval": false, "allowScriptTags": false, "selfRequestsOnly": true}'>
  <link rel="stylesheet" href="{{ url_for('static', path='vendor/pico.min.css') }}">
  <link rel="stylesheet" href="{{ url_for('static', path='css/app.css') }}">
  <script src="{{ url_for('static', path='vendor/htmx.min.js') }}" defer></script>
  <script src="{{ url_for('static', path='js/app.js') }}" defer></script>
  <title>{% block title %}EmploymentMaxxing{% endblock %}</title>
</head>
<body hx-headers='{"X-CSRF-Token": "{{ csrf_token }}"}'>
  <a class="skip-link" href="#main">Skip to content</a>
  …nav…
  <main id="main" tabindex="-1">{% block content %}{% endblock %}</main>
</body></html>
```
Why each line matters:
- `includeIndicatorStyles: false`: by default HTMX injects a `<style>` tag, which the CSP blocks. Put `.htmx-indicator` rules in `app.css` instead.
- `allowEval: false`: disables HTMX features that evaluate code (`hx-on`, `js:` values). They'd be blocked by the CSP anyway, and disabling them makes the failure loud.
- `hx-headers` on `<body>`: every HTMX request carries the CSRF token. The server also checks `HX-Request` and `Origin` (see the `local-app-security` skill).

## Full page vs partial
One route serves both, which keeps URLs shareable (AT-SEARCH-10) and makes refresh and back work:
```python
def wants_partial(request: Request) -> bool:
    return (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-History-Restore-Request") != "true"
    )


@router.get("/search")
async def search(request: Request, filters: SearchFilters = Depends()):
    results = await search_service.run(filters)
    template = "partials/results.html" if wants_partial(request) else "pages/search.html"
    response = templates.TemplateResponse(request, template, {"results": results, "filters": filters})
    response.headers["Vary"] = "HX-Request"  # don't let the browser cache mix fragments and pages
    return response
```
History-restore requests must get the full page, or a back-navigation renders a bare fragment.

## Filter form that syncs the URL
```html
<form id="filters" hx-get="/search" hx-target="#results" hx-push-url="true"
      hx-trigger="change, input changed delay:350ms from:#q, submit"
      hx-indicator="#results-loading">
  <label for="q">Search</label>
  <input id="q" name="q" type="search" value="{{ filters.q or '' }}">
  <label for="posted_within">Posted within</label>
  <select id="posted_within" name="posted_within">…</select>
  …
  <noscript><button type="submit">Apply filters</button></noscript>
</form>
<p id="results-loading" class="htmx-indicator" role="status">Loading…</p>
<section id="results" aria-live="polite" aria-busy="false">{% include "partials/results.html" %}</section>
```
Parameter names must match SPEC FR-602 exactly, because the tests use them. Always render the form from the current `filters`, so a pasted URL restores the full UI state.

## Polling a background refresh
```html
<div id="refresh-status" hx-get="/refresh/status" hx-trigger="every 2s" hx-swap="outerHTML">…</div>
```
When the refresh finishes, have the endpoint respond with **HTTP 286**. HTMX stops polling on that status. Render the final state in that response.

## Behavior that needs JavaScript
Put it all in `static/js/app.js`, use event delegation and `data-*` attributes, and re-initialize on `htmx:load` (which fires for swapped-in content too):
```js
// app.js: no inline handlers anywhere; everything is wired here.
document.addEventListener("htmx:load", (evt) => {
  evt.detail.elt.querySelectorAll("[data-kanban-column]").forEach(initKanbanColumn);
});
function initKanbanColumn(col) {
  if (col.dataset.ready) return; col.dataset.ready = "1";
  Sortable.create(col, { group: "apps", animation: 120, onEnd: (e) => {
    const id = e.item.dataset.applicationId, status = e.to.dataset.kanbanColumn;
    htmx.ajax("POST", `/tracker/${id}/status`, { values: { status }, target: `#app-${id}`, swap: "outerHTML" });
  }});
}
document.addEventListener("htmx:afterSwap", (evt) => {   // move focus to new content for screen readers
  const heading = evt.detail.target.querySelector("[data-focus-on-swap]");
  if (heading) heading.focus();
});
```
Keyboard shortcuts for triage (`j/k/s/d/o/a`, FR-605) also go in `app.js`. Ignore keystrokes while focus is in an input, textarea or select.

**Kanban keyboard alternative (required, NFR-A11Y-1):** every card has a small form that works without drag-and-drop:
```html
<form hx-post="/tracker/{{ app.id }}/status" hx-target="#app-{{ app.id }}" hx-swap="outerHTML" hx-trigger="change">
  <label for="move-{{ app.id }}" class="visually-hidden">Move “{{ app.snapshot.title }}” to</label>
  <select id="move-{{ app.id }}" name="status">{% for s in statuses %}<option value="{{ s }}" {{ 'selected' if s == app.status }}>{{ s|title }}</option>{% endfor %}</select>
</form>
```

## Rendering third-party HTML safely
Jinja autoescaping stays on. The only HTML rendered unescaped is HTML that went through the central sanitizer, and that's enforced by type rather than by discipline:
```python
class SanitizedHtml(str):
    """Only normalize.text.sanitize_html() may construct this."""


def sanitized(value: object) -> Markup:
    if not isinstance(value, SanitizedHtml):
        raise TypeError("refusing to render unsanitized HTML")
    return Markup(value)


templates.env.filters["sanitized"] = sanitized
```
Templates use `{{ job.description_html|sanitized }}`, **never `|safe`**.

## Template lint test (keeps all of the above true)
Add `tests/integration/web/test_template_lint.py` (supports AT-SEC-01). It scans `templates/**/*.html` and fails on: `<script` without `src=`, ` style=`, `\son[a-z]+=`, `hx-on`, `javascript:`, `|safe`. It also renders every page with the demo data and asserts the CSP header is present.

## Visual and UX conventions
- **Score chips:** a bucket class plus text (`<span class="score score--good">72 · Good</span>`). Never color alone.
- **Posted badge:** `<time datetime="2026-12-07T00:00:00Z" title="Dec 7, 2026, 7:00 PM EST">2 days ago</time>`, with ✓ for exact, `~` for approx, `≥` for lower bound, and a tooltip naming the date source. Compute relative time server-side in the user's time zone (NFR-UX-1).
- **Buttons are `<button>`, links are `<a>`.** Every input has a `<label>`. Use a `.visually-hidden` class for screen-reader-only labels (in app.css, not inline styles).
- **Empty states** explain the next action ("Turn on more sources" with a link to /sources).
- **Dark mode** via `prefers-color-scheme` in CSS (Pico handles most of it).

## E2E tests (Playwright) and accessibility
See `references/e2e_playwright.md` for the live-server fixture, CSP-violation capture, the axe scan and keyboard-only journeys.
