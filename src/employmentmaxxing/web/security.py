"""Request hardening for a localhost app (NFR-SEC-2..4).

One ASGI middleware does three things, in this order:
1. **Host check (DNS rebinding):** the `Host` header must be one of the app's own `host:port`
   names, e.g. `127.0.0.1:8765` or `localhost:8765`. Anything else gets 400.
2. **CSRF:** unsafe methods (POST/PUT/PATCH/DELETE) need an `Origin` (or `Referer`) equal to the
   app's own origin **and** either `HX-Request: true` or an `X-CSRF-Token` matching the
   `SameSite=Strict; HttpOnly` cookie. Otherwise 403. No CORS is ever granted, so another site
   can't add those headers.
3. **Security headers** on every response, including the exact CSP from NFR-SEC-2.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Iterable

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CSP = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'"
SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # same-origin, NOT no-referrer: with no-referrer browsers send `Origin: null` on same-origin POSTs.
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_COOKIE = "employmentmaxxing_csrf"
CSRF_HEADER = "x-csrf-token"


def allowed_host_headers(port: int, bind_host: str, extra: Iterable[str] = ()) -> frozenset[str]:
    """Every `Host` header value the app answers to."""
    names = {"127.0.0.1", "localhost"}
    if bind_host == "::1":
        names.add("[::1]")
    elif bind_host not in {"0.0.0.0", "::", "127.0.0.1", "localhost"}:  # noqa: S104 - comparing, not binding
        names.add(bind_host.lower())
    hosts = {f"{name}:{port}" for name in names}
    if port == 80:
        hosts |= names  # browsers omit the default port
    hosts |= {h.strip().lower() for h in extra if h.strip()}
    return frozenset(hosts)


def _origin_of(headers: Headers) -> str | None:
    origin = headers.get("origin")
    if origin is not None:
        return origin
    referer = headers.get("referer", "")
    if not referer:
        return None
    return "/".join(referer.split("/", 3)[:3])


class SecurityMiddleware:
    """Host allowlist, CSRF/Origin enforcement and security headers. See the module docstring."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: Iterable[str]) -> None:
        self.app = app
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts)
        self.allowed_origins = frozenset(f"http://{h}" for h in self.allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle one ASGI call."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        cookies = cookie_parser(headers.get("cookie", ""))
        existing_token = cookies.get(CSRF_COOKIE, "")
        token = existing_token or secrets.token_urlsafe(32)
        scope.setdefault("state", {})["csrf_token"] = token

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    if name not in response_headers:
                        response_headers[name] = value
                if not existing_token:
                    response_headers.append(
                        "set-cookie", f"{CSRF_COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/"
                    )
            await send(message)

        rejection = self._reject_reason(scope["method"], headers, existing_token)
        if rejection is not None:
            status, text = rejection
            await PlainTextResponse(text, status_code=status)(scope, receive, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)

    def _reject_reason(self, method: str, headers: Headers, cookie_token: str) -> tuple[int, str] | None:
        if headers.get("host", "").lower() not in self.allowed_hosts:
            return 400, "Invalid Host header. Open EmploymentMaxxing at http://127.0.0.1 with its port."
        if method.upper() not in UNSAFE_METHODS:
            return None
        if _origin_of(headers) not in self.allowed_origins:
            return 403, "Cross-origin request blocked."
        if headers.get("hx-request") == "true":
            return None
        sent = headers.get(CSRF_HEADER, "")
        if sent and cookie_token and hmac.compare_digest(sent, cookie_token):
            return None
        return 403, "Missing or invalid CSRF token."
