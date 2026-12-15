"""Spans proposed by detectors: pick winners, merge neighbours, replace."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

KINDS = ("name", "dob", "phone", "mrn", "email", "ssn", "id", "date")
WIDEN_MIN_PRIORITY = 50   # name-list (D5) evidence or stronger; spaCy alone never widens a name
MERGE_GAP = re.compile(r"^[\s,]*([A-Z]\.?[\s,]*)?$")


@dataclass(frozen=True)
class Span:
    start: int
    end: int            # exclusive
    kind: str           # name | dob | phone | mrn | email | ssn | id
    key: str            # vault key: "name:p0", "dob:1980-03-14", "phone:8105674887", "mrn:48213"
    priority: int       # D1=100, D2=80, D3=60, D5=50, D4=40
    source: str         # detector name, for counts and debugging only

    def overlaps(self, other: "Span") -> bool:
        return self.start < other.end and other.start < self.end


def resolve(spans: Iterable[Span]) -> list[Span]:
    """Highest priority wins, then the longer span, then the earlier one. Overlaps are dropped,
    except that a lower-priority name (D5 or stronger) overlapping one accepted name widens it."""
    ordered = sorted(spans, key=lambda s: (-s.priority, -(s.end - s.start), s.start))
    accepted: list[Span] = []
    for span in ordered:
        if span.end <= span.start:
            continue
        hits = [i for i, a in enumerate(accepted) if span.overlaps(a)]
        if not hits:
            accepted.append(span)
        elif span.kind == "name" and span.priority >= WIDEN_MIN_PRIORITY and len(hits) == 1 \
                and accepted[hits[0]].kind == "name":
            # a wider name ("Abhinav Kumar") over a known part ("Abhinav"): widen the winner, keep its key,
            # so no part of the name is left behind
            a = accepted[hits[0]]
            wide = replace(a, start=min(a.start, span.start), end=max(a.end, span.end))
            if not any(wide.overlaps(o) for i, o in enumerate(accepted) if i != hits[0]):
                accepted[hits[0]] = wide
    return sorted(accepted, key=lambda s: s.start)


def merge(spans: list[Span], text: str) -> list[Span]:
    """Join neighbours of the same kind and key across a gap of spaces, commas or an initial:
    "Gonzalez, Maria" or "Maria J. Gonzalez" found as parts becomes one span."""
    out: list[Span] = []
    for span in sorted(spans, key=lambda s: s.start):
        prev = out[-1] if out else None
        if (prev and prev.kind == span.kind and prev.key == span.key
                and MERGE_GAP.match(text[prev.end:span.start])):
            out[-1] = replace(prev, end=span.end, priority=max(prev.priority, span.priority))
        else:
            out.append(span)
    return out


def apply(text: str, spans: list[Span], label: Callable[[Span], str]) -> str:
    """Replace each span with label(span), right to left so offsets stay valid."""
    out = text
    for span in sorted(spans, key=lambda s: s.start, reverse=True):
        out = out[:span.start] + label(span) + out[span.end:]
    return out
