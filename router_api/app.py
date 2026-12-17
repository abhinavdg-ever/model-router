"""Routes. Every /v1 route needs X-API-Key; /docs and /openapi.json need a login (an API key as the password).

Calls that reach the model always return 200 with ok and error.kind in the body, as router_run does.
4xx is for the request itself: auth, validation, files, schema.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, TypeAdapter, ValidationError

from model_router import UNSET, ConnectionStatus, Cost, Detection, DeploymentStatus, Doc, KnownPHI, Message, \
    ModelRouter, Usage
from model_router.common.envfile import load_env_file
from model_router.common.pricing import compute_cost
from model_router.redaction import RedactionError
from router_api.files import to_docs
from router_api.schema_model import SchemaError, model_from_schema
from router_api.security import require_auth
from router_api.service import build_app, router_of
from router_api.schemas import CostRequest, DeploymentsRequest, RedactRequest, RunRequest, RunResponse
from router_api.settings import ApiSettings
from router_api.usage import record, request_id_for

VERSION = "1.0.0"
PHI_FIELD_MAP = {"other_names": "other_names", "othernames": "other_names", "other": "other"}
HISTORY = TypeAdapter(list[Message])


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


def _call(router: ModelRouter, *, request: Request, request_id: str | None, route: str, model: str, system: str, user: str, documents: list[Doc], attachments: list[Doc],
          phi: dict[str, Any] | None, history: list[Message], response_schema: dict[str, Any] | None,
          temperature: Any, max_tokens: int | None, timeout_s: float | None, restore_phi: bool,
          redact_system: bool, return_found_phi: bool) -> dict[str, Any]:
    rid = request_id_for(request, request_id)
    res = router.run(model, system, user, documents=documents, attachments=attachments,
                     response_model=_response_model(response_schema), phi=_phi(phi, router), history=history,
                     temperature=temperature, max_tokens=max_tokens, timeout_s=timeout_s, restore_phi=restore_phi,
                     redact_system=redact_system)
    record(request, route=route, model=res.model or model, ok=res.ok, usage=res.usage, cost=res.cost,
           error=res.error, latency_ms=res.latency_ms)
    out = res.to_dict()
    out["request_id"] = rid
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


v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_auth)])


@v1.post("/run", response_model=RunResponse, tags=["run"], summary="Redact, call the model, validate")
def run(body: RunRequest, request: Request, router: ModelRouter = Depends(router_of)) -> dict[str, Any]:
    return _call(router, request=request, request_id=body.request_id, route="/v1/run", model=body.model, system=body.system, user=body.user, documents=body.documents,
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
        request_id: str | None = Form(None, description="Your id for this request; usage is kept under it"),
        router: ModelRouter = Depends(router_of)) -> dict[str, Any]:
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
        _call, router, request=request, request_id=request_id, route="/v1/run/files", model=model, system=system,
        user=user,
        documents=await to_docs([f for f in documents if f.filename], max_bytes),
        attachments=await to_docs([f for f in attachments if f.filename], max_bytes),
        phi=phi_details, history=turns, response_schema=schema,
        temperature=UNSET if temperature is None else temperature, max_tokens=max_tokens, timeout_s=None,
        restore_phi=restore_phi, redact_system=redact_system, return_found_phi=return_found_phi)


@v1.post("/redact", response_model=Detection, tags=["redaction"], summary="Redact text locally; nothing is sent")
def redact(body: RedactRequest, router: ModelRouter = Depends(router_of)) -> Detection:
    return _detect(router, body.text, body.phi)


@v1.post("/redact/file", response_model=Detection, tags=["redaction"],
         summary="Redact an uploaded file locally; nothing is sent")
async def redact_file(request: Request, file: UploadFile = File(...),
                      phi: str | None = Form(None, description="Request details as JSON"),
                      router: ModelRouter = Depends(router_of)) -> Detection:
    settings: ApiSettings = request.app.state.settings
    docs = await to_docs([file], int(settings.max_file_mb * 1024 * 1024))
    details = _json_field(phi, "phi")
    return await run_in_threadpool(_detect, router, docs[0].content, details)


@v1.get("/deployments/{model}", response_model=DeploymentStatus, tags=["deployments"],
        summary="Is this deployment there? One 1-token probe")
def deployment(model: str, router: ModelRouter = Depends(router_of)) -> DeploymentStatus:
    return router.check_deployment(model)


@v1.post("/deployments/check", response_model=list[DeploymentStatus], tags=["deployments"],
         summary="Check several deployments at once")
def deployments(body: DeploymentsRequest, router: ModelRouter = Depends(router_of)) -> list[DeploymentStatus]:
    return router.check_deployments(body.models)


@v1.get("/connection", response_model=ConnectionStatus, tags=["deployments"],
        summary="Can the Azure endpoint be reached? No model call")
def connection(router: ModelRouter = Depends(router_of)) -> ConnectionStatus:
    return router.check_connection()


@v1.post("/cost", response_model=Cost, tags=["pricing"], summary="Price a token count")
def cost(body: CostRequest, router: ModelRouter = Depends(router_of)) -> Cost:
    usage = Usage(input_tokens=body.input_tokens, cached_tokens=body.cached_tokens,
                  cache_write_tokens=body.cache_write_tokens, output_tokens=body.output_tokens,
                  total_tokens=body.input_tokens + body.output_tokens)
    return compute_cost(usage, router.config, body.model)


def create_app(router: ModelRouter | None = None, settings: ApiSettings | None = None) -> FastAPI:
    if settings is None:
        load_env_file()
        settings = ApiSettings.from_env()
    return build_app(title="model-router", version=VERSION, settings=settings, routers=[v1], router=router,
                     description="PHI is removed locally before any model call. Authorize with an X-API-Key.")
