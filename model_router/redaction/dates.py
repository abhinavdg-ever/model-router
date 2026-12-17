"""Find dates in text and every calendar date each one could mean.

03/04/1980 is ambiguous, so it yields both 3 April and 4 March. Two-digit years yield 19xx and
20xx. Dates without a year ("May 3") are not dates here: a DOB always has a year.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))
_ORD = r"(?:st|nd|rd|th)?"
_YEAR = r"(\d{4}|\d{2})"

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # year first, with dashes, slashes or dots
    ("ymd", re.compile(r"(?<![\d/.-])(\d{4})([/.-])(\d{1,2})\2(\d{1,2})(?!\d|[/.-]\d)")),
    # day and month in either order, two- or four-digit year
    ("dmy_or_mdy", re.compile(r"(?<![\d/.-])(\d{1,2})([/.-])(\d{1,2})\2" + _YEAR + r"(?!\d|[/.-]\d)")),
    # day, month name, year; ordinals and "of" allowed
    ("d_mon_y", re.compile(r"(?i)(?<![\w])(\d{1,2})" + _ORD + r"(?:[\s-]+of)?[\s-]+(" + _MON + r")\.?,?[\s-]+"
                           + _YEAR + r"(?![\w])")),
    # month name, day, year
    ("mon_d_y", re.compile(r"(?i)(?<![\w])(" + _MON + r")\.?[\s-]+(\d{1,2})" + _ORD + r",?[\s-]+"
                           + _YEAR + r"(?![\w])")),
    # eight digits, year first
    ("compact", re.compile(r"(?<![\w])(19\d{2}|20\d{2})(\d{2})(\d{2})(?![\w])")),
]


@dataclass(frozen=True)
class DateMatch:
    start: int
    end: int
    candidates: frozenset[date]

    @property
    def key(self) -> str:
        return ",".join(sorted(d.isoformat() for d in self.candidates))


def _years(text: str) -> list[int]:
    y = int(text)
    return [y] if len(text) == 4 else [1900 + y, 2000 + y]


def _make(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _candidates(kind: str, m: re.Match[str]) -> set[date]:
    out: list[date | None] = []
    if kind == "ymd":
        out.append(_make(int(m.group(1)), int(m.group(3)), int(m.group(4))))
    elif kind == "dmy_or_mdy":
        a, b = int(m.group(1)), int(m.group(3))
        for y in _years(m.group(4)):
            out += [_make(y, b, a), _make(y, a, b)]
    elif kind == "d_mon_y":
        month = MONTHS[m.group(2).lower()]
        out += [_make(y, month, int(m.group(1))) for y in _years(m.group(3))]
    elif kind == "mon_d_y":
        month = MONTHS[m.group(1).lower()]
        out += [_make(y, month, int(m.group(2))) for y in _years(m.group(3))]
    elif kind == "compact":
        out.append(_make(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    return {d for d in out if d is not None}


def find_dates(text: str) -> list[DateMatch]:
    """Every date in text, with the dates it could mean. Overlaps keep the longest match."""
    found: list[DateMatch] = []
    for kind, pattern in PATTERNS:
        for m in pattern.finditer(text):
            dates = _candidates(kind, m)
            if dates:
                found.append(DateMatch(m.start(), m.end(), frozenset(dates)))
    found.sort(key=lambda d: (-(d.end - d.start), d.start))
    kept: list[DateMatch] = []
    for d in found:
        if all(d.end <= k.start or d.start >= k.end for k in kept):
            kept.append(d)
    return sorted(kept, key=lambda d: d.start)


def dates_starting_near(text: str, pos: int, within: int = 3) -> DateMatch | None:
    """The first date that starts at most `within` characters after pos."""
    window = text[pos:pos + within + 40]
    for d in find_dates(window):
        if d.start <= within:
            return DateMatch(pos + d.start, pos + d.end, d.candidates)
    return None
