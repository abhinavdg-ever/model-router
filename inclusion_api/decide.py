"""Build the request for the model and turn its answer into lists of the caller's document ids.

Candidates are sent as D1, D2, ... so the caller's ids (which may embed MRNs or encounter numbers)
never reach the model; the labels are mapped back here. The patient's name and DOB are used to redact
exactly; the model sees the name's placeholder and the age, never the DOB.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from model_router import KnownPHI, LLMResult, ModelRouter

from inclusion_api.schemas import Candidate, Decision, InclusionRequest, InclusionResponse, Rule, RuleOut

SYSTEM = """You decide which medical-record documents to retrieve for a request.

Inputs: the patient (a placeholder and an age), the service note (what the requester asks for), the SOPs
in <documents> (the rules), and possibly a list of documents on hand, each labelled D1, D2, ...

- Apply the SOPs as written. Do not add rules of your own. Where the SOPs and the service note disagree,
  follow the SOPs and add a needs_review question.
- Use the age for any age rule in the SOPs. Where an SOP needs an age on a date other than today, work it
  out from the age, or add a needs_review question when it is borderline.
- inclusion: each kind of document to retrieve, with the date range that applies (from the service note's
  dates of service or the SOP), the reason, and the SOP section it rests on.
- exclusion: each kind of document the SOPs or the note say not to retrieve, or that falls outside the
  date range, with the reason and SOP section.
- When documents are listed, put every label in exactly one rule's candidates. A document that no rule
  covers is left out of both lists. Never invent labels.
- needs_review: short questions for points the SOPs leave open. Empty when everything is settled.
- Placeholders such as [NAME_1] stand for removed patient details. Keep them as they are.
- Dates as YYYY-MM-DD."""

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
    for key in ("firstname", "first_name", "givenname", "given_name", "lastname", "last_name", "dob", "name"):
        details.pop(key, None)
    known = KnownPHI.from_request(details, field_map)
    born = KnownPHI.from_request({"dob": req.dob}).dob
    if born is None:
        raise PatientError("dob: use YYYY-MM-DD or MM/DD/YYYY")
    if born > date.today():
        raise PatientError("dob: in the future")
    return known.model_copy(update={**name_parts(req.patient_name), "dob": born})


def age_text(born: date, today: date | None = None) -> str:
    today = today or date.today()
    age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return "90 or older" if age >= 90 else str(age)


def user_turn(req: InclusionRequest, phi: KnownPHI) -> str:
    lines = [f"Patient: {req.patient_name.strip()}, age {age_text(phi.dob)} as of {date.today().isoformat()}",
             "", "Service note:", req.service_note.strip()]
    if req.candidates:
        lines += ["", "Documents on hand:"]
        for i, c in enumerate(req.candidates, 1):
            parts = [f"D{i}", c.title]
            if c.date:
                parts.append(c.date)
            if c.description:
                parts.append(c.description)
            lines.append(" | ".join(parts))
    else:
        lines += ["", "No documents are listed: give document types only, with empty candidates."]
    return "\n".join(lines)


def _rule(rule: Rule, ids: dict[str, str], drop: set[str]) -> RuleOut:
    labels = [x.strip().upper() for x in rule.candidates]
    return RuleOut(document_type=rule.document_type, date_from=rule.date_from, date_to=rule.date_to,
                   reason=rule.reason, sop_reference=rule.sop_reference,
                   candidate_ids=list(dict.fromkeys(ids[x] for x in labels if x in ids and ids[x] not in drop)))


def to_response(res: LLMResult[Decision], candidates: list[Candidate], model: str,
                request_id: str) -> InclusionResponse:
    out = InclusionResponse(request_id=request_id, ok=res.ok, model=res.model or model, usage=res.usage,
                            cost=res.cost, redaction=res.redaction.counts, error=res.error)
    if not res.ok or res.parsed is None:
        return out
    ids = {f"D{i}": c.id for i, c in enumerate(candidates, 1)}
    decision = res.parsed

    def covered(rules: list[Rule]) -> set[str]:
        return {ids[x.strip().upper()] for r in rules for x in r.candidates if x.strip().upper() in ids}

    included, excluded = covered(decision.inclusion), covered(decision.exclusion)
    conflicts = included & excluded
    out.inclusion = [_rule(r, ids, conflicts) for r in decision.inclusion]
    out.exclusion = [_rule(r, ids, conflicts) for r in decision.exclusion]
    out.needs_review = decision.needs_review
    out.conflicting_ids = [c.id for c in candidates if c.id in conflicts]
    out.unassigned_ids = [c.id for c in candidates if c.id not in included | excluded]
    return out


def decide(router: ModelRouter, req: InclusionRequest, default_model: str,
           request_id: str) -> tuple[InclusionResponse, LLMResult[Decision]]:
    phi = patient_phi(req, router.config.redaction.request_field_map)
    model = req.model or default_model
    res = router.run(model, SYSTEM, user_turn(req, phi), documents=req.sops, response_model=Decision, phi=phi,
                     restore_phi=req.restore_phi, max_tokens=4096)
    return to_response(res, req.candidates, model, request_id), res
