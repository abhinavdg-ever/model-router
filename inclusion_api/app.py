"""Routes. Same security as router_api: X-API-Key on /v1, Swagger behind a login."""
from __future__ import annotations

import json
import os
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, File, Form, HTTPException, Path, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import TypeAdapter, ValidationError

from model_router import ModelRouter
from model_router.common.envfile import load_env_file
from router_api.files import read_limited, extract_text, to_docs
from router_api.security import require_auth
from router_api.deployments import connection_routes
from router_api.service import build_app
from router_api.service_deps import router_of
from router_api.settings import ApiSettings
from router_api.usage import record, request_id_for
from inclusion_api.decide import PatientError, decide, parse_lookback
from inclusion_api.schemas import EXAMPLES, Candidate, InclusionRequest, InclusionResponse, RequestType, Tab
from inclusion_api.store import ResponseStore

VERSION = "1.0.0"
PREFIX = "INCLUSION_API_"
CANDIDATES = TypeAdapter(list[str | Candidate])
TABS = TypeAdapter(list[str | Tab])
NAMES = TypeAdapter(list[str])

v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_auth)], tags=["inclusion"])


def _default_model() -> str:
    return os.environ.get("INCLUSION_API_MODEL", "gpt-4o")


def _run(router: ModelRouter, request: Request, body: InclusionRequest, route: str) -> InclusionResponse:
    request_id = request_id_for(request, body.request_id)
    try:
        out, res = decide(router, body, _default_model(), request_id, request.app.state.lookback)
    except PatientError as e:
        raise HTTPException(422, str(e)) from None
    record(request, route=route, model=out.model, ok=res.ok, usage=res.usage, cost=res.cost, error=res.error,
           latency_ms=res.latency_ms)
    return request.app.state.responses.put(request_id, getattr(request.state, "caller", "anonymous"), out)


def _json(raw: str | None, name: str) -> Any:
    if raw is None or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(422, f"{name} must be JSON") from None


@v1.post("/inclusion-exclusion", response_model=InclusionResponse,
         summary="Service note + SOPs in; files and LOINC codes (FHIR) or tabs (browser automation) out")
def inclusion_exclusion(request: Request, body: InclusionRequest = Body(openapi_examples=EXAMPLES),
                        router: ModelRouter = Depends(router_of)) -> InclusionResponse:
    return _run(router, request, body, "/v1/inclusion-exclusion")


@v1.post("/inclusion-exclusion/files", response_model=InclusionResponse,
         summary="Same, with the SOPs (and optionally the service note) as uploaded files")
async def inclusion_exclusion_files(
        request: Request,
        request_type: RequestType = Form(..., description=(
            "fhir: files and LOINC codes. browser: tabs to open, or document types when no tabs are given")),
        sops: list[UploadFile] = File(..., description="One or more SOP files: text, PDF or DOCX. Not redacted"),
        service_note: str | None = Form(None, description="The service note as text", examples=[
            "Retrieve records for Maria Gonzalez, DOS 01/01/2026 - 12/31/2026, HEDIS CDC measure."]),
        service_note_file: UploadFile | None = File(None, description="Or the service note as a file. Redacted"),
        candidates: str | None = Form(None, examples=['["Lab report", "Billing statement"]'], description=(
            'Documents to choose from as JSON: names, or {"id": "...", "title": "...", "date": "..."}. The answer is '
            'limited to these')),
        tabs: str | None = Form(None, description=(
            'For browser: tabs in the UI as JSON, names or {"name": "...", "description": "..."}. '
            'Omitted: document types are returned'), examples=['["Lab Results", "Billing", "Chart Review"]']),
        document_types: str | None = Form(None, examples=["[]"], description=(
            'All possible document types as JSON, e.g. ["Lab report", "Progress note"]. Without candidates, the answer '
            'uses these names only. Without either: generic names from the SOP')),
        patient_name: str | None = Form(None, description="Optional, recommended: redacted wherever it appears",
                                        examples=["Maria Gonzalez"]),
        dob: str | None = Form(None, description=(
            "Optional; needed for SOP age rules. YYYY-MM-DD or MM/DD/YYYY. Never sent; the model gets the age"),
            examples=["1980-03-14"]),
        phi: str | None = Form(None, description='Other identifiers as JSON, e.g. {"mrn": "48213"}',
                               examples=['{"mrn": "48213"}']),
        model: str | None = Form(None, examples=["gpt-4o"]),
        restore_phi: bool = Form(False),
        request_id: str | None = Form(None, description="Your id for this request; usage is kept under it",
                                      examples=["REQ-2026-000123"]),
        router: ModelRouter = Depends(router_of)) -> InclusionResponse:
    settings: ApiSettings = request.app.state.settings
    max_bytes = int(settings.max_file_mb * 1024 * 1024)
    uploads = [f for f in sops if f.filename]
    if len(uploads) > settings.max_files:
        raise HTTPException(413, f"at most {settings.max_files} files")
    note = service_note
    if service_note_file is not None and service_note_file.filename:
        note = extract_text(await read_limited(service_note_file, max_bytes), service_note_file.filename)
    if not note or not note.strip():
        raise HTTPException(422, "give service_note or service_note_file")
    try:
        listed = CANDIDATES.validate_python(_json(candidates, "candidates") or [])
    except ValidationError:
        raise HTTPException(422, "candidates must be a list of names or {id, title, date?, description?}") from None
    try:
        tab_list = TABS.validate_python(_json(tabs, "tabs") or [])
    except ValidationError:
        raise HTTPException(422, "tabs must be a list of names or {name, description?}") from None
    try:
        types = NAMES.validate_python(_json(document_types, "document_types") or [])
    except ValidationError:
        raise HTTPException(422, "document_types must be a list of names") from None
    details = _json(phi, "phi")
    if details is not None and not isinstance(details, dict):
        raise HTTPException(422, "phi must be a JSON object")
    try:
        body = InclusionRequest(request_type=request_type, tabs=tab_list, document_types=types,
                                service_note=note, sops=await to_docs(uploads, max_bytes), candidates=listed,
                                phi=details, model=model or None, restore_phi=restore_phi,
                                patient_name=patient_name, dob=dob, request_id=request_id)
    except ValidationError:
        raise HTTPException(422, "need at least one SOP file, and at most 500 candidates, tabs or document types") from None
    return await run_in_threadpool(_run, router, request, body, "/v1/inclusion-exclusion/files")


@v1.get("/inclusion-exclusion/{request_id:path}", response_model=InclusionResponse,
        summary="The answer given for a request ID, with its tokens and cost")
def get_response(request: Request, request_id: str = Path(openapi_examples={"example": {"value": "REQ-2026-000123"}})
                 ) -> InclusionResponse:
    found = request.app.state.responses.get(request_id, getattr(request.state, "caller", "anonymous"))
    if found is None:
        raise HTTPException(404, "no answer under this request ID (kept in memory until the service restarts)")
    return found


def create_app(router: ModelRouter | None = None, settings: ApiSettings | None = None) -> FastAPI:
    if settings is None:
        load_env_file()
        settings = ApiSettings.from_env(PREFIX, port=8081)
    try:
        lookback = parse_lookback(os.environ.get(PREFIX + "LOOKBACK_YEARS", ""))
    except ValueError as e:
        raise RuntimeError(f"{PREFIX}LOOKBACK_YEARS: {e}") from None
    app = build_app(title="inclusion-exclusion", version=VERSION, settings=settings, routers=[v1], router=router,
                    extra=[lambda auth: connection_routes(auth, tag="status")],
                     description="Which documents to retrieve for a service note, by the SOPs. Patient details "
                                 "are removed locally before any model call. Authorize with an X-API-Key.")
    app.state.lookback = lookback
    app.state.responses = ResponseStore()
    return app
