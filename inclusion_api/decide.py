"""Build the request for the model and turn its answer into lists of the caller's document ids.

Candidates are sent as D1, D2, ... so the caller's ids (which may embed MRNs or encounter numbers)
never reach the model; the labels are mapped back here. Browser tabs are labelled T1, T2, ... The patient's name and DOB are used to redact
exactly; the model sees the name's placeholder and the age, never the DOB.
"""
from __future__ import annotations

import os
import re
from datetime import date
from typing import Any, get_args

from model_router import Doc, Image, KnownPHI, LLMResult, ModelRouter

from inclusion_api.router_client import RouterClient
from inclusion_api.sop_library import MASTER, REQUEST_TYPES_FILE, MasterType, library_images, library_sops, master as load_master, \
    most_specific_source, request_type, request_types
from inclusion_api.schemas import BrowserRow, Decision, Dos, FhirDecision, FhirRow, FhirRule, InclusionRequest, \
    InclusionResponse, Loinc, LoincOut, Redaction, RequestType, RetrievalDocument, Rule, Summary, Tab

SYSTEM = """You decide which medical-record documents to retrieve for a request.

Inputs: the patient (a placeholder and an age, when known), the service note (what the requester asks for), the SOPs
in <documents> (the rules), and possibly a labelled list of documents on hand or of browser tabs.

- Apply the SOPs as written. Do not add rules of your own. Where the SOPs and the service note disagree,
  follow the SOPs and add a needs_review question. The SOPs come in order: general, then the EHR's, the
  facility's and the client's. Where they differ, the later one wins.
- Use the age for any age rule in the SOPs. Where an SOP needs an age on a date other than today, work it
  out from the age, or add a needs_review question when it is borderline or the age is not given.
- rules: one rule for each kind of document, marked include or exclude, with the dates of service that apply
  (from the service note or the SOP), the reason, and the SOP section it rests on. Include what the SOPs and
  the note say to retrieve. Exclude what they say not to retrieve, or what falls outside the dates.
- Dates of service (DOS): a range goes in dos_from and dos_to, with dos_dates empty. Separate dates go in
  dos_dates, with dos_from and dos_to null; never turn separate dates into a range. The top-level DOS is what
  the service note asks for; a rule's DOS is that, unless an SOP sets other dates for that kind of document.
  dos_source is service_note when the note gives dates; they always win. When the note gives none, use the
  look-back range if one is stated under the service note (dos_source request_type), else a look-back period
  the SOPs set for this request (by its billing type, request type or other terms), counted back from the date
  of request, or from today when none is given (dos_source sop). When there is none of
  these, leave the dates empty, set dos_source none and add a needs_review question. Never assume a period.
- Give one rule for every kind of document the SOPs name, also when nothing listed matches it: then its
  candidates are empty.
- When "Document types allowed" is given (P1, P2, ...): set other_types to the decision for the labels in
  general, with other_types_reason. A request for all or any medical records, or for a date range without
  naming kinds of document, is other_types include: every type not named in a rule is retrieved, and the
  types the SOPs exclude get exclude rules. Only when the request names some kinds of document (an EKG, the
  last discharge summary) is other_types exclude. Then write rules only for the labels that differ from that: another decision,
  other dates or special instructions. Put each such label in exactly one rule's type_labels; one rule may
  cover several labels that share everything. Match by meaning; the SOPs' wording will differ, and a
  narrower or broader name for the same kind of document fits. type_label is the first of type_labels. Only
  when the SOPs name a kind of document that no label fits, add a rule with empty type_labels and type_label
  null. Without that list, type_labels is empty and type_label null everywhere.
- special_instructions: a limit the SOPs or the patient's special instructions put on that kind of document
  (how many, which ones), in a few words, e.g. "Most recent 1 only" for an SOP that asks for the last EKG.
  It does not change the dates of service. null when there is no such limit.
- needs_review: short questions for points the SOPs leave open. Empty when everything is settled.
- Placeholders such as [NAME_1] stand for removed patient details. Keep them as they are.
- Dates as YYYY-MM-DD."""

FHIR = """

This is a FHIR request.
- When documents are listed (D1, D2, ...), put every label in exactly one rule's candidates. A document that
  no rule covers is left out of both lists. Never invent labels.
- loinc_codes: the LOINC document-type codes to search DocumentReference.type with and, when the SOPs or the
  note name a specific test, that test's codes. Use the codes written in the SOPs when there are any.
  Otherwise give only codes you are certain of; leave the list empty rather than guess. Common document types:
  laboratory report 11502-2, discharge summary 18842-5, progress note 11506-3, consultation note 11488-4,
  history and physical 34117-2, operative note 11504-8, diagnostic imaging study 18748-4."""

BROWSER = """

This is a browser automation request: a robot opens tabs in a records system.
- When tabs are listed (T1, T2, ...), candidates holds the labels of the tabs where that kind of document is
  found. Choose only from the listed tabs and never invent labels. A tab that may hold anything to retrieve
  belongs to an include rule, even if it also holds excluded documents. Give a tab to an exclude rule only
  when nothing in it is to be retrieved.
- When a kind of document to retrieve has no fitting tab, still list the rule, with empty candidates, and add
  a needs_review question."""

LOINC = re.compile(r"^\d{1,7}-\d$")
# A master of about 80 types to decide is about 8,000 output tokens; gpt-4o, the smallest limit in use, allows 16,384.
MAX_TOKENS = 16_000
FOLDER_LISTS = "Document types and tabs from the SOP folder"
ALLOWED_HEADING = ("Document types allowed (every type the records system has; the names to answer with, "
                   "not what is asked for):")

INITIAL = re.compile(r"^[A-Za-z]\.?$")


class PatientError(ValueError):
    pass


def name_parts(full: str) -> dict[str, str]:
    """'Maria J. Gonzalez', 'GONZALEZ, MARIA J' -> first, given (middle names), last. Initials are dropped:
    the name matcher already allows a middle initial between parts."""
    text = " ".join(full.replace(",", " , ").split())
    if "," in text:
        last, _, rest = text.partition(",")
        first_words, last_words = rest.split(), last.split()
    else:
        words = text.split()
        first_words, last_words = words[:-1], words[-1:]
    first_words = [w for w in first_words if not INITIAL.match(w)]
    if not (first_words or last_words):
        raise PatientError("patient_name: give at least one name")
    parts = {"first_name": first_words[0]} if first_words else {}
    if len(first_words) > 1:
        parts["given_name"] = " ".join(first_words[1:])
    if last_words:
        parts["last_name"] = " ".join(last_words)
    return parts


def patient_phi(req: InclusionRequest, field_map: dict[str, str]) -> KnownPHI:
    details: dict[str, Any] = dict(req.phi or {})
    name = req.patient_name or details.get("name")
    if name:
        for key in ("firstname", "first_name", "givenname", "given_name", "lastname", "last_name", "name"):
            details.pop(key, None)
    if req.dob:
        details.pop("dob", None)
    known = KnownPHI.from_request(details, field_map)
    if name:
        known = known.model_copy(update=name_parts(str(name)))
    if not req.dob:
        return known
    born = KnownPHI.from_request({"dob": req.dob}).dob
    if born is None:
        raise PatientError("dob: use YYYY-MM-DD or MM/DD/YYYY")
    if born > date.today():
        raise PatientError("dob: in the future")
    return known.model_copy(update={"dob": born})


def age_text(born: date, today: date | None = None) -> str:
    today = today or date.today()
    age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return "90 or older" if age >= 90 else str(age)


def labelled(req: InclusionRequest) -> dict[str, str]:
    """The labels the model sees, each with the caller's document id or tab name."""
    if req.request_type == "fhir":
        return {f"D{i}": c.id for i, c in enumerate(req.candidates, 1)}
    return {f"T{i}": t.name if isinstance(t, Tab) else t for i, t in enumerate(req.tabs, 1)}


def _listing(req: InclusionRequest) -> list[str]:
    if req.request_type == "fhir":
        if not req.candidates:
            return ["No documents are listed: give document types only, with empty candidates."]
        rows = [(c.title, c.date, c.description) for c in req.candidates]
        heading, letter = "Documents on hand:", "D"
    else:
        if not req.tabs:
            return ["No tabs are listed: give document types only, with empty candidates."]
        rows = [(t.name, t.description) if isinstance(t, Tab) else (t,) for t in req.tabs]
        heading, letter = "Browser tabs:", "T"
    return [heading] + [" | ".join([f"{letter}{i}", *filter(None, row)]) for i, row in enumerate(rows, 1)]


def parse_lookback(raw: str) -> dict[str, int]:
    """'fhir=2,browser=3' -> years to look back by request type."""
    out: dict[str, int] = {}
    for entry in filter(None, (e.strip() for e in raw.split(","))):
        name, _, years = (part.strip() for part in entry.partition("="))
        if name not in get_args(RequestType) or not years.isdecimal() or not 1 <= int(years) <= 100:
            raise ValueError(f"expected fhir=years or browser=years, not '{entry}'")
        out[name] = int(years)
    return out


def lookback_range(years: int | None, today: date | None = None) -> tuple[str, str] | None:
    """The dates to use when the note has none, or None when no years are configured."""
    if years is None:
        return None
    today = today or date.today()
    try:
        start = today.replace(year=today.year - years)
    except ValueError:   # 29 February
        start = today.replace(year=today.year - years, day=28)
    return start.isoformat(), today.isoformat()


def matrix_period(req: InclusionRequest, born: date | None) -> tuple[tuple[str, str] | None, str | None]:
    """The date range of the EHR's request-type matrix for a request without dates, and the rule it came from."""
    table = request_types(req.ehr, req.facility_id, req.client) if req.ehr else None
    if table is None:
        return None, None
    on = req.request_date or date.today()
    row = table.row(req.roi_request_type)
    if row is None:
        rule = (f"{req.roi_request_type}: not in the matrix" if req.roi_request_type else "No request type") + \
            f"; {table.default_years} years back from {on.isoformat()}"
        return lookback_range(table.default_years, on), rule
    tail = f"; latest: {row.latest}" if row.latest else ""
    tail += f"; if none found: {row.if_none_found}" if row.if_none_found else ""
    head = f"{row.name} ({row.billing_type})" if row.billing_type else row.name
    if row.dob_to_present:
        period = (born.isoformat(), on.isoformat()) if born else None
        return period, f"{head}: DOB to {on.isoformat()}" + ("" if born else " (no DOB given)") + tail
    years = row.years if row.years is not None else table.default_years
    return lookback_range(years, on), f"{head}: {years} years back from {on.isoformat()}{tail}"


def _type_names(req: InclusionRequest) -> list[str]:
    """The names the model may use. A browser request has no files, so its candidates are names too."""
    if req.request_type == "browser" and req.candidates:
        return list(dict.fromkeys(c.title for c in req.candidates))
    return req.document_types


def _type_lines(req: InclusionRequest, subtypes: dict[str, list[str]] | None = None) -> list[str]:
    names = _type_names(req)
    if not names:
        return []
    known = subtypes or {}
    return [ALLOWED_HEADING, *(f"P{i} | {t}" + (f" | covers: {', '.join(known[t])}" if known.get(t) else "")
                               for i, t in enumerate(names, 1))]


def folder_lists(req: InclusionRequest, subtypes: dict[str, list[str]]) -> Doc:
    """The document types and tabs from the SOP folder, sent like an SOP: they hold no patient data, and their
    titles ("Trauma Note", "Quick View") would otherwise be taken for names and redacted."""
    tabs = _listing(req) if req.request_type == "browser" else []
    return Doc(title=FOLDER_LISTS, content="\n".join([*_type_lines(req, subtypes), "", *tabs]).strip())


def _request_lines(req: InclusionRequest, period: tuple[str, str] | None, in_document: bool = False) -> list[str]:
    lines = [f"Today: {date.today().isoformat()}", f"Retrieval channel: {req.request_type}"]
    if in_document:
        lines.append(f"Document types allowed{' and browser tabs' if req.request_type == 'browser' else ''}: "
                     f"in the document \"{FOLDER_LISTS}\".")
    else:
        lines += _type_lines(req)
    if period:
        lines.append(f"If the service note above gives no dates of service, the DOS is dos_from {period[0]}, "
                     f"dos_to {period[1]}, dos_source request_type. If it gives dates, ignore this line.")
    return lines


def user_turn(req: InclusionRequest, phi: KnownPHI, period: tuple[str, str] | None = None,
              in_document: bool = False) -> str:
    patient = [req.patient_name.strip()] if req.patient_name else []
    if phi.dob:
        patient.append(f"age {age_text(phi.dob)} as of {date.today().isoformat()}")
    return "\n".join([f"Patient: {', '.join(patient) or 'not given'}", "", "Service note:", req.service_note.strip(),
                      "", *_request_lines(req, period, in_document), "",
                      *([] if in_document and req.request_type == "browser" else _listing(req))])


def valid_loinc(code: str) -> bool:
    """Format and check digit (mod 10). Catches mistyped and most invented codes, not wrong-but-real ones."""
    if not LOINC.match(code):
        return False
    number, check = code.split("-")
    total = 0
    for i, digit in enumerate(reversed(number)):
        n = int(digit) * (2 if i % 2 == 0 else 1)
        total += n - 9 if n > 9 else n
    return (10 - total % 10) % 10 == int(check)


def _loinc(codes: list[Loinc], given: str) -> list[LoincOut]:
    out: dict[str, LoincOut] = {}
    for c in codes:
        code = c.code.strip()
        if valid_loinc(code):
            in_text = re.search(rf"(?<![\d-]){re.escape(code)}(?!\d)", given)
            out.setdefault(code, LoincOut(code=code, name=c.name, source="sop" if in_text else "model"))
    return list(out.values())


def sops_for(req: InclusionRequest) -> list[Doc]:
    """The EHR's SOPs from the folder, then the caller's own."""
    return (library_sops(req.ehr, req.facility_id, req.client) if req.ehr else []) + req.sops


def sop_images(req: InclusionRequest) -> list[Image]:
    """The SOP folder's pictures, up to INCLUSION_API_SOP_IMAGES (default 16; 0 sends none)."""
    raw = os.environ.get("INCLUSION_API_SOP_IMAGES", "").strip()
    limit = int(raw) if raw.isdigit() else 16
    return library_images(req.ehr, req.facility_id, req.client, limit) if req.ehr and limit else []


def _given_text(req: InclusionRequest) -> str:
    return "\n".join([req.service_note, *(d.content for d in sops_for(req)),
                      *(f"{c.title} {c.description or ''}" for c in req.candidates)])


def _iso(value: str | None) -> str | None:
    """A YYYY-MM-DD date, or None for anything else (a placeholder such as [DOB_1])."""
    try:
        return date.fromisoformat(value).isoformat() if value else None
    except ValueError:
        return None


def _dos(start: str | None, end: str | None, dates: list[str]) -> dict[str, Any]:
    """The dos / dos_list pair: a range or separate dates, never both."""
    start, end, dates = _iso(start), _iso(end), [d for d in map(_iso, dates) if d]
    if start or end:
        return {"dos": Dos(from_=start, to=end)}
    return {"dos_list": dates} if dates else {}


def _fold(name: str | None) -> str:
    return " ".join((name or "").lower().split())


def _codes(name: str | None, rule: Rule, given: str, master: dict[str, MasterType]) -> list[LoincOut]:
    """A type in the EHR's master takes the master's codes, none when it has none; otherwise the model's."""
    known = master.get(_fold(name))
    if known is None:
        return _loinc(rule.loinc_codes, given)
    return [LoincOut(code=code, name=known.document_type, source="sop") for code in known.loinc]


def _master_exclusions(master: list[MasterType], ehr: str | None, fhir: bool,
                       dos: dict[str, Any]) -> list[FhirRow] | list[BrowserRow]:
    """The master's always-excluded types, decided without the model."""
    rows: list[Any] = []
    for item in (m for m in master if m.sop_excluded):
        if item.is_tab:
            rows.append(BrowserRow(document_type=item.document_type, tab_name=item.document_type, sop_reference=item.source,
                                   reason=f"Excluded by SOP: {item.reason or f'tab marked No ({item.description or item.document_type})'}",
                                   **dos))
            continue
        common = {"document_type": item.document_type, "reason": f"Excluded by SOP: {item.reason or item.category}",
                  "sop_reference": item.source or MASTER, **dos}
        if not fhir:
            rows.append(BrowserRow(**common, tab_name=None))
            continue
        codes = [LoincOut(code=c, name=item.document_type, source="sop") for c in item.loinc]
        rows += [FhirRow(**common, loinc=code) for code in codes or [None]]
    return rows


def _one_per_type(rules: list[Rule], by_label: dict[str, str]) -> list[Rule]:
    """A rule over several allowed types becomes one rule per type, each named after its type."""
    out: list[Rule] = []
    for rule in rules:
        labels = [x.strip().upper() for x in rule.type_labels if x.strip().upper() in by_label]
        if len(labels) < 2:
            out.append(rule.model_copy(update={"type_label": labels[0]}) if labels else rule)
            continue
        out += [rule.model_copy(update={"type_label": label, "document_type": by_label[label]}) for label in labels]
    return out


def _other_types(decision: Any, rules: list[Rule], by_label: dict[str, str]) -> list[Rule]:
    """One rule for each allowed type no rule names, by the answer's other_types."""
    if decision.other_types == "none" or not by_label:
        return []
    named = {(r.type_label or "").strip().upper() for r in rules}
    reason = decision.other_types_reason or (
        "Within the request's scope" if decision.other_types == "include" else "Not asked for in the request")
    return [FhirRule(document_type=name, type_label=label, dos_from=decision.dos_from, dos_to=decision.dos_to,
                     dos_dates=decision.dos_dates, reason=reason, decision=decision.other_types, sop_reference=None,
                     candidates=[], loinc_codes=[])
            for label, name in by_label.items() if label not in named]


def _own_tabs(rules: list[Rule], ids: dict[str, str], name_of: Any) -> list[Rule]:
    """With a browser master, a type named exactly like a listed tab is found in that tab, also when the rule gave none."""
    by_name = {_fold(name): label for label, name in ids.items()}
    out = []
    for rule in rules:
        label = by_name.get(_fold(name_of(rule)))
        if label and not rule.candidates:
            rule = rule.model_copy(update={"candidates": [label]})
        out.append(rule)
    return out


def _sent_text(res: LLMResult[Any]) -> str:
    turns = [m["content"] for m in res.redaction.sent if m.get("role") == "user"]
    return turns[-1] if turns else ""


def to_response(res: LLMResult[Any], req: InclusionRequest, model: str, request_id: str,
                period: tuple[str, str] | None = None, master: list[MasterType] | None = None) -> InclusionResponse:
    out = InclusionResponse(request_id=request_id, ok=res.ok, request_type=req.request_type, model=res.model or model,
                            usage=res.usage, cost=res.cost, error=res.error,
                            redaction=Redaction(counts=res.redaction.counts, sent_text=_sent_text(res)))
    if not res.ok or res.parsed is None:
        return out
    fhir = req.request_type == "fhir"
    ids = labelled(req)
    given = _given_text(req)
    decision = res.parsed

    dos = _dos(decision.dos_from, decision.dos_to, decision.dos_dates)
    source = decision.dos_source
    fallback: dict[str, Any] = {}
    if period and (not dos or source == "request_type"):   # the configured years, whatever the model wrote
        dos = fallback = _dos(*period, [])
        source = "request_type"
    elif not dos:
        source = "none"
    elif source == "request_type":   # no years configured, so they came from an SOP
        source = "sop"
    out.dos, out.dos_list, out.dos_source = dos.get("dos"), dos.get("dos_list"), source
    matrix = source == "request_type"   # the request gave no dates: every row takes the configured range

    by_file = fhir and bool(req.candidates)   # rows are then named after the candidates, not the document types
    titles = {c.id: c.title for c in req.candidates}
    allowed = [] if by_file else _type_names(req)
    by_master = {_fold(m.document_type): m for m in master or []}
    by_label = {f"P{i}": t for i, t in enumerate(allowed, 1)}
    by_name = {" ".join(t.lower().split()): t for t in allowed}

    def listed_type(rule: Rule) -> str | None:
        """The caller's name for this rule's type; None when document_types is given and does not have it."""
        if not allowed:
            return rule.document_type
        return (by_label.get((rule.type_label or "").strip().upper())
                or by_name.get(" ".join(rule.document_type.lower().split())))

    rules = _one_per_type(decision.rules, by_label)
    rules += _other_types(decision, rules, by_label)
    if any(m.is_tab for m in master or []):
        rules = _own_tabs(rules, ids, listed_type)
    includes = [r for r in rules if r.decision == "include" and listed_type(r) is not None]
    excludes = [r for r in rules if r.decision == "exclude" and listed_type(r) is not None]

    def key(rule: Rule) -> str:
        return " ".join((listed_type(rule) or "").lower().split())

    # without files to tell them apart, one type in both lists is a contradiction: a person decides
    clash = set() if by_file else {key(r) for r in includes} & {key(r) for r in excludes}
    clashing = list(dict.fromkeys(listed_type(r) for r in includes if key(r) in clash))
    includes = [r for r in includes if key(r) not in clash]
    excludes = [r for r in excludes if key(r) not in clash]

    def covered(rules: list[Rule]) -> list[str]:
        labels = [x.strip().upper() for r in rules for x in r.candidates]
        return list(dict.fromkeys(ids[x] for x in labels if x in ids))

    def rows(rules: list[Rule], drop: set[str]) -> list[FhirRow] | list[BrowserRow]:
        found = []
        for rule in rules:
            items = [x for x in covered([rule]) if x not in drop]
            if ids and not items:   # the caller's list is a limit
                continue
            common = {"reason": rule.reason, "sop_reference": rule.sop_reference,
                      "special_instructions": rule.special_instructions,
                      **(fallback if matrix else _dos(rule.dos_from, rule.dos_to, rule.dos_dates) or fallback)}
            if not fhir:
                found += [BrowserRow(**common, document_type=listed_type(rule), tab_name=tab) for tab in items or [None]]
                continue
            files: dict[str, list[str]] = {} if by_file else {listed_type(rule): []}
            for item in items:
                files.setdefault(titles[item], []).append(item)
            found += [FhirRow(**common, document_type=name, loinc=code, files=group)
                      for name, group in files.items()
                      for code in _codes(listed_type(rule), rule, given, by_master) or [None]]
        return found

    included, excluded = covered(includes), covered(excludes)
    both = set(included) & set(excluded)
    # a document in both lists needs a person; a tab in both holds something to retrieve, so it is opened
    out.inclusion = rows(includes, both if fhir else set())
    out.exclusion = rows(excludes, both) + _master_exclusions(master or [], req.ehr, fhir, dos)
    # every name the caller listed is accounted for, also one without a document or tab
    excluded_names = [listed_type(r) for r in excludes] if allowed else [r.document_type for r in out.exclusion]
    excluded_names += [m.document_type for m in master or [] if m.sop_excluded]
    out.summary = Summary(included=list(dict.fromkeys(r.document_type for r in out.inclusion)),
                          excluded=list(dict.fromkeys(excluded_names)))
    out.needs_review = decision.needs_review
    names = list(dict.fromkeys(ids.values()))
    out.unassigned_ids = [x for x in names if x not in included and x not in excluded]
    judged = {listed_type(r) for r in [*includes, *excludes]}
    out.unassigned_ids += [t for t in dict.fromkeys(allowed) if t not in judged and t not in clashing]
    out.conflicting_ids = ([x for x in names if x in both] if fhir else []) + clashing
    return out


def decide(router: ModelRouter | RouterClient, req: InclusionRequest, default_model: str, request_id: str,
           lookback: dict[str, int] | None = None) -> tuple[InclusionResponse, LLMResult[Any]]:
    channel = request_type(req.ehr, req.facility_id, req.client, req.request_type)
    req = req.model_copy(update={"request_type": channel})
    remote = isinstance(router, RouterClient)
    phi = patient_phi(req, {} if remote else router.config.redaction.request_field_map)
    model = req.model or default_model
    fhir = req.request_type == "fhir"
    period, dos_rule = matrix_period(req, phi.dob) if fhir else (None, None)
    period = period or lookback_range((lookback or {}).get(req.request_type))
    req, master = _with_master(req, fhir)
    sops = sops_for(req)
    images = sop_images(req)
    lists = [folder_lists(req, {m.document_type: m.subtypes for m in master if m.subtypes})] if master else []
    res = router.run(model, SYSTEM + (FHIR if fhir else BROWSER), user_turn(req, phi, period, bool(master)),
                     documents=sops + lists, images=images,
                     response_model=FhirDecision if fhir else Decision, phi=phi, restore_phi=req.restore_phi,
                     max_tokens=MAX_TOKENS, temperature=0, **({"request_id": request_id} if remote else {}))
    out = to_response(res, req, model, request_id, period, master)
    if out.dos_source == "request_type" and dos_rule:
        out.dos_rule = dos_rule
    _name_master_tabs(out, master)
    out.documents = retrieval_documents(out.inclusion, master)
    out.sop_images = [i.title for i in images]
    out.sop_documents = list(dict.fromkeys([d.title for d in sops] + [m.source for m in master if m.source]
                                           + _matrix_source(req, out.dos_rule)))
    return out, res


def _matrix_source(req: InclusionRequest, dos_rule: str | None) -> list[str]:
    if not (dos_rule and req.ehr):
        return []
    path = most_specific_source(req, REQUEST_TYPES_FILE)
    return [path] if path else []


def retrieval_documents(rows: list[FhirRow] | list[BrowserRow],
                        master: list[MasterType] | None = None) -> list[RetrievalDocument]:
    """Included rows grouped by document type, instructions and dates: what to retrieve."""
    known = {m.document_type: m for m in master or []}
    grouped: dict[tuple[Any, ...], RetrievalDocument] = {}
    for row in rows:
        dates = (row.dos.from_ if row.dos else None, row.dos.to if row.dos else None, tuple(row.dos_list or []))
        item = known.get(row.document_type)
        doc = grouped.setdefault((row.document_type, row.special_instructions, dates), RetrievalDocument(
            document_type=row.document_type, special_instructions=row.special_instructions,
            subtypes=item.subtypes if item else [], instructions=item.instructions if item else None,
            category=item.category if item else "", exclude_keywords=item.exclude_keywords if item else [],
            dos_from=dates[0], dos_to=dates[1], dos_specific_dates=list(dates[2])))
        if isinstance(row, BrowserRow):
            _add(doc.tabs, row.tab_name)
        else:
            _add(doc.loinc_codes, row.loinc.code if row.loinc else None)
    return list(grouped.values())


def _add(items: list[str], value: str | None) -> None:
    if value and value not in items:
        items.append(value)


def _leave_out(item: MasterType) -> str | None:
    return f"Leave out titles with: {', '.join(item.exclude_keywords)}" if item.exclude_keywords else None


def _with_master(req: InclusionRequest, fhir: bool) -> tuple[InclusionRequest, list[MasterType]]:
    """Without a document or tab list, the SOP folder's document_types.json gives the names (for a browser EHR, the
    tabs); what it always excludes never reaches the model."""
    if not req.ehr or req.candidates or req.document_types:
        return req, []
    tabs = [] if fhir or req.tabs else load_master(req.ehr, req.facility_id, req.client, tabs=True)
    if tabs:
        shown = [m for m in tabs if not m.sop_excluded]
        listed = [Tab(name=m.document_type, description="; ".join(x for x in (m.description, m.instructions, _leave_out(m)) if x)
                      or None) for m in shown]
        return req.model_copy(update={"tabs": listed, "document_types": [m.document_type for m in shown]}), tabs
    master = [] if req.tabs else load_master(req.ehr, req.facility_id, req.client)
    if master:
        req = req.model_copy(update={"document_types": [m.document_type for m in master if not m.sop_excluded]})
    return req, master


def _name_master_tabs(out: InclusionResponse, master: list[MasterType]) -> None:
    """With a browser master a row is named after its tab, which is the document type the robot sees."""
    tabs = {m.document_type for m in master if m.is_tab}
    for row in [*out.inclusion, *out.exclusion]:
        if not isinstance(row, BrowserRow):
            continue
        if row.tab_name is None and row.document_type in tabs:
            row.tab_name = row.document_type
        elif row.tab_name in tabs:
            row.document_type = row.tab_name
    out.inclusion = _unique(out.inclusion)
    out.exclusion = _unique(out.exclusion)


def _unique(rows: list[Any]) -> list[Any]:
    """Rows once each: several rules can point at the same tab."""
    seen: dict[str, Any] = {}
    for row in rows:
        seen.setdefault(row.model_dump_json(exclude={"reason", "sop_reference"}), row)
    return list(seen.values())
