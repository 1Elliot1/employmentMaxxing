"""FastAPI dependencies shared by the route modules."""

from __future__ import annotations

from typing import cast

from fastapi import Request
from fastapi.templating import Jinja2Templates

from employmentmaxxing.ingest.refresh_manager import RefreshState
from employmentmaxxing.runtime import AppContext


def get_context(request: Request) -> AppContext:
    """The AppContext for this request."""
    return cast(AppContext, request.app.state.ctx)


def refresh_state(request: Request) -> RefreshState:
    """How the refresh is doing, read once per request, so a page and its header agree even when the
    refresh ends in between: the header's polling is what tells the page that it ended (P-161)."""
    state = getattr(request.state, "refresh", None)
    if state is None:
        manager = getattr(request.app.state, "refresh_manager", None)
        state = manager.snapshot() if manager is not None else RefreshState()
        request.state.refresh = state
    return cast(RefreshState, state)


def get_templates(request: Request) -> Jinja2Templates:
    """The shared Jinja2 environment."""
    return cast(Jinja2Templates, request.app.state.templates)
