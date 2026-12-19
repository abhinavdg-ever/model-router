"""D5: names from first/last-name lists, only with evidence in context (priority 50).

A listed word becomes a name only next to another candidate, after a context word ("records
for", "son of", "named"), or within 40 characters of other PHI on the same line.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from model_router.common.schemas import KnownPHI
from model_router.redaction.detectors.base import PRIORITY, name_key
from model_router.redaction.spans import Span

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")
GAP = re.compile(r"^[ \t]*,?[ \t]*$")
CONTEXT_BEFORE = re.compile(
    r"(?i)(?:\b(?:for|of|patient|member|called|named))[ \t:,-]*$")
# a stand-in for "other PHI nearby": phones, emails, IDs with digits, labelled values
PHI_NEAR = re.compile(r"\+?\d[\d\s().-]{6,}\d|[\w.+-]+@[\w-]+\.[\w.-]+|\b(?i:dob|mrn|uhid|ssn)\b")
NEAR = 40
# the word after a found first name: "Jane Roe", "Jane O'Neil-Diaz", "JANE ROE"
NEXT_WORD = re.compile(r"[ \t]+([A-Z][A-Za-z'-]+)(?=[^A-Za-z]|$)")
# what may follow a common word for it still to read as a surname: end of a phrase
PHRASE_END = re.compile(r"^(?:[ \t]*(?:[,;:.)\]]|$|\n)|[ \t]+(?i:dob|mrn|ph|phone|age|ssn)\b)")


def _load(name: str) -> frozenset[str]:
    path = DATA_DIR / name
    return frozenset(line.strip().lower() for line in path.read_text(encoding="utf-8").splitlines()
                     if line.strip() and not line.startswith("#"))


@lru_cache(maxsize=1)
def first_names() -> frozenset[str]:
    return _load("first_names.txt")


@lru_cache(maxsize=1)
def last_names() -> frozenset[str]:
    return _load("last_names.txt")


@lru_cache(maxsize=1)
def common_words() -> frozenset[str]:
    return _load("common_words.txt")


@lru_cache(maxsize=8)
def allowlist(extra_path: str | None = None) -> frozenset[str]:
    words = set(_load("allowlist.txt"))
    if extra_path:
        words |= {line.strip().lower() for line in Path(extra_path).read_text(encoding="utf-8").splitlines()
                  if line.strip() and not line.startswith("#")}
    return frozenset(words)


class GazetteerDetector:
    name = "gazetteer"

    def __init__(self, allowlist_path: str | None = None) -> None:
        self.first = first_names()
        self.names = self.first | last_names()
        self.common = common_words()
        self.allow = allowlist(allowlist_path)
        self.skip = self.common | self.allow

    def _candidate(self, word: str) -> bool:
        if len(word) < 2 or not (word.istitle() or word.isupper()):
            return False
        w = word.lower()
        return w in self.names and w not in self.skip

    def detect(self, text: str, phi: KnownPHI | None = None) -> list[Span]:
        if not text:
            return []
        words = [m for m in WORD.finditer(text) if self._candidate(m.group())]
        if not words:
            return []
        groups: list[list[re.Match[str]]] = []
        for m in words:   # adjacent candidates, as in Suresh Rao or RAO, SURESH, form one group
            if groups and GAP.match(text[groups[-1][-1].end():m.start()]):
                groups[-1].append(m)
            else:
                groups.append([m])
        near = self._phi_positions(text)
        spans = []
        for g in groups:
            start, end = g[0].start(), g[-1].end()
            if len(g) > 1 or self._has_context(text, start) or self._near_phi(text, start, end, near):
                end = self._surname_end(text, g[-1].group(), end)
                value = text[start:end]
                spans.append(Span(start, end, "name", name_key(value), PRIORITY[self.name], self.name))
        return spans

    def _surname_end(self, text: str, last: str, end: int) -> int:
        """A capitalised word right after a first name is taken as the surname even when it is
        not on the surname list. A common English word counts only where a phrase ends after it,
        so "Jane Roe, DOB" and "Records for Jane Fox." widen but "Mary Presented with" does not."""
        if last.lower() not in self.first:
            return end
        m = NEXT_WORD.match(text, end)
        if not m:
            return end
        word = m.group(1).lower()
        if word in self.allow:
            return end
        if word in self.common and word not in self.names and not PHRASE_END.match(text[m.end():]):
            return end
        return m.end()

    @staticmethod
    def _has_context(text: str, start: int) -> bool:
        line_start = text.rfind("\n", 0, start) + 1
        return bool(CONTEXT_BEFORE.search(text[max(line_start, start - 40):start]))

    @staticmethod
    def _phi_positions(text: str) -> list[tuple[int, int]]:
        return [(m.start(), m.end()) for m in PHI_NEAR.finditer(text)]   # service dates are not PHI here

    @staticmethod
    def _near_phi(text: str, start: int, end: int, near: list[tuple[int, int]]) -> bool:
        for s, e in near:
            if e < start - NEAR or s > end + NEAR:
                continue
            lo, hi = (e, start) if e <= start else (end, s)
            if "\n" not in text[lo:hi]:
                return True
        return False
