"""Request-level auth: who is calling, and may they do this?"""
from __future__ import annotations

from fastapi import Depends, Request

from ..container import Container
from ..domain.errors import AuthRequired, Forbidden, NotFound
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


def own_video(request: Request, actor: Actor = Depends(get_actor), c: Container = Depends(container)) -> None:
    """Router-wide guard: any route with a {vid} (or a {sid} scan id) is reachable only by that video's owner or an admin.
    One place, so a route added later cannot forget it. Others get a plain 404 (we don't confirm the video exists)."""
    vid, sid = request.path_params.get("vid"), request.path_params.get("sid")
    if sid:
        vid = c.similar_service.get(sid).video_id
    if vid and not c.video_service.can_access(c.video_service.get(vid), actor):
        raise NotFound(f"video {vid} not found")        # word for word what an unknown id says


def require_admin(actor: Actor = Depends(get_actor)) -> Actor:
    if not actor.is_admin:
        raise Forbidden("Only an admin can do that")
    return actor
