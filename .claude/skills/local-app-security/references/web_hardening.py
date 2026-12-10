"""Reference implementation: request hardening for the EmploymentMaxxing FastAPI app.

Adapt into src/employmentmaxxing/web/security.py and wire it in web/app.py. Covers AT-SEC-01..03.
"""

from __future__ import annotations

import hmac
import secrets

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.types import ASGIApp

CSP = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # same-origin, NOT no-referrer: with no-referrer, browsers send `Origin: null` on POSTs
    "Referrer-Policy": "same-origin",
}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_COOKIE = "employmentmaxxing_csrf"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response


class CSRFMiddleware(BaseHTTPMiddleware):
    """Unsafe requests must be same-origin AND carry HX-Request or a valid CSRF token.

    The token is a random value set as a SameSite=Strict cookie and echoed by the page in the
    X-CSRF-Token header (base.html puts it in hx-headers). Cross-site pages can't read the cookie
    or set custom headers without a CORS preflight, which this app never grants.
    """

    def __init__(self, app: ASGIApp, allowed_origins: set[str]) -> None:
        super().__init__(app)
        self.allowed_origins = allowed_origins  # e.g. {"http://127.0.0.1:8765", "http://localhost:8765"}

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        token = request.cookies.get(CSRF_COOKIE) or secrets.token_urlsafe(32)
        request.state.csrf_token = token
        if request.method in UNSAFE_METHODS:
            origin = request.headers.get("origin")
            if origin is None:
                referer = request.headers.get("referer", "")
                origin = "/".join(referer.split("/", 3)[:3]) if referer else None
            if origin not in self.allowed_origins:
                return PlainTextResponse("Cross-origin request blocked", status_code=403)
            sent = request.headers.get("x-csrf-token", "")
            is_htmx = request.headers.get("hx-request") == "true"
            if not (is_htmx or (sent and hmac.compare_digest(sent, token))):
                return PlainTextResponse("Missing CSRF token", status_code=403)
        response = await call_next(request)
        if CSRF_COOKIE not in request.cookies:
            response.set_cookie(CSRF_COOKIE, token, httponly=True, samesite="strict", path="/")
        return response


def harden(app: ASGIApp, host: str, port: int) -> ASGIApp:
    """Wrap the app. Order matters: the outermost middleware runs first."""
    hosts = {"127.0.0.1", "localhost"} | ({host} if host not in {"0.0.0.0", "::"} else set())
    origins = {f"http://{h}:{port}" for h in hosts}
    app = CSRFMiddleware(app, allowed_origins=origins)
    app = SecurityHeadersMiddleware(app)
    return TrustedHostMiddleware(app, allowed_hosts=sorted(hosts))
