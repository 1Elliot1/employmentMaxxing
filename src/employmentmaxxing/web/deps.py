"""FastAPI dependencies shared by the route modules."""

from __future__ import annotations

from typing import cast

from fastapi import Request
from fastapi.templating import Jinja2Templates

from employmentmaxxing.runtime import AppContext


def get_context(request: Request) -> AppContext:
    """The AppContext for this request."""
    return cast(AppContext, request.app.state.ctx)


def get_templates(request: Request) -> Jinja2Templates:
    """The shared Jinja2 environment."""
    return cast(Jinja2Templates, request.app.state.templates)
