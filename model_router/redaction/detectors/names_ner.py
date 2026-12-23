"""D4: PERSON entities from spaCy en_core_web_sm (priority 40). Runs locally."""
from __future__ import annotations

import re
import threading
from typing import Any

from model_router.common.schemas import KnownPHI
from model_router.redaction.detectors.base import PRIORITY, name_key
from model_router.redaction.detectors.gazetteer import allowlist, common_words, first_names, last_names
from model_router.redaction.spans import Span

MODEL = "en_core_web_sm"
# tok2vec is excluded too: in en_core_web_sm the ner component has its own embedding layer and the
# shared tok2vec only feeds the tagger and parser. Same entities, about three times faster.
EXCLUDE = ["tok2vec", "parser", "lemmatizer", "attribute_ruler", "tagger", "senter"]
CHUNK = 100_000
LEADING_TITLE = re.compile(r"^(?:(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof|Shri|Smt|Kumari)\.?\s+|(?:Patient|Pt|Member|Mother|"
                           r"Father|Daughter|Son|Wife|Husband|Spouse|Brother|Sister|Guardian|Nurse|Doctor)\b"
                           r"[\s:,-]+)+", re.I)
TRAILING = re.compile(r"(?:'s|’s|[\s.,;:'’])+$")

_nlp: Any = None
_lock = threading.Lock()


class NerUnavailable(RuntimeError):
    """The spaCy model could not be loaded."""


def load_model() -> Any:
    """Load en_core_web_sm once per process. Raises NerUnavailable (no text in the message)."""
    global _nlp
    if _nlp is not None:
        return _nlp
    with _lock:
        if _nlp is None:
            try:
                import spacy
                _nlp = spacy.load(MODEL, exclude=EXCLUDE)
            except Exception as e:
                raise NerUnavailable(f"spaCy model {MODEL} could not be loaded ({type(e).__name__}); "
                                     f"run: python -m spacy download {MODEL}") from None
    return _nlp


def chunks(text: str, size: int = CHUNK) -> list[tuple[int, str]]:
    """Split on paragraph boundaries into pieces of at most ~size characters, with offsets."""
    if len(text) <= size:
        return [(0, text)]
    out, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = text.rfind("\n\n", start, end)
            cut = cut if cut > start else text.rfind("\n", start, end)
            end = cut + 1 if cut > start else end
        out.append((start, text[start:end]))
        start = end
    return out


class NamesNerDetector:
    name = "names_ner"

    def __init__(self, allowlist_path: str | None = None) -> None:
        self.allow = allowlist(allowlist_path)
        self.common = common_words()
        self.names = first_names() | last_names()

    def detect(self, text: str, phi: KnownPHI | None = None) -> list[Span]:
        if not text or not text.strip():
            return []
        nlp = load_model()
        spans = []
        for offset, piece in chunks(text):
            for ent in nlp(piece).ents:
                if ent.label_ != "PERSON":
                    continue
                span = self._clean(piece, ent.start_char, ent.end_char)
                if span and self._keep(piece[span[0]:span[1]], whole=piece.strip() == piece[span[0]:span[1]]):
                    s, e = span[0] + offset, span[1] + offset
                    spans.append(Span(s, e, "name", name_key(text[s:e]), PRIORITY[self.name], self.name))
        return spans

    @staticmethod
    def _clean(text: str, start: int, end: int) -> tuple[int, int] | None:
        value = text[start:end]
        lead = LEADING_TITLE.match(value)
        if lead:
            start += lead.end()
        trail = TRAILING.search(text[start:end])
        if trail:
            end = start + trail.start()
        return (start, end) if end > start else None

    def _keep(self, value: str, whole: bool = False) -> bool:
        tokens = value.replace(",", " ").split()
        if whole and len(tokens) == 1 and tokens[0].lower() not in self.names:
            return False   # spaCy calls a lone capitalised word a person: "Summarise" on its own
        if not tokens or any(c.isdigit() for c in value):
            return False
        if len(tokens) == 1 and (len(tokens[0]) < 3 or tokens[0].strip(".'’").lower() in self.common):
            return False   # a single common word such as Email or Plan is not a name on spaCy's word alone
        if value.isupper() and len(value.replace(" ", "")) <= 4:
            return False
        if " ".join(t.strip(".'’").lower() for t in tokens) in self.allow:
            return False   # an allowed phrase such as Quick View, whose words alone may be names
        return not all(t.strip(".'’").lower() in self.allow for t in tokens)
