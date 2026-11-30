from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.auth_routes import router as auth_router
from .api.routes import router
from .config import Settings
from .container import build_container
from .domain.errors import (AuthRequired, Forbidden, InvalidInput, Locked, NotFound, NothingFound, TooLarge,
                            TooManyAttempts, TrackerUnavailable, UpstreamError)
from .domain.models import Role
from .middleware import AuthGate, OriginCheck, SecurityHeaders


def create_app(settings: Settings | None = None, processor=None, tracker=None, describer=None, searcher=None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="FishLabel", docs_url="/docs" if not settings.auth_enabled else None, redoc_url=None,
                  openapi_url="/openapi.json" if not settings.auth_enabled else None)       # no API map for strangers
    c = app.state.container = build_container(settings, processor, tracker, describer, searcher)
    app.include_router(auth_router)
    app.include_router(router)
    app.router.on_startup.append(c.similar_service.resume)

    app.router.on_startup.append(lambda: c.video_service.resume_processing(c.jobs.submit))   # finish conversions a restart interrupted

    def bootstrap_admin():                       # first start with an empty user table: FISHLABEL_ADMIN_PASSWORD -> "Admin"
        if settings.auth_enabled and settings.bootstrap_admin_password and not c.auth_service.list_users():
            c.auth_service.create_user("Admin", settings.bootstrap_admin_password, Role.ADMIN)
    app.router.on_startup.append(bootstrap_admin)

    handlers = {NotFound: 404, InvalidInput: 422, NothingFound: 422, TrackerUnavailable: 503, UpstreamError: 502,
                AuthRequired: 401, Forbidden: 403, TooLarge: 413}
    for exc, code in handlers.items():
        app.add_exception_handler(exc, lambda _r, e, code=code: JSONResponse({"detail": str(e)}, status_code=code))

    @app.exception_handler(TooManyAttempts)
    async def _slow(_: Request, e: TooManyAttempts):
        return JSONResponse({"detail": str(e), "retry_after": e.retry_after}, status_code=429, headers={"Retry-After": str(e.retry_after)})

    @app.exception_handler(Locked)
    async def _locked(_: Request, e: Locked):
        return JSONResponse({"detail": str(e), "holder": e.holder}, status_code=423)

    @app.get("/login", include_in_schema=False)
    def login_page():
        return FileResponse(settings.static_dir / "login.html")

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="static")
    # outermost last: headers wrap everything (even redirects and 401s); the gate sits closest to the app
    app.add_middleware(AuthGate, authenticate=c.auth_service.authenticate, enabled=settings.auth_enabled)
    app.add_middleware(OriginCheck, allowed=settings.allowed_origins)
    app.add_middleware(SecurityHeaders, hsts=settings.cookie_secure)
    return app
