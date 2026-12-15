"""D2: labels, titles and fixed patterns (priority 80).

Labels match in any case; the captured name words must be capitalised. For labelled matches only
the value is replaced, so "DOB: 03/14/1980" becomes "DOB: [DOB_1]".
"""
from __future__ import annotations

import re

from model_router.common.config import RedactionConfig
from model_router.common.schemas import KnownPHI
from model_router.redaction.dates import dates_starting_near, find_dates
from model_router.redaction.detectors.base import PRIORITY, digits, name_key, norm_mrn
from model_router.redaction.detectors.gazetteer import allowlist, common_words
from model_router.redaction.spans import KINDS, Span

DOB_LABEL = re.compile(r"(?i:\b(?:DOB|D\.O\.B\.?|Date of Birth|Birth ?date|born(?: on)?))(?![A-Za-z])[:#\s-]*")
MRN_LABELS = [r"MRN", r"M\.R\.N\.?", r"Medical Record (?:No\.?|Number|#)", r"Patient ID", r"Member ID",
              r"Subscriber ID", r"UHID", r"IP No\.?", r"Reg(?:istration)? No\.?"]
NAME_LABELS = [r"Patient(?: Name)?", r"Pt\.?", r"Name", r"Member(?: Name)?", r"Guardian", r"Mother", r"Father",
               r"Spouse", r"NOK", r"Next of Kin", r"Emergency Contact"]
NAME_STOP = {"DOB", "MRN", "AGE", "SEX", "GENDER", "PHONE", "PH", "ID", "UHID", "DATE", "MALE", "FEMALE", "M", "F"}
NAME_EMPTY = {"unknown", "none", "n/a", "na"}
NAME_WORD = re.compile(r"[ \t]*(,?)[ \t]*([A-Z][A-Za-z'.-]*)")
TITLE = re.compile(r"(?<![A-Za-z])(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof|Shri|Smt|Kumari|MR|MRS|MS|MISS|MX|DR|PROF|SHRI|SMT"
                   r"|KUMARI)\.?[ \t]+([A-Z](?:\.|[A-Za-z'-]+))(?:[ \t]+([A-Z][A-Za-z'-]+))?(?![A-Za-z])")
PHONE = re.compile(r"(?<![\w+])(\+?\d{1,3}[\s.-]?)?(\(?\d{2,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{3,5}(?!\w)")
PHONE_LABEL = re.compile(r"(?i:\b(?:Phone|Ph|Tel|Telephone|Mobile|Mob|Cell|Contact(?: No)?))(?![A-Za-z])\.?"
                         r"[:#\s-]*(\+?\d[\d \t().-]*\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
AADHAAR = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")


def _labels(base: list[str], extra: list[str]) -> str:
    return "|".join(base + [re.escape(x) for x in extra])


class ContextDetector:
    name = "context"

    def __init__(self, cfg: RedactionConfig | None = None) -> None:
        self.cfg = cfg or RedactionConfig()
        self.prio = PRIORITY[self.name]
        self.mrn_label = re.compile(r"(?i:\b(?:" + _labels(MRN_LABELS, self.cfg.extra_mrn_labels) + r"))"
                                    r"(?![A-Za-z])[:#.\s-]*([A-Za-z0-9][A-Za-z0-9/-]{2,})")
        self.name_label = re.compile(r"(?i:\b(?:" + _labels(NAME_LABELS, self.cfg.extra_name_labels) + r"))"
                                     r"\s*[:-]")
        self.custom: list[tuple[str, re.Pattern[str]]] = []
        for kind, patterns in self.cfg.extra_patterns.items():
            if kind not in KINDS:
                raise ValueError(f"extra_patterns kind must be one of {KINDS}")
            self.custom += [(kind, re.compile(p)) for p in patterns]
        self.common = common_words()
        self.allow = allowlist(self.cfg.allowlist_path)

    def span(self, start: int, end: int, kind: str, key: str) -> Span:
        return Span(start, end, kind, key, self.prio, self.name)

    def detect(self, text: str, phi: KnownPHI | None = None) -> list[Span]:
        if not text:
            return []
        spans = self._dobs(text) + self._mrns(text)
        spans += [self.span(m.start(), m.end(), "ssn", "ssn:" + digits(m.group())) for m in SSN.finditer(text)]
        if self.cfg.redact_aadhaar:
            spans += [self.span(m.start(), m.end(), "id", "id:" + digits(m.group())) for m in AADHAAR.finditer(text)]
        spans += [self.span(m.start(), m.end(), "email", "email:" + m.group().lower()) for m in EMAIL.finditer(text)]
        spans += self._custom(text)
        if self.cfg.redact_labelled_names:
            spans += self._labelled_names(text)
        if self.cfg.redact_titled_names:
            spans += self._titled_names(text)
        spans += self._phones(text)
        if self.cfg.redact_all_dates:
            spans += [self.span(d.start, d.end, "date", "date:" + d.key) for d in find_dates(text)]
        return spans

    def _dobs(self, text: str) -> list[Span]:
        out = []
        for m in DOB_LABEL.finditer(text):
            d = dates_starting_near(text, m.end())
            if d:
                out.append(self.span(d.start, d.end, "dob", "dob:" + d.key))
        return out

    def _mrns(self, text: str) -> list[Span]:
        out = []
        for m in self.mrn_label.finditer(text):
            value = m.group(1).rstrip("/-")
            if any(c.isdigit() for c in value):
                out.append(self.span(m.start(1), m.start(1) + len(value), "mrn", "mrn:" + norm_mrn(value)))
        return out

    def _custom(self, text: str) -> list[Span]:
        out = []
        for kind, pattern in self.custom:
            for m in pattern.finditer(text):
                g = 1 if pattern.groups and m.group(1) is not None else 0
                if m.end(g) > m.start(g):
                    key = name_key(m.group(g)) if kind == "name" else f"{kind}:{m.group(g).lower()}"
                    out.append(self.span(m.start(g), m.end(g), kind, key))
        return out

    def _plain(self, word: str) -> bool:
        w = word.strip(".").lower()
        return w in self.common or w in self.allow

    def _labelled_names(self, text: str) -> list[Span]:
        out = []
        for m in self.name_label.finditer(text):
            pos, words, start, end = m.end(), [], None, None
            while len(words) < 4:
                w = NAME_WORD.match(text, pos)
                if not w or (words == [] and w.group(1)):
                    break
                word = w.group(2)
                if word.strip(".").upper() in NAME_STOP:
                    break
                start = w.start(2) if start is None else start
                end, pos = w.end(2), w.end(2)
                words.append(word)
            if not words or words[0].lower() in NAME_EMPTY or all(self._plain(x) for x in words):
                continue
            value = text[start:end].rstrip(".,") if len(words[-1].strip(".")) > 1 else text[start:end]
            out.append(self.span(start, start + len(value), "name", name_key(value)))
        return out

    def _titled_names(self, text: str) -> list[Span]:
        out = []
        for m in TITLE.finditer(text):
            first, second = m.group(1), m.group(2)
            if self._plain(first):
                continue
            end = m.end(2) if second and not self._plain(second) else m.end(1)
            value = text[m.start(1):end]
            out.append(self.span(m.start(1), end, "name", name_key(value)))
        return out

    def _phones(self, text: str) -> list[Span]:
        out = []
        for m in PHONE_LABEL.finditer(text):
            n = len(digits(m.group(1)))
            if 7 <= n <= 15:
                out.append(self.span(m.start(1), m.end(1), "phone", "phone:" + digits(m.group(1))[-10:]))
        for m in PHONE.finditer(text):
            value = m.group()
            n = len(digits(value))
            if not 10 <= n <= 13:
                continue
            if not self.cfg.phone_bare_digits and value.lstrip("+").isdigit():
                continue
            out.append(self.span(m.start(), m.end(), "phone", "phone:" + digits(value)[-10:]))
        return out
