from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from ..container import Container
from ..domain.models import Actor, Role
from .deps import COOKIE, client_ip, container, get_actor, require_admin

router = APIRouter()


class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class PasswordBody(BaseModel):
    current: str
    new: str = Field(min_length=1, max_length=200)


class NewUser(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)
    role: Role = Role.MEMBER


class UserPatch(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    role: Role | None = None
    active: bool | None = None
    password: str | None = Field(default=None, max_length=200)


# ---- public: login, logout, "who am I"
@router.post("/api/login")
def login(body: LoginBody, request: Request, response: Response, c: Container = Depends(container)):
    token, user = c.auth_service.login(body.password, client_ip(request), request.headers.get("user-agent", ""))
    response.set_cookie(COOKIE, token, max_age=int(c.settings.session_days * 86400), httponly=True,
                        samesite="lax", secure=c.settings.cookie_secure, path="/")
    return {"user": user.public()}


@router.post("/api/logout")
def logout(request: Request, response: Response, c: Container = Depends(container)):
    c.auth_service.logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/api/session")
def session(request: Request, c: Container = Depends(container)):
    """Never errors: the front end asks this first and sends visitors to the login page when authenticated is false."""
    if not c.settings.auth_enabled:
        return {"authenticated": True, "auth": False, "user": {"id": "local", "name": "Local", "role": "admin"}}
    actor = c.auth_service.authenticate(request.cookies.get(COOKIE))
    if actor is None:
        return {"authenticated": False, "auth": True}
    return {"authenticated": True, "auth": True, "user": {"id": actor.user_id, "name": actor.name, "role": actor.role.value}}


# ---- logged-in users
@router.post("/api/session/password")
def change_password(body: PasswordBody, response: Response, actor: Actor = Depends(get_actor), c: Container = Depends(container)):
    c.auth_service.change_own_password(actor, body.current, body.new)
    response.delete_cookie(COOKIE, path="/")                       # all sessions end; sign in again with the new password
    return {"ok": True}


# ---- admin only
@router.get("/api/admin/users")
def list_users(_: Actor = Depends(require_admin), c: Container = Depends(container)):
    return [u.public() for u in c.auth_service.list_users()]


@router.post("/api/admin/users")
def create_user(body: NewUser, _: Actor = Depends(require_admin), c: Container = Depends(container)):
    return c.auth_service.create_user(body.name, body.password, body.role).public()


@router.patch("/api/admin/users/{uid}")
def patch_user(uid: str, body: UserPatch, actor: Actor = Depends(require_admin), c: Container = Depends(container)):
    if body.password is not None:
        c.auth_service.set_password(uid, body.password)
    return c.auth_service.update_user(actor, uid, name=body.name, role=body.role, active=body.active).public()


@router.delete("/api/admin/users/{uid}")
def delete_user(uid: str, actor: Actor = Depends(require_admin), c: Container = Depends(container)):
    c.auth_service.delete_user(actor, uid)
    return {"ok": True}


@router.get("/api/admin/overview")
def overview(_: Actor = Depends(require_admin), c: Container = Depends(container)):
    return {"sessions": c.auth_service.active_sessions()}
