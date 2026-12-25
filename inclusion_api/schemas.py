"""Request, model answer and response."""
from __future__ import annotations

from datetime import date

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from model_router import Cost, Doc, ErrorInfo, Usage


class Candidate(BaseModel):
    """A document that exists and may be retrieved: a FHIR DocumentReference, a file, a chart section."""
    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Your id; returned as is, never sent to the model")
    title: str = Field(description="Type or title, e.g. 'Lab report', 'Progress note', a file name")
    date: str | None = Field(default=None, description="Document or service date, YYYY-MM-DD")
    description: str | None = None


class Tab(BaseModel):
    """A tab or menu entry in the browser UI."""
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, description="As shown in the UI; returned as is")
    description: str | None = Field(default=None, description="What it holds, when you have a UI mapping")


RequestType = Literal["fhir", "browser"]

_EXAMPLE = {
    "request_id": "REQ-2026-000123",
    "service_note": "Retrieve records for Maria Gonzalez, DOS 01/01/2026 - 12/31/2026, HEDIS CDC measure.",
    "sops": [{"title": "Retrieval SOP v3", "content": "Include lab results with HbA1c within the "
              "measurement year. Exclude billing statements and records outside the DOS range."}],
    "patient_name": "Maria Gonzalez",
    "dob": "1980-03-14",
}
EXAMPLES = {
    "fhir": {"summary": "FHIR: files and LOINC codes", "value": {"request_type": "fhir", **_EXAMPLE, "candidates": [
        {"id": "DocumentReference/101", "title": "Lab report", "date": "2026-10-02"},
        {"id": "DocumentReference/102", "title": "Billing statement", "date": "2026-10-02"}]}},
    "browser": {"summary": "Browser automation: tabs to open", "value": {
        "request_type": "browser", **_EXAMPLE, "tabs": [
            "Lab Results", "Billing", {"name": "Chart Review", "description": "Progress notes and visit summaries"}]}},
}


class InclusionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_type: RequestType | None = Field(default=None, description=(
        "fhir: files and LOINC codes. browser: tabs to open, or document types when no tabs are given. The SOP "
        "folder's request_type.txt for the EHR, facility or client wins; needed when there is none"))

    request_id: str | None = Field(default=None, description=(
        "Your id for this request (or send X-Request-ID); generated when omitted. Tokens and cost are kept "
        "under it: GET /v1/usage/{request_id}"))
    patient_name: str | None = Field(default=None, min_length=1, description=(
        "Optional, recommended: makes redaction exact. As 'First Last', 'First M. Last' or 'Last, First'. Redacted wherever it appears; never sent"))
    dob: str | None = Field(default=None, min_length=1, description=(
        "Optional; needed for SOP age rules. YYYY-MM-DD or MM/DD/YYYY. Never sent: the model gets the age instead (90 or older above 89)"))
    service_note: str = Field(description="What is being asked for. Redacted before the model sees it")
    roi_request_type: str | None = Field(default=None, examples=["Attorney"], description=(
        "ROI request type (Continued Care, Attorney, Subpoena, ...). For FHIR without dates of service, the EHR's "
        "request_types.json gives the date range for it"))
    request_date: date | None = Field(default=None, description=(
        "Date of request (order created date), YYYY-MM-DD: that date range counts back from it. Default today"))
    ehr: str | None = Field(default=None, examples=["cerner"], description=(
        "The EHR the records come from, by name (cerner, athena, elation) or EMR ID (33333333): the SOPs in sops/general/ "
        "and sops/<ehr>/ are applied, before any given in sops"))
    facility_id: str | None = Field(default=None, examples=["22222227"], description=(
        "Hospital or facility ID: its SOPs (sops/<ehr>/facilities/<id>/) are applied after the EHR's, when there "
        "is such a folder"))
    client: str | None = Field(default=None, examples=["Client A"], description=(
        "Client ID or name: its SOPs (sops/<ehr>/facilities/<facility_id>/clients/<client>/) are applied last, "
        "when there is such a folder"))
    sops: list[Doc] = Field(default=[], description=(
        "SOPs to apply, after the EHR's. Needed when ehr is not given. Not redacted (keep PHI out), cached"))
    candidates: list[str | Candidate] = Field(default=[], max_length=500, description=(
        "Documents to choose from, as names or {id, title, date, description}. Given: the answer is limited to these "
        "and uses their names, even when document_types is given too. "
        "Omitted: the answer lists document types only"))
    tabs: list[str | Tab] = Field(default=[], max_length=500, description=(
        "For browser, ignored otherwise. Tabs in the UI, as names or {name, description}. Given: the "
        "answer is limited to these. Omitted: the answer lists document types"))
    document_types: list[str] = Field(default=[], max_length=500, description=(
        "All possible document types. Without candidates, the answer uses these names only. Without either, it uses "
        "generic names from the SOP"))
    phi: dict[str, Any] | None = Field(default=None, description=(
        "Other known identifiers to redact: mrn, phone, email, other_names (e.g. a guardian)"))
    model: str | None = Field(default=None, description="Deployment; default INCLUSION_API_MODEL or gpt-6-luna")
    restore_phi: bool = Field(default=False, description="Put real values back into the reasons")

    @model_validator(mode="after")
    def _some_sop(self) -> "InclusionRequest":
        if not self.sops and not self.ehr:
            raise ValueError("give ehr (its SOPs are used) or at least one SOP in sops")
        return self

    @field_validator("candidates")
    @classmethod
    def _names_to_candidates(cls, value: list[str | Candidate]) -> list[Candidate]:
        return [Candidate(id=c, title=c) if isinstance(c, str) else c for c in value]


class Rule(BaseModel):
    """One kind of document the SOPs say to include or to exclude for this request."""
    document_type: str = Field(description="Kind of document, in the SOP's words")
    type_label: str | None = Field(description="Label (P1, P2, ...) of the allowed document type this is; null if none")
    type_labels: list[str] = Field(default=[], description=(
        "Every allowed document type label (P1, P2, ...) this rule covers; empty when none is given"))
    dos_from: str | None = Field(description="Start of the date-of-service range that applies, YYYY-MM-DD, or null")
    dos_to: str | None = Field(description="End of the date-of-service range that applies, YYYY-MM-DD, or null")
    dos_dates: list[str] = Field(description="Single dates of service, YYYY-MM-DD, when dates are listed, not a range")
    reason: str = Field(description="Why, in one sentence, citing the service note or SOP")
    special_instructions: str | None = Field(default=None, description=(
        "A limit the SOPs or the patient's special instructions put on this kind of document, in a few words: "
        "how many, which ones (e.g. 'Most recent 1 only', 'Signed copies only'). null when there is none"))
    decision: Literal["include", "exclude"] = Field(description="include: retrieve it. exclude: do not")
    sop_reference: str | None = Field(description="SOP title and section the reason rests on, or null")
    candidates: list[str] = Field(description="Labels (D1, D2, ...) of the listed documents this rule covers")


class Loinc(BaseModel):
    code: str = Field(description="LOINC code, e.g. 11502-2")
    name: str = Field(description="Its LOINC name")


DosSource = Literal["service_note", "request_type", "sop", "none"]


class FhirRule(Rule):
    loinc_codes: list[Loinc] = Field(description="LOINC codes that find this kind of document in FHIR")


class Decision(BaseModel):
    """What to include and exclude for one retrieval request."""
    dos_source: DosSource = Field(description="Where the top-level DOS comes from")
    dos_from: str | None = Field(description="Start of the service note's date-of-service range, YYYY-MM-DD, or null")
    dos_to: str | None = Field(description="End of the service note's date-of-service range, YYYY-MM-DD, or null")
    dos_dates: list[str] = Field(description="The service note's single dates of service, YYYY-MM-DD, else empty")
    rules: list[Rule]
    needs_review: list[str] = Field(description="Points the SOPs do not settle, as short questions")
    other_types: Literal["include", "exclude", "none"] = Field(default="none", description=(
        "With 'Document types allowed': the decision for every label no rule lists, with the top-level DOS. "
        "none without that list"))
    other_types_reason: str | None = Field(default=None, description="Why, for those labels, citing the note or SOP")


class FhirDecision(BaseModel):
    """What to include and exclude for one FHIR retrieval request, with LOINC codes."""
    dos_source: DosSource = Field(description="Where the top-level DOS comes from")
    dos_from: str | None = Field(description="Start of the service note's date-of-service range, YYYY-MM-DD, or null")
    dos_to: str | None = Field(description="End of the service note's date-of-service range, YYYY-MM-DD, or null")
    dos_dates: list[str] = Field(description="The service note's single dates of service, YYYY-MM-DD, else empty")
    rules: list[FhirRule]
    needs_review: list[str] = Field(description="Points the SOPs do not settle, as short questions")
    other_types: Literal["include", "exclude", "none"] = Field(default="none", description=(
        "With 'Document types allowed': the decision for every label no rule lists, with the top-level DOS. "
        "none without that list"))
    other_types_reason: str | None = Field(default=None, description="Why, for those labels, citing the note or SOP")


class LoincOut(Loinc):
    source: Literal["sop", "model"] = Field(description=(
        "sop: the code is written in your SOP, note or document list. model: suggested by the model, verify it"))


class Dos(BaseModel):
    """A date-of-service range. "from" and "to" in JSON."""
    model_config = ConfigDict(populate_by_name=True)

    from_: str | None = Field(default=None, alias="from", description="YYYY-MM-DD")
    to: str | None = Field(default=None, description="YYYY-MM-DD")


class RowBase(BaseModel):
    document_type: str
    dos: Dos | None = Field(default=None, description="Date-of-service range; null when dos_list is used")
    dos_list: list[str] | None = Field(default=None, description="Separate dates of service; null when dos is used")
    reason: str
    special_instructions: str | None = Field(default=None, description=(
        "A limit on this type from the SOPs or the patient's instructions, e.g. 'Most recent 1 only'"))
    sop_reference: str | None = None


class FhirRow(RowBase):
    """One document type and LOINC code. A type with several codes has several rows."""
    loinc: LoincOut | None = Field(description="null when no reliable code is known")
    files: list[str] = Field(default=[], description="Your documents of this type")


class BrowserRow(RowBase):
    """One document type and tab. A type found in several tabs has several rows."""
    tab_name: str | None = Field(description="One of your tabs; null when none were given or none fits")


class Redaction(BaseModel):
    counts: dict[str, int] = Field(default={}, description="What was removed before sending, by kind")
    sent_text: str = Field(default="", description=(
        "The exact request text sent to the model, after redaction. The SOPs and fixed instructions go separately"))


class Summary(BaseModel):
    included: list[str] = Field(default=[], description="Document types to retrieve")
    excluded: list[str] = Field(default=[], description="Document types not to retrieve")


class RetrievalDocument(BaseModel):
    """One document type to retrieve: what to ask the records system for, with its limits and dates."""
    document_type: str
    loinc_codes: list[str] = Field(default=[], description="FHIR: the LOINC codes to search; empty for browser")
    tabs: list[str] = Field(default=[], description="Browser: the tabs to open; empty for FHIR")
    subtypes: list[str] = Field(default=[], description="The specific titles to search for and attach, from the SOP folder")
    special_instructions: str | None = Field(default=None, description="e.g. 'Most recent 1 only'")
    instructions: str | None = Field(default=None, description="Standing instructions for this type or tab, from the SOP folder")
    category: str = Field(default="", description="Its group in the SOP folder, e.g. Reports")
    exclude_keywords: list[str] = Field(default=[], description="Leave out titles with any of these words")
    dos_from: str | None = None
    dos_to: str | None = None
    dos_specific_dates: list[str] = Field(default=[], description="Separate dates of service, instead of a range")


class InclusionResponse(BaseModel):
    request_id: str = Field(description="Look up tokens and cost with GET /v1/usage/{request_id}")
    ok: bool
    request_type: RequestType
    dos: Dos | None = Field(default=None, description="The request's dates of service, as a range")
    dos_list: list[str] | None = Field(default=None, description="Or as separate dates")
    dos_source: DosSource = Field(default="none", description=(
        "service_note: dates in the note. request_type: years configured for this request type. sop: an SOP rule"))
    dos_rule: str | None = Field(default=None, description=(
        "The rule the dates came from when the request gave none, e.g. the request-type matrix row, with what to "
        "do when nothing is found in the range"))
    summary: Summary = Field(default=Summary(), description="The answer in short: names only")
    sop_documents: list[str] = Field(default=[], description=(
        "The SOP documents this answer rests on: the SOP files applied and the master files used, e.g. "
        "33333333/generic_sop.md, 33333333/document_types.json"))
    sop_images: list[str] = Field(default=[], description=(
        "The SOP pictures sent to the model as images: picture files, and pictures inside a .docx or PDF"))
    documents: list[RetrievalDocument] = Field(default=[], description=(
        "What to retrieve, one entry per document type: LOINC codes (FHIR) or tabs (browser), special "
        "instructions and dates. inclusion and exclusion hold the detail and the reasons"))
    inclusion: list[FhirRow] | list[BrowserRow] = []
    exclusion: list[FhirRow] | list[BrowserRow] = []
    needs_review: list[str] = []
    unassigned_ids: list[str] = Field(default=[], description="Candidates, tabs or document types no rule covered: review by hand")
    conflicting_ids: list[str] = Field(default=[], description=(
        "Candidates or document types the model put in both lists: removed from both, review by hand"))
    model: str
    usage: Usage = Usage()
    cost: Cost = Cost()
    redaction: Redaction = Redaction()
    error: ErrorInfo | None = None
    calls: int = Field(default=1, description="Calls made under this request ID so far")
    total_usage: Usage = Field(default=Usage(), description="Tokens of every call under this request ID")
    total_cost: Cost = Field(default=Cost(), description="Cost of every call under this request ID")

    def model_post_init(self, _context) -> None:
        if self.calls == 1 and self.total_usage == Usage():
            self.total_usage = self.usage
            self.total_cost = self.cost
