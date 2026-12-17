"""Routes. Same security as router_api: X-API-Key on /v1, Swagger behind a login."""
from __future__ import annotations

import json
import os
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import TypeAdapter, ValidationError

from model_router import KnownPHI, ModelRouter
from model_router.common.envfile import load_env_file
from router_api.files import read_limited, extract_text, to_docs
from router_api.security import require_api_key
from router_api.service import build_app, router_of
from router_api.settings import ApiSettings
from inclusion_api.decide import decide
from inclusion_api.schemas import Candidate, InclusionRequest, InclusionResponse

VERSION = "1.0.0"
PREFIX = "INCLUSION_API_"
CANDIDATES = TypeAdapter(list[Candidate])

v1 = APIRouter(prefix="/v1", dependencies=[Depends(require_api_key)], tags=["inclusion"])


def _default_model() -> str:
    return os.environ.get("INCLUSION_API_MODEL", "gpt-4o")


def _phi(details: dict[str, Any] | None, router: ModelRouter) -> KnownPHI | None:
    if not details:
        return None
    return KnownPHI.from_request(details, router.config.redaction.request_field_map)


def _json(raw: str | None, name: str) -> Any:
    if raw is None or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(422, f"{name} must be JSON") from None


@v1.post("/inclusion-exclusion", response_model=InclusionResponse,
         summary="Service note + SOPs in; documents to include and exclude out")
def inclusion_exclusion(body: InclusionRequest, router: ModelRouter = Depends(router_of)) -> InclusionResponse:
    return decide(router, body, _default_model(), _phi(body.phi, router))


@v1.post("/inclusion-exclusion/files", response_model=InclusionResponse,
         summary="Same, with the SOPs (and optionally the service note) as uploaded files")
async def inclusion_exclusion_files(
        request: Request,
        sops: list[UploadFile] = File(..., description="SOP files: text, PDF or DOCX. Not redacted"),
        service_note: str | None = Form(None, description="The service note as text"),
        service_note_file: UploadFile | None = File(None, description="Or the service note as a file. Redacted"),
        candidates: str | None = Form(None, description='Documents on hand as JSON: [{"id": "...", "title": "..."}]'),
        phi: str | None = Form(None, description="Known patient details as JSON"),
        model: str | None = Form(None),
        restore_phi: bool = Form(False),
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
        raise HTTPException(422, "candidates must be a list of {id, title, date?, description?}") from None
    details = _json(phi, "phi")
    if details is not None and not isinstance(details, dict):
        raise HTTPException(422, "phi must be a JSON object")
    try:
        body = InclusionRequest(service_note=note, sops=await to_docs(uploads, max_bytes), candidates=listed,
                                phi=details, model=model or None, restore_phi=restore_phi)
    except ValidationError:
        raise HTTPException(422, "at least one SOP file and at most 500 candidates") from None
    return await run_in_threadpool(decide, router, body, _default_model(), _phi(details, router))


def create_app(router: ModelRouter | None = None, settings: ApiSettings | None = None) -> FastAPI:
    if settings is None:
        load_env_file()
        settings = ApiSettings.from_env(PREFIX, port=8081)
    return build_app(title="inclusion-exclusion", version=VERSION, settings=settings, routers=[v1], router=router,
                     description="Which documents to retrieve for a service note, by the SOPs. Patient details "
                                 "are removed locally before any model call. Authorize with an X-API-Key.")
