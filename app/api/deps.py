"""Request-level auth: who is calling, and may they do this?"""
from __future__ import annotations

from fastapi import Depends, Request

from ..container import Container
from ..domain.errors import AuthRequired, Forbidden
from ..domain.models import Actor, Role
from ..services.context import set_actor

COOKIE = "fl_session"
LOCAL_ACTOR = Actor("local", "Local", Role.ADMIN, "local")      # used only when authentication is switched off


def container(request: Request) -> Container:
    return request.app.state.container


def client_ip(request: Request) -> str:
    settings = request.app.state.container.settings
    if settings.trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


async def get_actor(request: Request, c: Container = Depends(container)) -> Actor:
    """Async on purpose: the ContextVar must be set in the request's own task so that sync endpoints (which run in a
    thread pool with a copy of the context) and services can see who is acting."""
    if not c.settings.auth_enabled:
        set_actor(None)                      # single-user local mode: no attribution, no per-user progress
        return LOCAL_ACTOR
    actor = c.auth_service.authenticate(request.cookies.get(COOKIE))
    if actor is None:
        raise AuthRequired("Please sign in")
    set_actor(actor)
    return actor


def require_admin(actor: Actor = Depends(get_actor)) -> Actor:
    if not actor.is_admin:
        raise Forbidden("Only an admin can do that")
    return actor
