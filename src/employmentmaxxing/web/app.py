"""The FastAPI application factory."""

from __future__ import annotations

import functools
import hashlib
import traceback
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from employmentmaxxing import APP_NAME, __version__
from employmentmaxxing.agent.manager import BoardFinderManager, ClientFactory, make_client
from employmentmaxxing.bulk_add import BulkAddManager
from employmentmaxxing.config import DEFAULT_HOST, DEFAULT_PORT, is_loopback_host
from employmentmaxxing.data_admin import daily_backup
from employmentmaxxing.demo import is_sample_url
from employmentmaxxing.ingest.http import HttpClient
from employmentmaxxing.ingest.refresh_manager import RefreshManager
from employmentmaxxing.ingest.ssrf import Resolver, default_resolver
from employmentmaxxing.logging import get_logger, redactor
from employmentmaxxing.normalize.text import SanitizedHtml, sanitize_html
from employmentmaxxing.notify.alerts import scheduled_alerts
from employmentmaxxing.notify.digest import scheduled_digest
from employmentmaxxing.runtime import AppContext
from employmentmaxxing.scheduler import Scheduler
from employmentmaxxing.scoring.engine import bucket
from employmentmaxxing.scoring.weights import load_weights
from employmentmaxxing.tracker.service import TrackerConfig
from employmentmaxxing.tracker.statuses import method_label, status_label
from employmentmaxxing.tracker.views import due_count
from employmentmaxxing.web import timefmt
from employmentmaxxing.web.deps import refresh_state
from employmentmaxxing.web.routes import (
    api,
    api_tracker,
    board_finder,
    companies,
    documents,
    health,
    people,
    profiles,
    saved,
    search,
    settings_page,
    setup,
    sources,
    today,
    tracker,
    tracker_io,
)
from employmentmaxxing.web.security import SECURITY_HEADERS, SecurityMiddleware, allowed_host_headers

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


@functools.lru_cache(maxsize=64)
def asset_version(path: str) -> str:
    """A short fingerprint of a static file, added to its link (`?v=`) so browsers fetch the new
    file after an update instead of reusing a cached old one. Read once per app start."""
    try:
        data = (STATIC_DIR / path).read_bytes()
    except OSError:
        return "0"
    return hashlib.sha256(data).hexdigest()[:10]


log = get_logger(__name__)


@dataclass(frozen=True)
class ServerInfo:
    """How the server was started. `exposed` means reachable from other computers (NFR-SEC-1)."""

    host: str
    port: int

    @property
    def exposed(self) -> bool:
        """True when bound to a non-loopback address."""
        return not is_loopback_host(self.host)


def _build_templates(ctx: AppContext, server: ServerInfo) -> Jinja2Templates:
    def page_context(request: Request) -> dict[str, Any]:
        values: dict[str, Any] = {
            "app_name": APP_NAME,
            "exposed": server.exposed,
            "theme": ctx.settings.theme,
            "csrf_token": getattr(request.state, "csrf_token", ""),
        }
        if request.method == "GET" and not request.headers.get("HX-Request"):
            values["scoring_error"] = load_weights(ctx.paths).error  # banner (SCORING.md §4 rule 8)
            try:  # follow-ups due: the nav badge and the Search page widget (FR-904)
                with ctx.session_factory() as session:
                    values["tracker_due"] = due_count(
                        session, ctx.clock.now(), TrackerConfig.from_context(ctx)
                    )
            except SQLAlchemyError:  # an error page must still render if the database is the problem
                values["tracker_due"] = 0
        manager = getattr(request.app.state, "refresh_manager", None)
        if manager is not None and request.method == "GET" and not request.headers.get("HX-Request"):
            values.update(sources.refresh_context(ctx, refresh_state(request)))  # the header widget
        return values

    def time_tag(when: datetime | None, live: bool = False) -> Markup:
        """<time> with relative text and the absolute local time on hover.

        `live`: app.js keeps the relative text current while the page stays open (P-023), counting
        from the server's clock at render time (data-now-ms), so a frozen test clock stays frozen.
        aria-live="off": inside the header's status region, a ticking clock mustn't be read out."""
        if when is None:
            return Markup("<span>never</span>")
        now = ctx.clock.now()
        extra = Markup("")
        if live:
            extra = Markup(' data-live aria-live="off" data-when-ms="{w}" data-now-ms="{n}"').format(
                w=int(when.timestamp() * 1000), n=int(now.timestamp() * 1000)
            )
        return Markup('<time datetime="{iso}" title="{abs}"{extra}>{rel}</time>').format(
            iso=when.isoformat(),
            abs=timefmt.absolute(when, ctx.timezone()),  # read each time: Settings can change it
            extra=extra,
            rel=timefmt.relative(when, now),
        )

    def sanitized(value: object) -> Markup:
        """Render third-party HTML: already-sanitized values pass, anything else is sanitized now."""
        if isinstance(value, SanitizedHtml):
            return Markup(str(value))  # noqa: S704 - produced by sanitize_html
        return Markup(str(sanitize_html(str(value or ""))))  # noqa: S704 - sanitized on this line

    templates = Jinja2Templates(directory=TEMPLATES_DIR, context_processors=[page_context])
    templates.env.globals["time_tag"] = time_tag
    templates.env.globals["score_bucket"] = bucket
    templates.env.globals["is_sample_url"] = is_sample_url
    templates.env.globals["asset_version"] = asset_version

    def day(value: date | datetime | None) -> str:
        """'Dec 17, 2026' (datetimes in the user's zone); '' for None."""
        if value is None:
            return ""
        if isinstance(value, datetime):
            value = value.astimezone(ctx.timezone()).date()
        return f"{value:%b} {value.day}, {value.year}"

    templates.env.filters["sanitized"] = sanitized
    templates.env.filters["day"] = day
    templates.env.globals["status_label"] = status_label
    templates.env.globals["method_label"] = method_label
    return templates


def _install_error_handlers(app: FastAPI, templates: Jinja2Templates, server: ServerInfo) -> None:
    async def http_error(request: Request, exc: Exception) -> Response:
        if not isinstance(exc, StarletteHTTPException):  # pragma: no cover - registered for this type only
            return await server_error(request, exc)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
        message = "That page doesn't exist." if exc.status_code == 404 else str(exc.detail)
        return templates.TemplateResponse(
            request,
            "pages/error.html",
            {"status_code": exc.status_code, "message": message, "details": None},
            status_code=exc.status_code,
        )

    async def server_error(request: Request, exc: Exception) -> Response:
        # This runs outside the security middleware, so it sets the security headers itself.
        log.exception("unhandled error", extra={"path": request.url.path})
        details = None
        if not server.exposed:  # never show tracebacks to other computers
            details = redactor().redact("".join(traceback.format_exception(exc)))
        if request.url.path.startswith("/api/"):
            response: Response = JSONResponse({"detail": "Internal error"}, status_code=500)
        else:
            response = templates.TemplateResponse(
                request,
                "pages/error.html",
                {
                    "status_code": 500,
                    "message": "Something went wrong. Your data is safe; try again, or check the details.",
                    "details": details,
                },
                status_code=500,
            )
        response.headers.update(SECURITY_HEADERS)
        return response

    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(Exception, server_error)


def create_app(
    ctx: AppContext,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    scheduler: bool = False,
    http_factory: Callable[[], HttpClient] | None = None,
    resolver: Resolver = default_resolver,
    finder_client_factory: ClientFactory = make_client,
) -> FastAPI:
    """Build the app for a server bound to `host:port` (the Host allowlist depends on both).

    `scheduler=True` (what `employmentmaxxing serve` passes) refreshes on a timer and sends the
    daily digest and alerts while the app runs; tests leave it off."""
    server = ServerInfo(host=host, port=port)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        background = None
        if scheduler:
            background = Scheduler(
                ctx,
                app.state.refresh_manager,
                digest=scheduled_digest(ctx, f"http://127.0.0.1:{port}"),
                alerts=scheduled_alerts(ctx, f"http://127.0.0.1:{port}"),
                backup=functools.partial(daily_backup, ctx),
            )
            background.start()
            app.state.scheduler = background
        try:
            yield
        finally:
            if background is not None:
                background.stop()

    app = FastAPI(
        title=APP_NAME,
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    templates = _build_templates(ctx, server)
    app.state.ctx = ctx
    app.state.server = server
    app.state.templates = templates
    app.state.scheduler_enabled = scheduler
    app.state.http_factory = http_factory or (lambda: HttpClient(user_agent=ctx.user_agent, clock=ctx.clock))
    app.state.resolver = resolver
    app.state.refresh_manager = RefreshManager(ctx, app.state.http_factory, resolver)
    app.state.bulk_manager = BulkAddManager(
        ctx, app.state.http_factory, resolver, on_added=app.state.refresh_manager.fetch_companies
    )
    app.state.board_finder = BoardFinderManager(ctx, app.state.http_factory, resolver, finder_client_factory)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(health.router)
    app.include_router(search.router)
    app.include_router(today.router)
    app.include_router(api.router)
    app.include_router(board_finder.router)  # before companies: /companies/find-board is its own
    app.include_router(companies.router)
    app.include_router(people.router)
    app.include_router(sources.router)
    app.include_router(setup.router)
    app.include_router(profiles.router)
    app.include_router(documents.router)
    app.include_router(tracker_io.router)  # before tracker: /tracker/import must win over /tracker/{id}
    app.include_router(tracker.router)
    app.include_router(api_tracker.router)
    app.include_router(saved.router)
    app.include_router(settings_page.router)
    _install_error_handlers(app, templates, server)
    app.add_middleware(
        SecurityMiddleware,
        allowed_hosts=allowed_host_headers(port, host, ctx.settings.extra_allowed_hosts),
    )
    return app
