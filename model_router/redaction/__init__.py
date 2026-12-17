"""Everything PHI. Returns redacted text or raises RedactionError; never touches the network.

    redactor = Redactor(RedactionConfig())
    session = redactor.session(phi)          # one per call: one shared placeholder vault
    sent = session.redact(note)              # "[NAME_1] ... [PHONE_1]"
    session.counts, session.vault.found()
"""
from __future__ import annotations

import re
from collections import Counter

from model_router.common.config import RedactionConfig
from model_router.common.schemas import DetectedSpan, Detection, KnownPHI
from model_router.redaction import leak
from model_router.redaction.detectors.context import ContextDetector
from model_router.redaction.detectors.gazetteer import GazetteerDetector
from model_router.redaction.detectors.known import KnownDetector
from model_router.redaction.detectors.names_ner import NamesNerDetector, load_model
from model_router.redaction.detectors.phileas_det import PhileasDetector
from model_router.redaction.leak import RedactionError
from model_router.redaction.spans import Span, apply, merge, resolve
from model_router.redaction.vault import Vault

# one character in, one character out: offsets in the copy are offsets in the original
NORMALISE = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"}
                          | {c: "'" for c in "\u2018\u2019\u201b\u2032"} | {c: '"' for c in "\u201c\u201d"}
                          | {c: " " for c in "\u00a0\u2007\u202f\u2009"})
SESSION_PRIORITY = 90   # names found elsewhere in the same call: below D1, above D2

__all__ = ["Redactor", "RedactionSession", "RedactionError", "Vault"]


class Redactor:
    """Builds the detectors once; reuse it for every call."""

    def __init__(self, cfg: RedactionConfig | None = None) -> None:
        self.cfg = cfg or RedactionConfig()
        self.known = KnownDetector()
        self.detectors: list = [self.known, ContextDetector(self.cfg)]
        if self.cfg.use_phileas:
            self.detectors.append(PhileasDetector(self.cfg))
        self.detectors.append(GazetteerDetector(self.cfg.allowlist_path))
        if self.cfg.name_engine == "spacy_sm":
            self.detectors.append(NamesNerDetector(self.cfg.allowlist_path))

    def preload(self) -> None:
        """Load the spaCy model now instead of on the first call."""
        if self.cfg.name_engine == "spacy_sm":
            load_model()

    def session(self, phi: KnownPHI | None = None) -> "RedactionSession":
        return RedactionSession(self, phi)

    def spans(self, text: str, phi: KnownPHI | None) -> list[Span]:
        """Run every detector on the original text, resolve overlaps and merge neighbours."""
        return merge(resolve(self.raw_spans(text, phi)), text)

    def raw_spans(self, text: str, phi: KnownPHI | None) -> list[Span]:
        """Every detector's proposals on the original text, unresolved. Detectors see a copy with
        unified dashes, quotes and spaces; the mapping is one-to-one, so offsets stay valid."""
        text = text.translate(NORMALISE)
        found: list[Span] = []
        for detector in self.detectors:
            try:
                found += detector.detect(text, phi)
            except RedactionError:
                raise
            except Exception as e:   # name the detector and exception type only: never the text
                raise RedactionError(f"redaction failed in {detector.name} ({type(e).__name__})") from None
        return found

    def detect(self, text: str, phi: KnownPHI | None = None) -> Detection:
        """Local only: what would be removed from text, and the redacted result."""
        session = self.session(phi)
        redacted = session.redact(text)
        spans = session.last_spans
        return Detection(kinds=sorted(session.counts), counts=dict(session.counts),
                         spans=[DetectedSpan(start=s.start, end=s.end, kind=s.kind, source=s.source) for s in spans],
                         text=redacted)


class RedactionSession:
    """One call's redaction: all parts share one vault, so the same person keeps one placeholder."""

    def __init__(self, redactor: Redactor, phi: KnownPHI | None) -> None:
        self.redactor = redactor
        self.phi = phi
        self.vault = Vault(redactor.cfg.placeholder_format)
        self.counts: Counter[str] = Counter()
        self.last_spans: list[Span] = []
        self._raw: dict[str, list[Span]] = {}               # detector spans per text, filled by prime
        self._names: dict[str, tuple[str, re.Pattern[str]]] = {}   # name value to its key and pattern

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def prime(self, texts: list[str]) -> None:
        """Detect in every part first, so a name found in one part is removed from all of them
        ("Abhinav" found after "records for" in the question is also removed from the attachment)."""
        for text in texts:
            if text and text not in self._raw:
                self._raw[text] = self.redactor.raw_spans(text, self.phi)
        for text, raw in self._raw.items():
            for span in merge(resolve(raw), text):
                value = text[span.start:span.end].strip()
                if span.kind == "name" and span.source != "known" and len(value) >= 3 and value not in self._names:
                    self._names[value] = (span.key, re.compile(
                        r"(?<![A-Za-z])" + r"[\s,]+".join(map(re.escape, value.replace(",", " ").split()))
                        + r"(?![A-Za-z])", re.I))

    def _session_spans(self, text: str) -> list[Span]:
        return [Span(m.start(), m.end(), "name", key, SESSION_PRIORITY, "session")
                for key, pattern in self._names.values() for m in pattern.finditer(text)]

    def redact(self, text: str) -> str:
        if not text:
            return text
        raw = self._raw.get(text)
        if raw is None:
            raw = self.redactor.raw_spans(text, self.phi)
        spans = merge(resolve(raw + self._session_spans(text)), text)
        labels = {s: self.vault.placeholder(s.kind, s.key, text[s.start:s.end]) for s in spans}  # left to right
        out = apply(text, spans, lambda s: labels[s])
        if self.redactor.cfg.leak_check:
            leak.check(out, self.phi, self.redactor.known)
        self.counts.update(s.kind for s in spans)
        self.last_spans = spans
        return out

    def known_in(self, text: str) -> bool:
        """True if a known (D1) value appears in text. Used to warn about unredacted parts."""
        return bool(text) and bool(self.redactor.known.detect(text, self.phi))
