"""Request and response bodies."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, create_model

from model_router import Detection, DeploymentStatus, Doc, LLMResult, Message

EXAMPLE_NOTE = "Get all Medical records for Abhinav - Ph: 8105674887"


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "model": "gpt-4o", "system": "You are a clinical coding assistant.", "user": "Which LOINC code is HbA1c?"}]})

    model: str = Field(description="Deployment name. claude-* goes to Claude, anything else to Azure OpenAI")
    system: str = Field(description="Instructions. Not redacted: keep PHI out")
    user: str = Field(description="The service note or question. Redacted")
    documents: list[Doc] = Field(default=[], description="SOPs, policies, measure specs. Not redacted, cached")
    attachments: list[Doc] = Field(default=[], description="Patient files or record text. Always redacted")
    phi: dict[str, Any] | None = Field(default=None, description=(
        "Request details with patient identifiers, e.g. firstname, givenname, lastname, dob, mrn, phone, email, "
        "other_names. Every field optional"))
    history: list[Message] = Field(default=[], description="Earlier turns. Redacted")
    response_schema: dict[str, Any] | None = Field(default=None, description=(
        "JSON Schema of the answer. The reply is validated against it and returned in parsed"))
    temperature: float | None = Field(default=None, description="Omit for the config value (0); null to not send it")
    max_tokens: int | None = Field(default=None, ge=1, description="Omit for the config value (1024)")
    timeout_s: float | None = Field(default=None, gt=0)
    restore_phi: bool = Field(default=False, description="Put real values back into text and parsed")
    redact_system: bool = False
    return_found_phi: bool = Field(default=False, description="Include the removed values in found_phi")
    request_id: str | None = Field(default=None, description=(
        "Your id for this request (or send X-Request-ID). Usage is kept under it: GET /v1/usage/{request_id}"))


RunResponse = create_model(
    "RunResponse",
    **{name: (f.annotation, f) for name, f in LLMResult[Any].model_fields.items()},
    request_id=(str, Field(description="Look up tokens and cost with GET /v1/usage/{request_id}")),
    found_phi=(dict[str, list[str]] | None,
               Field(default=None, description="Removed values by kind; only when return_found_phi is true")),
)


class RedactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"text": EXAMPLE_NOTE}]})

    text: str
    phi: dict[str, Any] | None = None


class DeploymentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"models": ["gpt-4o", "claude-haiku-4-5"]}]})

    models: list[str] = Field(min_length=1, max_length=50)


class CostRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)


__all__ = ["CostRequest", "Detection", "DeploymentStatus", "DeploymentsRequest", "RedactRequest", "RunRequest",
           "RunResponse"]
