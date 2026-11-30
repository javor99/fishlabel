"""Pure-ASGI middleware (no buffering, so streamed responses and video Range requests keep working).

  * AuthGate           - when login is on, every non-API path except the login page requires a valid session cookie, so
                         the app's own JavaScript/CSS are not even served to strangers.
  * OriginCheck        - blocks cross-site state-changing requests (CSRF) in addition to SameSite cookies.
  * SecurityHeaders    - CSP, nosniff, no framing, referrer policy, HSTS over HTTPS."""
from __future__ import annotations

import json
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

COOKIE = "fl_session"
PUBLIC_PATHS = {"/login", "/login.html", "/login.js", "/login.css", "/healthz", "/favicon.ico"}
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")


def _headers(scope) -> dict[str, str]:
    return {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}


async def _send_json(send, status: int, body: dict, extra: list | None = None):
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()), *(extra or [])]})
    await send({"type": "http.response.body", "body": data})


async def _redirect(send, location: str):
    await send({"type": "http.response.start", "status": 302, "headers": [(b"location", location.encode()), (b"content-length", b"0")]})
    await send({"type": "http.response.body", "body": b""})


class AuthGate:
    def __init__(self, app, authenticate, enabled: bool):
        self.app, self.authenticate, self.enabled = app, authenticate, enabled

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self.enabled:
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path.startswith("/api/") or path.startswith("/media/"):         # these enforce auth themselves (per-route dependency)
            return await self.app(scope, receive, send)
        cookie = SimpleCookie(_headers(scope).get("cookie", "")).get(COOKIE)
        signed_in = self.authenticate(cookie.value if cookie else None) is not None
        if path in ("/login", "/login.html") and signed_in:
            return await _redirect(send, "/")
        if path in PUBLIC_PATHS or signed_in:
            return await self.app(scope, receive, send)
        if scope["method"] == "GET" and "text/html" in _headers(scope).get("accept", ""):
            return await _redirect(send, "/login")
        return await _send_json(send, 401, {"detail": "Please sign in"})


class OriginCheck:
    def __init__(self, app, allowed: tuple = ()):
        self.app, self.allowed = app, set(allowed)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in UNSAFE:
            h = _headers(scope)
            origin = h.get("origin")
            if origin and origin not in self.allowed and urlsplit(origin).netloc != h.get("host", ""):
                return await _send_json(send, 403, {"detail": "Cross-site request blocked"})
        await self.app(scope, receive, send)


class SecurityHeaders:
    def __init__(self, app, hsts: bool = False):
        self.app, self.hsts = app, hsts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def wrapped(message):
            if message["type"] == "http.response.start":
                names = {k.lower() for k, _ in message["headers"]}
                add = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
                       (b"referrer-policy", b"same-origin"), (b"content-security-policy", CSP.encode())]
                if self.hsts:
                    add.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message["headers"] = list(message["headers"]) + [(k, v) for k, v in add if k not in names]
            await send(message)
        await self.app(scope, receive, wrapped)
