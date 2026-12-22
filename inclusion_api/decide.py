"""Build the request for the model and turn its answer into lists of the caller's document ids.

Candidates are sent as D1, D2, ... so the caller's ids (which may embed MRNs or encounter numbers)
never reach the model; the labels are mapped back here. Browser tabs are labelled T1, T2, ... The patient's name and DOB are used to redact
exactly; the model sees the name's placeholder and the age, never the DOB.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, get_args

from model_router import KnownPHI, LLMResult, ModelRouter

from inclusion_api.schemas import BrowserRow, Decision, Dos, FhirDecision, FhirRow, InclusionRequest, \
    InclusionResponse, Loinc, LoincOut, Redaction, RequestType, Rule, Summary, Tab

SYSTEM = """You decide which medical-record documents to retrieve for a request.

Inputs: the patient (a placeholder and an age, when known), the service note (what the requester asks for), the SOPs
in <documents> (the rules), and possibly a labelled list of documents on hand or of browser tabs.

- Apply the SOPs as written. Do not add rules of your own. Where the SOPs and the service note disagree,
  follow the SOPs and add a needs_review question.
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
  the SOPs set for this request type, counted back from today (dos_source sop). When there is none of
  these, leave the dates empty, set dos_source none and add a needs_review question. Never assume a period.
- Give one rule for every kind of document the SOPs name, also when nothing listed matches it: then its
  candidates are empty.
- When "Document types allowed" is given (P1, P2, ...), give each of them one rule, include or
  exclude, with the label in type_label. Match by meaning; the SOPs' wording will differ, and a
  narrower or broader name for the same kind of document fits. Only when the SOPs name a kind of document that
  no label fits, add a rule with type_label null. Without that list, type_label is null everywhere.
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


def _type_names(req: InclusionRequest) -> list[str]:
    """The names the model may use. A browser request has no files, so its candidates are names too."""
    if req.request_type == "browser" and req.candidates:
        return list(dict.fromkeys(c.title for c in req.candidates))
    return req.document_types


def _request_lines(req: InclusionRequest, period: tuple[str, str] | None) -> list[str]:
    lines = [f"Today: {date.today().isoformat()}", f"Request type: {req.request_type}"]
    if names := _type_names(req):
        lines += ["Document types allowed:", *(f"P{i} | {t}" for i, t in enumerate(names, 1))]
    if period:
        lines.append(f"If the service note above gives no dates of service, the DOS is dos_from {period[0]}, "
                     f"dos_to {period[1]}, dos_source request_type. If it gives dates, ignore this line.")
    return lines


def user_turn(req: InclusionRequest, phi: KnownPHI, period: tuple[str, str] | None = None) -> str:
    patient = [req.patient_name.strip()] if req.patient_name else []
    if phi.dob:
        patient.append(f"age {age_text(phi.dob)} as of {date.today().isoformat()}")
    return "\n".join([f"Patient: {', '.join(patient) or 'not given'}", "", "Service note:", req.service_note.strip(),
                      "", *_request_lines(req, period), "", *_listing(req)])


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


def _given_text(req: InclusionRequest) -> str:
    return "\n".join([req.service_note, *(d.content for d in req.sops),
                      *(f"{c.title} {c.description or ''}" for c in req.candidates)])


def _dos(start: str | None, end: str | None, dates: list[str]) -> dict[str, Any]:
    """The dos / dos_list pair: a range or separate dates, never both."""
    if start or end:
        return {"dos": Dos(from_=start, to=end)}
    return {"dos_list": dates} if dates else {}


def _sent_text(res: LLMResult[Any]) -> str:
    turns = [m["content"] for m in res.redaction.sent if m.get("role") == "user"]
    return turns[-1] if turns else ""


def to_response(res: LLMResult[Any], req: InclusionRequest, model: str, request_id: str,
                period: tuple[str, str] | None = None) -> InclusionResponse:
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

    by_file = fhir and bool(req.candidates)   # rows are then named after the candidates, not the document types
    titles = {c.id: c.title for c in req.candidates}
    allowed = [] if by_file else _type_names(req)
    by_label = {f"P{i}": t for i, t in enumerate(allowed, 1)}
    by_name = {" ".join(t.lower().split()): t for t in allowed}

    def listed_type(rule: Rule) -> str | None:
        """The caller's name for this rule's type; None when document_types is given and does not have it."""
        if not allowed:
            return rule.document_type
        return (by_label.get((rule.type_label or "").strip().upper())
                or by_name.get(" ".join(rule.document_type.lower().split())))

    includes = [r for r in decision.rules if r.decision == "include" and listed_type(r) is not None]
    excludes = [r for r in decision.rules if r.decision == "exclude" and listed_type(r) is not None]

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
                      **(_dos(rule.dos_from, rule.dos_to, rule.dos_dates) or fallback)}
            if not fhir:
                found += [BrowserRow(**common, document_type=listed_type(rule), tab_name=tab) for tab in items or [None]]
                continue
            files: dict[str, list[str]] = {} if by_file else {listed_type(rule): []}
            for item in items:
                files.setdefault(titles[item], []).append(item)
            found += [FhirRow(**common, document_type=name, loinc=code, files=group)
                      for name, group in files.items() for code in _loinc(rule.loinc_codes, given) or [None]]
        return found

    included, excluded = covered(includes), covered(excludes)
    both = set(included) & set(excluded)
    # a document in both lists needs a person; a tab in both holds something to retrieve, so it is opened
    out.inclusion = rows(includes, both if fhir else set())
    out.exclusion = rows(excludes, both)
    out.summary = Summary(included=list(dict.fromkeys(r.document_type for r in out.inclusion)),
                          excluded=list(dict.fromkeys(
                              # every name the caller listed is accounted for, also one without a document or tab
                              [listed_type(r) for r in excludes] if allowed else
                              [r.document_type for r in out.exclusion])))
    out.needs_review = decision.needs_review
    names = list(dict.fromkeys(ids.values()))
    out.unassigned_ids = [x for x in names if x not in included and x not in excluded]
    judged = {listed_type(r) for r in [*includes, *excludes]}
    out.unassigned_ids += [t for t in dict.fromkeys(allowed) if t not in judged and t not in clashing]
    out.conflicting_ids = ([x for x in names if x in both] if fhir else []) + clashing
    return out


def decide(router: ModelRouter, req: InclusionRequest, default_model: str, request_id: str,
           lookback: dict[str, int] | None = None) -> tuple[InclusionResponse, LLMResult[Any]]:
    phi = patient_phi(req, router.config.redaction.request_field_map)
    model = req.model or default_model
    fhir = req.request_type == "fhir"
    period = lookback_range((lookback or {}).get(req.request_type))
    res = router.run(model, SYSTEM + (FHIR if fhir else BROWSER), user_turn(req, phi, period), documents=req.sops,
                     response_model=FhirDecision if fhir else Decision, phi=phi, restore_phi=req.restore_phi,
                     max_tokens=4096)
    return to_response(res, req, model, request_id, period), res
