"""Routes. Every /v1 route needs X-API-Key; /docs and /openapi.json need a login (an API key as the password).

Calls that reach the model always return 200 with ok and error.kind in the body, as router_run does.
4xx is for the request itself: auth, validation, files, schema.
"""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, TypeAdapter, ValidationError

from model_router import UNSET, ConnectionStatus, Cost, Detection, DeploymentStatus, Doc, KnownPHI, Message, \
    ModelRouter, Usage
from model_router.common.pricing import compute_cost
from model_router.redaction import RedactionError
from router_api.files import to_docs
from router_api.schema_model import SchemaError, model_from_schema
from router_api.schemas import CostRequest, DeploymentsRequest, RedactRequest, RunRequest, RunResponse
from router_api.security import require_api_key, require_docs_login
from router_api.settings import ApiSettings

log = logging.getLogger("model_router.api")
VERSION = "1.0.0"
PHI_FIELD_MAP = {"other_names": "other_names", "othernames": "other_names", "other": "other"}
HISTORY = TypeAdapter(list[Message])


def _router(request: Request) -> ModelRouter:
    return request.app.state.router


def _phi(details: dict[str, Any] | None, router: ModelRouter) -> KnownPHI | None:
    if not details:
        return None
    field_map = {**PHI_FIELD_MAP, **router.config.redaction.request_field_map}
    return KnownPHI.from_request(details, field_map)


def _response_model(schema: dict[str, Any] | None) -> type[BaseModel] | None:
    if not schema:
        return None
    try:
        return model_from_schema(schema)
    except SchemaError as e:
        raise HTTPException(422, f"response_schema: {e}") from None


def _json_field(raw: str | None, name: str) -> Any:
    if raw is None or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(422, f"{name} must be JSON") from None


def _call(router: ModelRouter, *, model: str, system: str, user: str, documents: list[Doc], attachments: list[Doc],
          phi: dict[str, Any] | None, history: list[Message], response_schema: dict[str, Any] | None,
          temperature: Any, max_tokens: int | None, timeout_s: float | None, restore_phi: bool,
          redact_system: bool, return_found_phi: bool) -> dict[str, Any]:
    res = router.run(model, system, user, documents=documents, attachments=attachments,
                     response_model=_response_model(response_schema), phi=_phi(phi, router), history=history,
                     temperature=temperature, max_tokens=max_tokens, timeout_s=timeout_s, restore_phi=restore_phi,
                     redact_system=redact_system)
    out = res.to_dict()
    if res.parsed is not None:
        out["parsed"] = res.parsed.model_dump(mode="json", by_alias=True)
    if return_found_phi:
        out["found_phi"] = res.found_phi()
    return out


def _detect(router: ModelRouter, text: str, phi: dict[str, Any] | None) -> Detection:
    try:
        return router.detect(text, _phi(phi, router))
    except RedactionError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None


v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_api_key)])


@v1.post("/run", response_model=RunResponse, tags=["run"], summary="Redact, call the model, validate")
def run(body: RunRequest, router: ModelRouter = Depends(_router)) -> dict[str, Any]:
    return _call(router, model=body.model, system=body.system, user=body.user, documents=body.documents,
                 attachments=body.attachments, phi=body.phi, history=body.history,
                 response_schema=body.response_schema,
                 temperature=body.temperature if "temperature" in body.model_fields_set else UNSET,
                 max_tokens=body.max_tokens, timeout_s=body.timeout_s, restore_phi=body.restore_phi,
                 redact_system=body.redact_system, return_found_phi=body.return_found_phi)


@v1.post("/run/files", response_model=RunResponse, tags=["run"],
         summary="Same as /run, with patient files and SOP files uploaded")
async def run_files(
        request: Request,
        model: str = Form(..., description="Deployment name"),
        system: str = Form(..., description="Instructions. Not redacted"),
        user: str = Form(..., description="The note or question. Redacted"),
        attachments: list[UploadFile] = File(default=[], description="Patient files: always redacted"),
        documents: list[UploadFile] = File(default=[], description="SOPs and policies: not redacted"),
        phi: str | None = Form(None, description='Request details as JSON, e.g. {"firstname": "Abhinav"}'),
        response_schema: str | None = Form(None, description="JSON Schema of the answer, as JSON"),
        history: str | None = Form(None, description='Earlier turns as JSON: [{"role": "user", "content": "..."}]'),
        temperature: float | None = Form(None, description="Empty for the config value"),
        max_tokens: int | None = Form(None, ge=1),
        restore_phi: bool = Form(False),
        redact_system: bool = Form(False),
        return_found_phi: bool = Form(False),
        router: ModelRouter = Depends(_router)) -> dict[str, Any]:
    settings: ApiSettings = request.app.state.settings
    uploads = [f for f in attachments + documents if f.filename]
    if len(uploads) > settings.max_files:
        raise HTTPException(413, f"at most {settings.max_files} files")
    max_bytes = int(settings.max_file_mb * 1024 * 1024)
    try:
        turns = HISTORY.validate_python(_json_field(history, "history") or [])
    except ValidationError:
        raise HTTPException(422, "history must be a list of role/content turns") \
            from None
    phi_details = _json_field(phi, "phi")
    schema = _json_field(response_schema, "response_schema")
    if phi_details is not None and not isinstance(phi_details, dict):
        raise HTTPException(422, "phi must be a JSON object")
    return await run_in_threadpool(
        _call, router, model=model, system=system, user=user,
        documents=await to_docs([f for f in documents if f.filename], max_bytes),
        attachments=await to_docs([f for f in attachments if f.filename], max_bytes),
        phi=phi_details, history=turns, response_schema=schema,
        temperature=UNSET if temperature is None else temperature, max_tokens=max_tokens, timeout_s=None,
        restore_phi=restore_phi, redact_system=redact_system, return_found_phi=return_found_phi)


@v1.post("/redact", response_model=Detection, tags=["redaction"], summary="Redact text locally; nothing is sent")
def redact(body: RedactRequest, router: ModelRouter = Depends(_router)) -> Detection:
    return _detect(router, body.text, body.phi)


@v1.post("/redact/file", response_model=Detection, tags=["redaction"],
         summary="Redact an uploaded file locally; nothing is sent")
async def redact_file(request: Request, file: UploadFile = File(...),
                      phi: str | None = Form(None, description="Request details as JSON"),
                      router: ModelRouter = Depends(_router)) -> Detection:
    settings: ApiSettings = request.app.state.settings
    docs = await to_docs([file], int(settings.max_file_mb * 1024 * 1024))
    details = _json_field(phi, "phi")
    return await run_in_threadpool(_detect, router, docs[0].content, details)


@v1.get("/deployments/{model}", response_model=DeploymentStatus, tags=["deployments"],
        summary="Is this deployment there? One 1-token probe")
def deployment(model: str, router: ModelRouter = Depends(_router)) -> DeploymentStatus:
    return router.check_deployment(model)


@v1.post("/deployments/check", response_model=list[DeploymentStatus], tags=["deployments"],
         summary="Check several deployments at once")
def deployments(body: DeploymentsRequest, router: ModelRouter = Depends(_router)) -> list[DeploymentStatus]:
    return router.check_deployments(body.models)


@v1.get("/connection", response_model=ConnectionStatus, tags=["deployments"],
        summary="Can the Azure endpoint be reached? No model call")
def connection(router: ModelRouter = Depends(_router)) -> ConnectionStatus:
    return router.check_connection()


@v1.post("/cost", response_model=Cost, tags=["pricing"], summary="Price a token count")
def cost(body: CostRequest, router: ModelRouter = Depends(_router)) -> Cost:
    usage = Usage(input_tokens=body.input_tokens, cached_tokens=body.cached_tokens,
                  cache_write_tokens=body.cache_write_tokens, output_tokens=body.output_tokens,
                  total_tokens=body.input_tokens + body.output_tokens)
    return compute_cost(usage, router.config, body.model)


def create_app(router: ModelRouter | None = None, settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or ApiSettings.from_env()
    settings.check()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.router is None:
            app.state.router = await run_in_threadpool(ModelRouter)
        yield
        app.state.router.close()

    app = FastAPI(title="model-router", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None,
                  description="PHI is removed locally before any model call. Authorize with an X-API-Key.")
    app.state.settings = settings
    app.state.router = router
    app.include_router(v1)
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_methods=["GET", "POST"],
                           allow_headers=["X-API-Key", "Content-Type"])

    @app.middleware("http")
    async def no_store(request: Request, call_next):
        response = await call_next(request)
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
            return get_swagger_ui_html(openapi_url="/openapi.json", title="model-router",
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
        return JSONResponse({"detail": "internal error"}, status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)

    return app
