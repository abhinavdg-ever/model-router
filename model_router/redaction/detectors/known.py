"""D1: identifiers the caller already knows from the request details (priority 100)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from itertools import permutations

from model_router.common.schemas import KnownPHI
from model_router.redaction.dates import find_dates
from model_router.redaction.detectors.base import PRIORITY, digits, norm_mrn
from model_router.redaction.detectors.gazetteer import common_words
from model_router.redaction.spans import Span

HONORIFICS = {"mr", "mrs", "ms", "miss", "mx", "dr", "prof", "jr", "sr", "ii", "iii", "iv", "shri", "smt"}
NAME_SEP = r"[\s,]+(?:[A-Z]\.?[\s,]+)?"   # spaces or commas, then an optional middle initial
MAX_PARTS = 4                             # four parts give 64 orderings, plenty for one person


@dataclass(frozen=True)
class KnownPatterns:
    names: tuple[tuple[str, re.Pattern[str]], ...]      # one key and pattern per person
    dob: object | None
    phone: tuple[str, re.Pattern[str]] | None
    mrn: tuple[str, re.Pattern[str]] | None
    email: tuple[str, re.Pattern[str]] | None
    other: tuple[tuple[str, re.Pattern[str]], ...]
    phone_digits: str
    mrn_norm: str


def name_parts(*values: str | None) -> list[str]:
    parts: list[str] = []
    for value in values:
        for token in re.split(r"[\s,]+", value or ""):
            token = token.strip(".")
            if len(re.sub(r"[^A-Za-z]", "", token)) < 2 or token.lower() in HONORIFICS:
                continue
            if token.lower() not in (p.lower() for p in parts):
                parts.append(token)
    return parts[:MAX_PARTS]


def _part_regex(part: str, common: frozenset[str]) -> str:
    if part.lower() in common:   # common words such as Will or Hope count only in Title or UPPER case
        return f"(?:{re.escape(part.capitalize())}|{re.escape(part.upper())})"
    return f"(?i:{re.escape(part)})"


def _person_regex(parts: list[str], common: frozenset[str]) -> re.Pattern[str] | None:
    if not parts:
        return None
    pieces = [_part_regex(p, common) for p in parts]
    alternatives = []
    for size in range(len(pieces), 1, -1):
        alternatives += [NAME_SEP.join(combo) for combo in permutations(pieces, size)]
    # an initial for one part before another part, as in A. Kumar
    alternatives += [f"{re.escape(a[0].upper())}\\.?[\\s]+{pb}" for a in parts for b, pb in zip(parts, pieces)
                     if a is not b]
    alternatives += pieces
    return re.compile(r"(?<![A-Za-z])(?:" + "|".join(alternatives) + r")(?![A-Za-z])")


@lru_cache(maxsize=128)
def compile_known(phi_json: str) -> KnownPatterns:
    phi = KnownPHI.model_validate_json(phi_json)
    common = common_words()
    names = []
    people = [name_parts(phi.first_name, phi.given_name, phi.last_name)]
    people += [name_parts(n) for n in phi.other_names]
    for i, parts in enumerate(people):
        pattern = _person_regex(parts, common)
        if pattern:
            names.append((f"name:p{i}", pattern))

    phone = None
    phone_digits = digits(phi.phone or "")[-10:]
    if len(phone_digits) >= 7:
        body = r"[\s().-]*".join(phone_digits)
        phone = (f"phone:{phone_digits}", re.compile(
            r"(?<![A-Za-z0-9])(?:(?:\+?\d{1,3}|0)[\s.-]*)?\(?" + body + r"(?![A-Za-z0-9])"))

    mrn = None
    mrn_norm = norm_mrn(phi.mrn or "")
    if mrn_norm:
        body = r"[\s-]?".join(re.escape(c) for c in mrn_norm)
        mrn = (f"mrn:{mrn_norm}", re.compile(r"(?i)(?<![A-Za-z0-9])(?:0+[\s-]?)?" + body + r"(?![A-Za-z0-9])"))

    email = None
    if phi.email and phi.email.strip():
        e = phi.email.strip()
        email = (f"email:{e.lower()}", re.compile(r"(?i)(?<![\w.+-])" + re.escape(e) + r"(?![\w-]|\.\w)"))

    other = tuple((f"id:{v.strip().lower()}", re.compile(r"(?i)(?<!\w)" + re.escape(v.strip()) + r"(?!\w)"))
                  for v in phi.other if v and v.strip())
    return KnownPatterns(tuple(names), phi.dob, phone, mrn, email, other, phone_digits, mrn_norm)


class KnownDetector:
    name = "known"

    def detect(self, text: str, phi: KnownPHI | None) -> list[Span]:
        if phi is None or phi.is_empty() or not text:
            return []
        known = compile_known(phi.model_dump_json())
        prio = PRIORITY[self.name]
        spans: list[Span] = []

        def add(kind: str, key: str, pattern: re.Pattern[str]) -> None:
            spans.extend(Span(m.start(), m.end(), kind, key, prio, self.name)
                         for m in pattern.finditer(text) if m.end() > m.start())

        for key, pattern in known.names:
            add("name", key, pattern)
        if known.dob:
            spans += [Span(d.start, d.end, "dob", f"dob:{known.dob.isoformat()}", prio, self.name)
                      for d in find_dates(text) if known.dob in d.candidates]
        for kind, item in (("phone", known.phone), ("mrn", known.mrn), ("email", known.email)):
            if item:
                add(kind, *item)
        for key, pattern in known.other:
            add("id", key, pattern)
        return spans
