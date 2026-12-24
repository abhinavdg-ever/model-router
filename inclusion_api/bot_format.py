"""Fill a bot_format.json template with one patient's answer: the JSON a retrieval bot takes.

A string that is exactly a placeholder is replaced by its value; inside a list, a list value is spread into it.
Every other value is copied as it is, so "ID": "" and "password": "" stay empty: credentials never come from here.

    {chase_id} {request_id} {first_name} {last_name} {dob} {mrn} {facility_id} {facility_name} {client}
    {dos_from} {dos_to}            the date range, in date_format; with separate dates only, the first and the last;
                                   "" when there are none
    {dos_dates}                    separate dates of service, in date_format
    {dos_rule}                     where the dates came from, when the request gave none
    {excluded}                     the document types or tabs left out (the SOP's and the model's)
    {tabs} {documents} {loinc} {subtypes} {exclude_keywords} {special_instructions}
                                   lists over the documents to retrieve; add :<category> for one group,
                                   e.g. {tabs:Reports} or {subtypes:Visit notes} (case does not matter)

The lists come from the SOP folder: tabs, categories, subtypes and exclude_keywords from document_types.json.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

PLACEHOLDER = re.compile(r"^\{([a-z_]+)(?::([^{}]+))?\}$")
LISTS = {"tabs", "documents", "loinc", "subtypes", "exclude_keywords", "special_instructions"}


class BotFormatError(ValueError):
    pass


def _date(value: str | None, fmt: str) -> str:
    if not value:
        return ""
    try:
        return date.fromisoformat(value).strftime(fmt)
    except ValueError:
        return value   # not an ISO date (e.g. typed freely): passed on as it is


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v for v in values if v))


def _listed(name: str, documents: list[Any], category: str | None) -> list[str]:
    docs = [d for d in documents if category is None or d.category.strip().lower() == category.strip().lower()]
    if name == "tabs":
        return _unique([t for d in docs for t in (d.tabs or [d.document_type])])
    if name == "documents":
        return _unique([d.document_type for d in docs])
    if name == "loinc":
        return _unique([c for d in docs for c in d.loinc_codes])
    if name == "subtypes":
        return _unique([s for d in docs for s in d.subtypes])
    if name == "exclude_keywords":
        return _unique([k for d in docs for k in d.exclude_keywords])
    return _unique([f"{(d.tabs or [d.document_type])[0]}: {d.special_instructions}" for d in docs if d.special_instructions])


def fill(template: Any, values: dict[str, Any], documents: list[Any], source: str) -> Any:
    """The template with every placeholder replaced. Raises BotFormatError naming an unknown placeholder."""
    def value(text: str) -> Any:
        found = PLACEHOLDER.match(text.strip())
        if not found:
            return text
        name, category = found.groups()
        if name in LISTS:
            return _listed(name, documents, category)
        if name in values and category is None:
            return values[name]
        raise BotFormatError(f"{source}: unknown placeholder {text}")

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            out: list[Any] = []
            for item in node:
                filled = walk(item)
                if isinstance(item, str) and isinstance(filled, list):
                    out.extend(filled)
                else:
                    out.append(filled)
            return out
        return value(node) if isinstance(node, str) else node

    return walk(template)


def payload(fmt: Any, source: str, *, req: Any, patient: Any, result: Any) -> dict[str, Any]:
    """One patient's bot JSON from the RoiRequest, its RoiPatient and its RoiPatientResult."""
    f = fmt.date_format
    project = req.project
    days = sorted(result.dos_specific_dates)
    start, end = (result.dos_from, result.dos_to) if result.dos_from or result.dos_to else (
        (days[0], days[-1]) if days else (None, None))
    values = {
        "chase_id": req.chase_id or "", "request_id": result.request_id,
        "first_name": patient.first_name.strip(), "last_name": patient.last_name.strip(),
        "dob": _date(patient.date_of_birth, f), "mrn": patient.patient_id or "",
        "facility_id": req.facility.facility_id if req.facility else "",
        "facility_name": (req.facility.facility_name or "") if req.facility else "",
        "client": (project.client_name or project.client_id or "") if project else "",
        "dos_from": _date(start, f), "dos_to": _date(end, f),
        "dos_dates": [_date(d, f) for d in result.dos_specific_dates],
        "dos_rule": result.dos_rule or "",
        "excluded": _unique([r.tab_name or r.document_type for r in result.exclusion]),
    }
    return fill(fmt.template, values, result.documents, source)
