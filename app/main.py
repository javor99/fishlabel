from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .config import Settings
from .container import build_container
from .domain.errors import InvalidInput, NotFound, NothingFound, TrackerUnavailable, UpstreamError


def create_app(settings: Settings | None = None, processor=None, tracker=None, describer=None, searcher=None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="FishLabel")
    app.state.container = build_container(settings, processor, tracker, describer, searcher)
    app.include_router(router)
    app.router.on_startup.append(app.state.container.similar_service.resume)

    @app.exception_handler(NotFound)
    async def _nf(_: Request, e: NotFound):
        return JSONResponse({"detail": str(e)}, status_code=404)

    @app.exception_handler(InvalidInput)
    async def _bad(_: Request, e: InvalidInput):
        return JSONResponse({"detail": str(e)}, status_code=422)

    for exc, code in ((NothingFound, 422), (TrackerUnavailable, 503), (UpstreamError, 502)):
        app.add_exception_handler(exc, lambda _r, e, code=code: JSONResponse({"detail": str(e)}, status_code=code))

    app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="static")
    return app
