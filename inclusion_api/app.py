"""Routes. Same security as router_api: X-API-Key on /v1, Swagger behind a login.

One POST takes the ROI request; GET returns a patient's answer again by its request ID. With
INCLUSION_API_ROUTER_URL set, every model call goes through router_api (see router_client.py).
"""
from __future__ import annotations

import os
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import ValidationError

from model_router import DEFAULT_MODEL, ModelRouter
from model_router.common.envfile import load_env_file
from router_api.security import require_auth
from router_api.deployments import connection_routes
from router_api.service import build_app
from router_api.service_deps import router_of
from router_api.settings import ApiSettings
from router_api.usage import record, request_id_for
from inclusion_api import roi
from inclusion_api.decide import PatientError, decide, parse_lookback
from inclusion_api.bot_format import BotFormatError
from inclusion_api.cosmos_store import CosmosConfigError, DocumentRequests, documents
from inclusion_api.sop_library import NoRequestType, SopError, SopNotFound, UnknownEhr, document_types, sop_file, \
    sop_preview
from inclusion_api.schemas import InclusionRequest, InclusionResponse
from inclusion_api.router_client import RouterClient
from inclusion_api.store import ResponseStore

VERSION = "1.1.0"
ROUTE = "/v1/inclusion-exclusion"
PREFIX = "INCLUSION_API_"

v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_auth)], tags=["inclusion"])


def _default_model() -> str:
    return os.environ.get("INCLUSION_API_MODEL", "").strip() or DEFAULT_MODEL


def run_one(router: ModelRouter | RouterClient, request: Request, body: InclusionRequest, route: str
            ) -> InclusionResponse:
    """One patient's answer, kept under its request ID."""
    request_id = request_id_for(request, body.request_id)
    try:
        out, res = decide(router, body, _default_model(), request_id, request.app.state.lookback)
    except (PatientError, UnknownEhr, NoRequestType) as e:
        raise HTTPException(422, str(e)) from None
    except SopError as e:   # a file in the SOP folder that cannot be read: the service's to fix, not the caller's
        raise HTTPException(500, str(e)) from None
    record(request, route=route, model=out.model, ok=res.ok, usage=res.usage, cost=res.cost, error=res.error,
           latency_ms=res.latency_ms)
    return request.app.state.responses.put(request_id, getattr(request.state, "caller", "anonymous"), out)


BOT_RESPONSES = {
    200: {"description": "format=bot (default): the bot JSON, an object for one patient and a list for several. "
                         "format=full: the whole answer (RoiResponse), with each bot JSON in patients[].botPayload",
          "content": {"application/json": {"examples": {"bot": {"value": {
              "emr_name": "cerner", "retrieval_type": "fhir", "chase_id": "CS-001", "patient_fname": "TEST",
              "Inclusion_LOINC": ["11524-6"], "Documents": [{"Document_Type": "Electrocardiogram (EKG)",
                                                             "LOINC": ["11524-6"]}],
              "DateRange": {"From Date": "01/01/2025", "To Date": "12/09/2026"}}}}}}},
    502: {"description": "format=bot: a patient's answer failed; detail names the patients and the errors"},
}


@v1.post("/inclusion-exclusion", response_model=None, responses=BOT_RESPONSES,
         summary="The ROI request as the intake system sends it: the retrieval bot's JSON for each patient")
def inclusion_exclusion(request: Request, response: Response, body: roi.RoiRequest = Body(openapi_examples=roi.EXAMPLES),
                        format: Literal["bot", "full"] = Query("bot", description=(
                            "bot: only the bot JSON. full: the whole answer, with dates, reasons, SOPs and cost")),
                        router: ModelRouter = Depends(router_of)) -> Any:
    model = request.app.state.remote or router
    answers = []
    for index, patient in enumerate(body.patients, 1):
        try:
            one = roi.to_inclusion(body, index, patient)
        except ValidationError as e:
            raise HTTPException(422, f"patient {patient.patient_ref or index}: {_first_error(e)}") from None
        answers.append((one.request_id, patient, run_one(model, request, one, ROUTE)))
    try:
        full = roi.to_response(body, answers)
    except (SopError, BotFormatError) as e:   # a bot_format.json that cannot be used: the service's to fix
        raise HTTPException(500, str(e)) from None
    store: DocumentRequests | None = request.app.state.cosmos
    if store is not None:
        ids, error = store.write(documents(body, full, body.patients))
        full.stored = roi.Stored(container=store.name, ids=ids, error=error)
        response.headers["X-Stored"] = f"{store.name} {len(ids)}" + (" failed" if error else "")
    if full.bot_format:
        response.headers["X-Bot-Format"] = full.bot_format
    if format == "full":
        return full
    failed = [p for p in full.patients if not p.ok or p.bot_payload is None]
    if failed:
        raise HTTPException(502 if any(not p.ok for p in failed) else 500, {
            "message": "no bot JSON for some patients; GET /v1/inclusion-exclusion/{requestId} has the full answer",
            "patients": [{"requestId": p.request_id, "patientRef": p.patient_ref,
                          "error": p.error.model_dump() if p.error else "no bot_format.json for this EHR"}
                         for p in failed]})
    bots = [p.bot_payload for p in full.patients]
    return bots[0] if len(bots) == 1 else bots


def _first_error(error: ValidationError) -> str:
    """The first problem, without the input value (it can hold PHI)."""
    first = error.errors(include_input=False)[0]
    return f"{'.'.join(str(x) for x in first.get('loc', ())) or 'request'}: {first.get('msg', 'invalid')}"


@v1.get("/inclusion-exclusion/{request_id:path}", response_model=InclusionResponse,
        summary="The answer given for a request ID, with its tokens and cost")
def get_response(request: Request, request_id: str = Path(openapi_examples={"example": {"value": "REQ-2026-000123"}})
                 ) -> InclusionResponse:
    found = request.app.state.responses.get(request_id, getattr(request.state, "caller", "anonymous"))
    if found is None:
        raise HTTPException(404, "no answer under this request ID (kept in memory until the service restarts)")
    return found


SOP_PATH = Query(min_length=1, max_length=500, examples=["33333333/generic_sop.md"],
                 description="The path in the SOP folder, as sopDocuments gives it")
MEDIA = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         ".doc": "application/msword", ".json": "application/json", ".md": "text/markdown", ".txt": "text/plain",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}


@v1.get("/sops/preview", tags=["sops"], summary="An SOP file's text, as the model sees it")
def preview_sop(path: str = SOP_PATH) -> dict:
    try:
        return sop_preview(path)
    except SopNotFound:
        raise HTTPException(404, "no such file in the SOP folder") from None
    except SopError as e:
        raise HTTPException(422, str(e)) from None


@v1.get("/sops/file", tags=["sops"], summary="An SOP file as it is stored (PDF and Word open as the original)")
def sop_original(path: str = SOP_PATH) -> FileResponse:
    try:
        found = sop_file(path)
    except SopNotFound:
        raise HTTPException(404, "no such file in the SOP folder") from None
    return FileResponse(found, media_type=MEDIA.get(found.suffix.lower(), "application/octet-stream"),
                        filename=found.name, content_disposition_type="inline")


@v1.get("/document-types", tags=["sops"], summary="The master list of document types (browser: tabs) for an EHR")
def list_document_types(ehr: str = Query(min_length=1, max_length=64, examples=["77777777", "athena"]),
                        facility_id: str | None = Query(default=None, alias="facilityId", max_length=64),
                        client: str | None = Query(default=None, max_length=128,
                                                   description="Client ID or name: its changes are applied")) -> dict:
    """The EHR's document_types.json with the facility's and the client's changes, as a request would use it."""
    try:
        return document_types(ehr, facility_id, client)
    except UnknownEhr as e:
        raise HTTPException(404, str(e)) from None
    except SopError as e:
        raise HTTPException(500, str(e)) from None


def create_app(router: ModelRouter | None = None, settings: ApiSettings | None = None,
               remote: RouterClient | None = None, cosmos: DocumentRequests | None = None) -> FastAPI:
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
    app.state.remote = remote if remote is not None else RouterClient.from_env(PREFIX)
    try:
        app.state.cosmos = cosmos if cosmos is not None else DocumentRequests.from_env()
    except CosmosConfigError as e:
        raise RuntimeError(str(e)) from None
    return app
