"""Request, model answer and response."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from model_router import Cost, Doc, ErrorInfo, Usage


class Candidate(BaseModel):
    """A document that exists and may be retrieved: a FHIR DocumentReference, a file, a chart section."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Your id; returned as is, never sent to the model")
    title: str = Field(description="Type or title, e.g. 'Lab report', 'Progress note', a file name")
    date: str | None = Field(default=None, description="Document or service date, YYYY-MM-DD")
    description: str | None = None


class InclusionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "request_id": "REQ-2026-000123",
        "patient_name": "Maria Gonzalez",
        "dob": "1980-03-14",
        "service_note": "Retrieve records for Maria Gonzalez, DOS 01/01/2026 - 12/31/2026, HEDIS CDC measure.",
        "sops": [{"title": "Retrieval SOP v3", "content": "Include lab results with HbA1c within the "
                  "measurement year. Exclude billing statements and records outside the DOS range."}],
        "candidates": [{"id": "DocumentReference/101", "title": "Lab report", "date": "2026-10-02"},
                       {"id": "DocumentReference/102", "title": "Billing statement", "date": "2026-10-02"}]}]})

    request_id: str | None = Field(default=None, description=(
        "Your id for this request (or send X-Request-ID); generated when omitted. Tokens and cost are kept "
        "under it: GET /v1/usage/{request_id}"))
    patient_name: str = Field(min_length=1, description=(
        "As 'First Last', 'First M. Last' or 'Last, First'. Redacted wherever it appears; never sent"))
    dob: str = Field(min_length=1, description=(
        "YYYY-MM-DD or MM/DD/YYYY. Never sent: the model gets the age instead (90 or older above 89)"))
    service_note: str = Field(description="What is being asked for. Redacted before the model sees it")
    sops: list[Doc] = Field(min_length=1, description="One or more SOPs to apply. Not redacted (keep PHI out), cached")
    candidates: list[Candidate] = Field(default=[], max_length=500, description=(
        "Documents on hand. Given: each is placed in inclusion, exclusion or unassigned. "
        "Omitted: the answer lists document types only"))
    phi: dict[str, Any] | None = Field(default=None, description=(
        "Other known identifiers to redact: mrn, phone, email, other_names (e.g. a guardian)"))
    model: str | None = Field(default=None, description="Deployment; default INCLUSION_API_MODEL or gpt-4o")
    restore_phi: bool = Field(default=False, description="Put real values back into the reasons")


class Rule(BaseModel):
    """One kind of document the SOPs say to include or to exclude for this request."""
    document_type: str = Field(description="Kind of document, in the SOP's words")
    date_from: str | None = Field(description="Start of the date range that applies, YYYY-MM-DD, or null")
    date_to: str | None = Field(description="End of the date range that applies, YYYY-MM-DD, or null")
    reason: str = Field(description="Why, in one sentence, citing the service note or SOP")
    sop_reference: str | None = Field(description="SOP title and section the reason rests on, or null")
    candidates: list[str] = Field(description="Labels (D1, D2, ...) of the listed documents this rule covers")


class Decision(BaseModel):
    """Inclusion and exclusion lists for one retrieval request."""
    inclusion: list[Rule]
    exclusion: list[Rule]
    needs_review: list[str] = Field(description="Points the SOPs do not settle, as short questions")


class RuleOut(BaseModel):
    document_type: str
    date_from: str | None = None
    date_to: str | None = None
    reason: str
    sop_reference: str | None = None
    candidate_ids: list[str] = []


class InclusionResponse(BaseModel):
    request_id: str = Field(description="Look up tokens and cost with GET /v1/usage/{request_id}")
    ok: bool
    inclusion: list[RuleOut] = []
    exclusion: list[RuleOut] = []
    needs_review: list[str] = []
    unassigned_ids: list[str] = Field(default=[], description="Candidates no rule covered: review by hand")
    conflicting_ids: list[str] = Field(default=[], description=(
        "Candidates the model put in both lists: removed from both, review by hand"))
    model: str
    usage: Usage = Usage()
    cost: Cost = Cost()
    redaction: dict[str, int] = Field(default={}, description="What was removed before sending, by kind")
    error: ErrorInfo | None = None
    calls: int = Field(default=1, description="Calls made under this request ID so far")
    total_usage: Usage = Field(default=Usage(), description="Tokens of every call under this request ID")
    total_cost: Cost = Field(default=Cost(), description="Cost of every call under this request ID")

    def model_post_init(self, _context) -> None:
        if self.calls == 1 and self.total_usage == Usage():
            self.total_usage = self.usage
            self.total_cost = self.cost
