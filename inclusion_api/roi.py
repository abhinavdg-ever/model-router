"""The ROI request: the chase as the intake system sends it, with the request type and EHR added.

Each patient gets its own decision, under the request ID "<requestId>:<patientRef>". The patient's name,
date of birth, patient ID and member ID are redacted exactly and never sent; the model sees the service note,
the date range, the patient's dates of service and special instructions, and the client and project names.
Import, chase, facility and submitter IDs are echoed back, never sent.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from model_router import Cost, Doc, ErrorInfo, Usage
from inclusion_api import bot_format
from inclusion_api.sop_library import bot_format as load_bot_format

from inclusion_api.schemas import BrowserRow, Candidate, DosSource, FhirRow, InclusionRequest, InclusionResponse, \
    LoincOut, RequestType, Summary, Tab

MAX_PATIENTS = 50


class _Camel(BaseModel):
    """camelCase in JSON, snake_case in Python. Unknown fields are ignored."""
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class Facility(_Camel):
    facility_id: str | None = None
    facility_name: str | None = None


class Project(_Camel):
    project_name: str | None = None
    client_id: str | None = Field(default=None, description="Names the client's SOP folder; else clientName does")
    client_name: str | None = None


class DateRange(_Camel):
    from_: str | None = Field(default=None, alias="from", description="YYYY-MM-DD")
    to: str | None = Field(default=None, description="YYYY-MM-DD")


class RoiPatient(_Camel):
    patient_ref: str | None = Field(default=None, description="Your reference; part of this patient's request ID")
    patient_id: str | None = Field(default=None, description="MRN. Redacted, never sent")
    first_name: str = Field(min_length=1, description="Redacted, never sent")
    last_name: str = Field(min_length=1, description="Redacted, never sent")
    date_of_birth: str | None = Field(default=None, description="YYYY-MM-DD. Never sent: the model gets the age")
    member_id: str | None = Field(default=None, description="Redacted, never sent")
    dates_of_service: list[str] = Field(default=[], description="Visits known for this patient, YYYY-MM-DD")
    special_instructions: str = ""


EXAMPLE = {
    "retrievalType": "fhir",
    "ehr": "33333333",
    "requestId": "1512394",
    "importId": "10002",
    "chaseId": "10402",
    "source": "ROI",
    "facility": {"facilityId": "FAC-0001", "facilityName": "Facility A"},
    "project": {"projectName": "Project A 2026", "clientName": "Client A"},
    "routePreference": "auto",
    "submittedBy": "user.02",
    "patients": [{
        "patientRef": "P2", "patientId": "MRN-0002", "firstName": "TEST", "lastName": "PATIENT 2",
        "dateOfBirth": "1958-05-18", "memberId": "MBR-0002",
        "datesOfService": ["2025-01-10", "2025-04-09", "2025-07-10"], "specialInstructions": ""}],
    "serviceNote": "All medical records from 1/1/2025 through 2026 YTD",
    "dateRange": {"from": "2025-01-01", "to": "2026-12-09"},
}
EXAMPLES = {
    "fhir": {"summary": "FHIR, Cerner", "value": EXAMPLE},
    "browser": {"summary": "Browser automation, athena, Preferred Primary Care", "value": {
        **EXAMPLE, "retrievalType": "browser", "ehr": "666666666",
        "facility": {"facilityId": "22222222", "facilityName": "Preferred Primary Care"}}},
    "elation": {"summary": "Browser automation, Elation, Suvisha, client HCSC", "value": {
        **EXAMPLE, "retrievalType": "browser", "ehr": "77777777", "facility": {"facilityId": "11111111", "facilityName": "Suvisha"},
        "project": {"projectName": "HCSC 2026", "clientName": "HCSC"}}},
}


RoiRequestType = Literal[
    "Continued Care", "Transition of Care", "Health Insurance", "Patient/Individual", "Others",
    "Workers Compensation", "Disability", "Attorney", "Life Insurance", "HITECH", "Subpoena", "Government"]
BILLING = {"Continued Care": "Non-Billable", "Transition of Care": "Non-Billable", "Health Insurance": "Non-Billable",
           "Patient/Individual": "Non-Billable", "Government": "Non-Billable", "Others": "Billable",
           "Workers Compensation": "Billable", "Disability": "Billable", "Attorney": "Billable",
           "Life Insurance": "Billable", "HITECH": "Billable", "Subpoena": "Billable"}


class RoiRequest(_Camel):
    retrieval_type: RequestType | None = Field(default=None, description=(
        "Optional: fhir or browser. The SOP folder's request_type.txt for the EHR, facility or client wins; needed only "
        "when there is none"))
    ehr: str | None = Field(default=None, description=(
        "The EHR by name (cerner, athena, elation) or EMR ID (33333333): its SOPs are applied, and the facility's when "
        "sops/<ehr>/facilities/<facilityId>/ exists. Needed when sops is empty"))
    request_type: RoiRequestType | None = Field(default=None, description=(
        "Optional: the ROI request type. For FHIR without dates of service in serviceNote or dateRange, the "
        "EHR's request_types.json gives the date range: 2 or 5 years back from orderDate, or DOB to present. "
        "Not given: 5 years"))
    billing_type: Literal["Billable", "Non-Billable"] | None = Field(default=None, description=(
        "Filled in from the request type when left out"))
    order_date: date | None = Field(default=None, examples=["2026-12-09"], description=(
        "Optional. The order created date (date of request), YYYY-MM-DD: the date range counts back from it. Default today"))
    request_id: str = Field(min_length=1, max_length=100, description="Each patient's answer is kept under "
                            "<requestId>:<patientRef>")
    import_id: str | None = None
    chase_id: str | None = None
    source: str | None = None
    facility: Facility | None = None
    project: Project | None = None
    route_preference: str | None = None
    submitted_by: str | None = None
    patients: list[RoiPatient] = Field(min_length=1, max_length=MAX_PATIENTS)
    service_note: str = Field(min_length=1, description="Redacted before the model sees it")
    date_range: DateRange | None = None
    sops: list[Doc] = Field(default=[], description="More SOPs, applied after the EHR's")
    documents: list[str | Candidate] = Field(default=[], max_length=500, description=(
        "Documents on hand, as names or {id, title, date, description}: the answer is limited to these"))
    tabs: list[str | Tab] = Field(default=[], max_length=500, description="For browser: the tabs in the UI")
    document_types: list[str] = Field(default=[], max_length=500, description="All possible document types")
    model: str | None = None
    restore_phi: bool = False


class RoiRow(_Camel):
    """One document type: with a tab (browser) or a LOINC code and files (FHIR). Separate dates of service give
    one row per date, in dosSpecificDate; a range is in dosFrom and dosTo."""
    document_type: str
    tab_name: str | None = Field(default=None, description="Browser: the tab to open; null for FHIR or no fitting tab")
    loinc: LoincOut | None = Field(default=None, description="FHIR: the LOINC code; null for browser or none known")
    files: list[str] = Field(default=[], description="FHIR: your documents of this type")
    special_instructions: str | None = Field(default=None, description="e.g. 'Most recent 1 only'")
    dos_from: str | None = None
    dos_to: str | None = None
    dos_specific_date: str | None = None
    reason: str
    sop_reference: str | None = None


class RoiDocument(_Camel):
    """One document type to retrieve: what to ask the records system for, with its limits and dates."""
    document_type: str
    loinc_codes: list[str] = Field(default=[], description="FHIR: the LOINC codes to search; empty for browser")
    tabs: list[str] = Field(default=[], description="Browser: the tabs to open; empty for FHIR")
    subtypes: list[str] = Field(default=[], description="The specific titles to search for and attach")
    special_instructions: str | None = Field(default=None, description="e.g. 'Most recent 1 only'")
    instructions: str | None = Field(default=None, description="Standing instructions for this type or tab")
    category: str = Field(default="", description="Its group in the SOP folder, e.g. Reports")
    exclude_keywords: list[str] = Field(default=[], description="Leave out titles with any of these words")
    dos_from: str | None = None
    dos_to: str | None = None
    dos_specific_dates: list[str] = Field(default=[], description="Separate dates of service, instead of a range")


class RoiPatientResult(_Camel):
    patient_ref: str | None
    request_id: str = Field(description="GET /v1/inclusion-exclusion/{requestId} returns this patient's answer again")
    ok: bool
    dos_from: str | None = None
    dos_to: str | None = None
    dos_specific_dates: list[str] = []
    dos_source: DosSource = "none"
    dos_rule: str | None = Field(default=None, description=(
        "When the request gave no dates: the rule they came from, e.g. 'Attorney (Billable): 5 years back from "
        "2026-12-01; latest: Last 1 Specific Report for each Document; if none found: Extend the range'"))
    summary: Summary = Summary()
    sop_documents: list[str] = Field(default=[], description="The SOP files applied and the master files used")
    sop_images: list[str] = Field(default=[], description="The SOP pictures sent to the model as images")
    documents: list[RoiDocument] = Field(default=[], description=(
        "What to retrieve, one entry per document type: LOINC codes (FHIR) or tabs (browser), special "
        "instructions and dates. inclusion and exclusion hold the detail and the reasons"))
    inclusion: list[RoiRow] = []
    exclusion: list[RoiRow] = []
    needs_review: list[str] = []
    unassigned_ids: list[str] = []
    conflicting_ids: list[str] = []
    model: str
    usage: Usage = Usage()
    cost: Cost = Cost()
    redaction_counts: dict[str, int] = {}
    error: ErrorInfo | None = None
    bot_payload: dict[str, Any] | None = Field(default=None, description=(
        "The retrieval bot's JSON for this patient, from the EHR's bot_format.json; null when there is none or the "
        "answer failed. ID and password are always left empty"))


class Stored(_Camel):
    container: str
    ids: list[str] = Field(default=[], description="The document ids written, one per patient")
    error: str | None = Field(default=None, description="Set when a write failed; the answer is still returned")


class RoiResponse(_Camel):
    request_id: str
    import_id: str | None = None
    chase_id: str | None = None
    source: str | None = None
    retrieval_type: RequestType | None = Field(default=None, description="fhir or browser, as decided for the patients")
    ehr: str | None = None
    route_preference: str | None = None
    ok: bool = Field(description="Every patient answered")
    patients: list[RoiPatientResult]
    bot_format: str | None = Field(default=None, description="The bot_format.json that shaped botPayload")
    stored: Stored | None = Field(default=None, description=(
        "Where the answers were written: the Cosmos container DocumentRequests, one document per patient. "
        "null when Cosmos is not configured"))
    total_usage: Usage = Usage()
    total_cost: Cost = Cost()


def patient_request_id(req: RoiRequest, index: int, patient: RoiPatient) -> str:
    return f"{req.request_id}:{patient.patient_ref or index}"


def _lines(req: RoiRequest, patient: RoiPatient) -> list[str]:
    lines = [req.service_note.strip()]
    billing = req.billing_type or BILLING.get(req.request_type or "")
    terms = [("Billing type", billing), ("Request type", req.request_type),
             ("Order date", req.order_date.isoformat() if req.order_date else None)]
    lines += [f"{label}: {value}" for label, value in terms if value]
    if req.date_range and (req.date_range.from_ or req.date_range.to):
        lines.append(f"Request date range: {req.date_range.from_ or 'open'} to {req.date_range.to or 'open'}")
    if patient.dates_of_service:
        lines.append(f"Patient's dates of service: {', '.join(patient.dates_of_service)}")
    if patient.special_instructions.strip():
        lines.append(f"Special instructions: {patient.special_instructions.strip()}")
    project = req.project or Project()
    client = "; ".join(filter(None, [project.client_name and f"Client: {project.client_name}",
                                     project.project_name and f"Project: {project.project_name}"]))
    if client:
        lines.append(client)
    return lines


def _phi(patient: RoiPatient) -> dict[str, Any]:
    known: dict[str, Any] = {"mrn": patient.patient_id}
    if patient.member_id:
        known["other"] = [patient.member_id]
    return {k: v for k, v in known.items() if v}


def to_inclusion(req: RoiRequest, index: int, patient: RoiPatient) -> InclusionRequest:
    """One patient's request, in the form the decision takes."""
    return InclusionRequest(
        request_type=req.retrieval_type, request_id=patient_request_id(req, index, patient),
        patient_name=f"{patient.last_name.strip()}, {patient.first_name.strip()}", dob=patient.date_of_birth or None,
        service_note="\n".join(_lines(req, patient)), ehr=req.ehr, sops=req.sops, candidates=req.documents,
        facility_id=req.facility.facility_id if req.facility else None,
        roi_request_type=req.request_type, request_date=req.order_date,
        client=(req.project.client_id or req.project.client_name) if req.project else None,
        tabs=req.tabs, document_types=req.document_types, phi=_phi(patient) or None, model=req.model,
        restore_phi=req.restore_phi)


def _rows(rows: list[FhirRow] | list[BrowserRow]) -> list[RoiRow]:
    out: list[RoiRow] = []
    for row in rows:
        base = {"document_type": row.document_type, "special_instructions": row.special_instructions,
                "reason": row.reason, "sop_reference": row.sop_reference}
        if isinstance(row, BrowserRow):
            base["tab_name"] = row.tab_name
        else:
            base.update(loinc=row.loinc, files=row.files)
        if row.dos_list:
            out += [RoiRow(**base, dos_specific_date=day) for day in row.dos_list]
        else:
            out.append(RoiRow(**base, dos_from=row.dos.from_ if row.dos else None, dos_to=row.dos.to if row.dos else None))
    return out


def patient_result(request_id: str, patient: RoiPatient, answer: InclusionResponse) -> RoiPatientResult:
    return RoiPatientResult(
        patient_ref=patient.patient_ref, request_id=request_id, ok=answer.ok,
        dos_from=answer.dos.from_ if answer.dos else None, dos_to=answer.dos.to if answer.dos else None,
        dos_specific_dates=answer.dos_list or [], dos_source=answer.dos_source, dos_rule=answer.dos_rule, summary=answer.summary,
        sop_documents=answer.sop_documents, sop_images=answer.sop_images,
        documents=[RoiDocument(**d.model_dump()) for d in answer.documents], inclusion=_rows(answer.inclusion), exclusion=_rows(answer.exclusion), needs_review=answer.needs_review,
        unassigned_ids=answer.unassigned_ids, conflicting_ids=answer.conflicting_ids, model=answer.model,
        usage=answer.usage, cost=answer.cost, redaction_counts=answer.redaction.counts, error=answer.error)


def to_response(req: RoiRequest, answers: list[tuple[str, RoiPatient, InclusionResponse]]) -> RoiResponse:
    total = Usage()
    costs: list[float] = []
    for _, _, answer in answers:
        total = total + answer.usage
        if answer.cost.usd is not None:
            costs.append(answer.cost.usd)
    results = [patient_result(rid, p, a) for rid, p, a in answers]
    found = load_bot_format(req.ehr, req.facility.facility_id if req.facility else None,
                            (req.project.client_id or req.project.client_name) if req.project else None)
    channel = answers[0][2].request_type if answers else req.retrieval_type
    if found:
        fmt, source = found
        for (_, patient, _), result in zip(answers, results):
            if result.ok:
                result.bot_payload = bot_format.payload(fmt, source, req=req, patient=patient, result=result,
                                                        retrieval_type=channel)
    return RoiResponse(
        request_id=req.request_id, import_id=req.import_id, chase_id=req.chase_id, source=req.source,
        bot_format=found[1] if found else None,
        retrieval_type=channel, ehr=req.ehr,
        route_preference=req.route_preference,
        ok=all(a.ok for _, _, a in answers),
        patients=results,
        total_usage=total, total_cost=Cost(usd=round(sum(costs), 6) if costs else None))
