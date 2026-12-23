---
name: local-app-security
description: Security patterns and review checklist for EmploymentMaxxing as a localhost web app that fetches untrusted third-party content. Covers SSRF-guarded fetching of user-supplied URLs, HTML sanitization with nh3, strict CSP and security headers, CSRF/Origin/Host (DNS-rebinding) checks, 127.0.0.1 binding, secret handling and log scrubbing, safe YAML, and dependency auditing, with reference implementations and the matching AT-SEC tests. Use it whenever you touch URL fetching from user input (add-company, detect, liveness checks, redirect resolution), anything that renders job descriptions or notes, middleware or request handling, settings/secrets/logging, the serve command, or when doing the M8 security review.
---

# Local-app security for EmploymentMaxxing

"It only runs on localhost" isn't a security model. A web page open in another tab can send requests to `127.0.0.1:8765` (CSRF), DNS rebinding can make a hostile domain resolve to localhost, and every job description is HTML written by strangers. EmploymentMaxxing also makes outbound requests to URLs a user pastes in, which is the classic SSRF setup. The requirements are SPEC NFR-SEC-1…7. This skill shows how to meet them and how to prove it.

## Threats → controls → tests

| Threat | Control | Where | Proof |
|---|---|---|---|
| XSS via job descriptions / notes | `nh3` allowlist sanitizer; `SanitizedHtml` type + `|sanitized` filter; strict CSP | `normalize/text.py`, `web/app.py` | AT-NORM-06, AT-SEC-01, AT-SEC-06 |
| CSRF from other browser tabs | require `HX-Request` or CSRF token **and** same-origin `Origin`; `SameSite=Strict` cookie | `web/security.py` | AT-SEC-02 |
| DNS rebinding | Host allowlist (`TrustedHostMiddleware`) | `web/app.py` | AT-SEC-03 |
| Exposure on LAN | bind 127.0.0.1; refuse other hosts without explicit flag + banner | `cli.py` | AT-PLAT-02/03 |
| SSRF via pasted URLs / redirects | resolve + block non-public IPs on **every hop**, http(s) only, ports 80/443, size and time caps | `ingest/http.py` (`safe_fetch`) | AT-SEC-04 |
| Secret leakage | `.env`/keyring only; masked in UI; log filter; quiet httpx loggers; fixture scrubber | `config.py`, `logging.py` | AT-SEC-05, AT-SRC-09, Q7 |
| Code execution from data | `yaml.safe_load` only; no pickle/eval/exec | everywhere | AT-SEC-07 |
| Vulnerable dependencies | `uv.lock` pinning; `pip-audit` in the gate | CI | Q8 |
| Unwanted outbound traffic | only enabled sources contacted; no telemetry | orchestrator | AT-PRIV-01 |

## 1. SSRF-guarded fetching
Reference implementation: `references/ssrf_guard.py` (stdlib checks + an httpx manual-redirect loop). Rules:
- Schemes: `http`, `https` only. Ports: 80/443 by default (configurable allowlist).
- Resolve the hostname (`getaddrinfo`) and require **every** returned address to be public (`ip.is_global` and not multicast). Unwrap IPv4-mapped IPv6 before checking. Reject IP literals that aren't public, including `0.0.0.0`, `169.254.169.254` and `[::1]`.
- `follow_redirects=False`. Re-validate each `Location` yourself, max 5 hops.
- Stream the body with a 5 MB cap and a 10 s total timeout.
- The guard applies to **user-influenced** URLs: add-company/detect, saved-job liveness checks (FR-504), Adzuna redirect resolution, JSON-LD job pages. Fixed, documented API hosts (boards-api.greenhouse.io and the like) go through the normal client, but they still use the guard's scheme/port checks.
- DNS can change between the check and the connect (TOCTOU). The app closes this in `ingest/addresses.py` (D-119): every `HttpClient` connects only to an address it checked, with TLS SNI and Host unchanged. The reference pins nothing. Behind a proxy, the proxy looks names up.
- A source's requests go only to the hosts in its `ConnectorPolicy.hosts`, over https (P-090). Read pages with `ingest/html_parser.py`, never `html.parser`, which takes quadratic time on broken tags (P-127).

## 2. HTML sanitization
```python
import html, nh3

ALLOWED_TAGS = {
    "p",
    "br",
    "ul",
    "ol",
    "li",
    "strong",
    "em",
    "b",
    "i",
    "a",
    "h1",
    "h2",
    "h3",
    "h4",
    "blockquote",
}


def sanitize_html(raw: str, *, entity_escaped: bool = False) -> SanitizedHtml:
    text = html.unescape(raw) if entity_escaped else raw  # Greenhouse `content` is entity-escaped
    clean = nh3.clean(
        text,
        tags=ALLOWED_TAGS,
        attributes={"a": {"href"}},
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer nofollow",
    )
    return SanitizedHtml(clean)
```
Notes (markdown) are rendered to HTML and then pass through the same function. Test with an XSS corpus that includes `<script>`, `<img src=x onerror=…>`, `<svg onload>`, `<a href="javascript:…">`, `<a href=" javascript:…">` (leading space), `<iframe>`, `<style>`, `<form>`, `<math>`/`<svg>` with nested `<style>`, and entity-encoded variants.

## 3. Web hardening (middleware, headers, bind)
Reference: `references/web_hardening.py` (Starlette/FastAPI). Key points:
- `TrustedHostMiddleware(allowed_hosts=["127.0.0.1", "localhost"])`. It ignores the port.
- CSRF middleware for unsafe methods (POST/PUT/PATCH/DELETE): require `Origin` (fall back to `Referer`) to equal the app's own origin, **and** require either `HX-Request: true` or a matching `X-CSRF-Token`. A cross-site page can't set custom headers without a CORS preflight, which EmploymentMaxxing never grants (no CORS middleware).
- Security headers on every response: the exact CSP from NFR-SEC-2, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: same-origin`. **Don't use `no-referrer`:** browsers then send `Origin: null` on same-origin POSTs, and the CSRF check breaks.
- Session/CSRF cookie: `HttpOnly; SameSite=Strict; Path=/`. (No `Secure` flag, because this is plain-http localhost.)
- `employmentmaxxing serve` defaults to host `127.0.0.1`. Any other host needs `--i-understand-this-exposes-my-data`, prints a warning, and shows a persistent UI banner (NFR-SEC-1). Don't add a `0.0.0.0` default to the Docker image either. Publish to `127.0.0.1:8765` in `compose.yaml`.

## 4. Secrets and logging
- Load secrets from `<data_dir>/.env` (python-dotenv) or the OS keyring. Never from `config.toml`, the DB, or a CLI flag (which lands in shell history).
- In the UI, show `••••last4` with a reveal toggle. Exports and "export setup" exclude secrets (FR-105).
- **httpx logs full request URLs at INFO**, including Adzuna's `app_key` query param. Set `logging.getLogger("httpx").setLevel(WARNING)` and `"httpcore"` likewise. Log your own sanitized URL (secret params replaced by `<redacted>`).
- Install a `logging.Filter` on the root handler that replaces every loaded secret value, and patterns like `app_key=…`, `Authorization-Key: …` and `Bearer …`, with `<redacted>`. AT-SEC-05 seeds `CANARY-SECRET-<random>` as a fake key, runs a refresh, export and error page, then greps logs, DB, exports and responses for it.
- Error pages show a friendly message plus an expandable traceback **with the same redaction**. No tracebacks at all if `--host` is non-local.

## 5. Grep-style guard tests (cheap, effective)
In `tests/unit/test_code_policies.py`:
- no `yaml.load(` without `Loader=SafeLoader` (better still, only `safe_load`); no `pickle`, `eval(`, `exec(`, or `subprocess` with `shell=True` in `src/`
- no `|safe` in templates; no `verify=False` in httpx calls
- no config keys or CLI options named like `linkedin_password`, `cookie`, `proxy` (the AT-JSPY-03 scraper policy)
- `datetime.now(` only inside the clock module

## 6. M8 security review procedure
1. Run the full gate (`milestone-gate` skill). Q8 must be clean.
2. Walk the threat table above. For each row, open the control's code and the proving test, and confirm the test would **fail** if the control were removed. Temporarily comment the control out, run the test, and restore it. Record "mutation-checked" in PROGRESS.md.
3. Manual probes against a running instance (record the results in PROGRESS.md):
   - `curl -i -X POST http://127.0.0.1:8765/api/applications -H 'Origin: http://evil.example' …` → 403
   - `curl -i http://127.0.0.1:8765/ -H 'Host: evil.example'` → 400
   - add-company with `http://169.254.169.254/latest/meta-data/` → rejected, nothing fetched
   - view a job whose fixture description contains the XSS corpus. In devtools, no script runs and no CSP errors appear except the expected blocks.
4. Note residual risks (e.g. the undocumented Workday endpoint) in README "Known limitations".
