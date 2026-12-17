"""The FastAPI shell every service here shares: API-key routes, Swagger behind a login, no-store
responses, validation errors without the submitted values, and one ModelRouter per process."""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse, RedirectResponse

from model_router import ModelRouter
from router_api.security import require_auth, require_docs_login
from router_api.settings import ApiSettings
from router_api.usage import UsageLog

log = logging.getLogger("model_router.api")


def build_app(*, title: str, version: str, description: str, settings: ApiSettings, routers: Iterable[APIRouter],
              router: ModelRouter | None = None, extra: Iterable[Callable[[Any], APIRouter]] = ()) -> FastAPI:
    """routers carry their own auth. extra are factories taking the auth dependency: shared route sets
    such as deployment_routes, connection_routes or usage_routes."""
    settings.check()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.router is None:
            app.state.router = await run_in_threadpool(ModelRouter)
        yield
        app.state.router.close()

    app = FastAPI(title=title, version=version, description=description, lifespan=lifespan, docs_url=None,
                  redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.router = router
    app.state.usage = UsageLog(settings.usage_log)
    for r in routers:
        app.include_router(r)
    for make in extra:
        app.include_router(make(Depends(require_auth)))
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["GET", "POST"],
                           allow_headers=["X-API-Key", "Content-Type"])

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
        request_id = getattr(request.state, "request_id", None)
        if request_id:
            response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    if settings.docs_enabled:
        @app.get("/openapi.json", include_in_schema=False, dependencies=[Depends(require_docs_login)])
        def openapi() -> dict[str, Any]:
            return app.openapi()

        @app.get("/docs", include_in_schema=False, dependencies=[Depends(require_docs_login)])
        def docs():
            return get_swagger_ui_html(openapi_url="/openapi.json", title=title,
                                       swagger_ui_parameters={"persistAuthorization": True})

        @app.get("/", include_in_schema=False)
        def root() -> RedirectResponse:
            return RedirectResponse("/docs")

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
                  for e in exc.errors()]   # the submitted values are left out: they may hold PHI
        return JSONResponse({"detail": errors}, status_code=422)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.error("unhandled %s on %s", type(exc).__name__, request.url.path)
        return JSONResponse({"detail": "internal error"}, status_code=500)

    return app
