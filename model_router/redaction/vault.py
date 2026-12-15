"""Placeholder vault: one per call, shared by every redacted part of the call.

Same key -> same placeholder, so a person is [NAME_1] in the note and in the attachment alike.
The vault holds real PHI: it is never logged, serialised or put in an exception message.
"""
from __future__ import annotations

import re
import threading

PLACEHOLDER_KIND = {"name": "NAME", "dob": "DOB", "phone": "PHONE", "mrn": "MRN", "email": "EMAIL",
                    "ssn": "SSN", "id": "ID", "date": "DATE"}


class Vault:
    def __init__(self, placeholder_format: str = "[{KIND}_{n}]") -> None:
        self._format = placeholder_format
        self._by_key: dict[str, str] = {}             # key -> placeholder
        self._original: dict[str, str] = {}           # placeholder -> first original seen
        self._kind: dict[str, str] = {}               # placeholder -> kind
        self._key: dict[str, str] = {}                # placeholder -> key
        self._numbers: dict[str, int] = {}            # kind -> last number used
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"Vault(placeholders={len(self._original)})"

    __str__ = __repr__

    def __len__(self) -> int:
        return len(self._original)

    def placeholder(self, kind: str, key: str, original: str) -> str:
        with self._lock:
            existing = self._by_key.get(key)
            if existing:
                return existing
            n = self._numbers.get(kind, 0) + 1
            self._numbers[kind] = n
            ph = self._format.format(KIND=PLACEHOLDER_KIND.get(kind, kind.upper()), n=n)
            self._by_key[key] = ph
            self._original[ph] = original
            self._kind[ph] = kind
            self._key[ph] = key
            return ph

    def restore(self, text: str) -> str:
        """Swap every placeholder in text back to the first original seen for its key."""
        if not text or not self._original:
            return text
        pattern = re.compile("|".join(re.escape(p) for p in sorted(self._original, key=len, reverse=True)))
        return pattern.sub(lambda m: self._original[m.group(0)], text)

    def found(self) -> dict[str, list[str]]:
        """Removed values by kind, e.g. {"name": ["Abhinav"], "phone": ["8105674887"]}. A DOB with one
        possible reading is given as YYYY-MM-DD."""
        out: dict[str, list[str]] = {}
        for ph, original in self._original.items():
            key = self._key[ph]
            if self._kind[ph] == "dob" and "," not in key:   # one possible date: give it as YYYY-MM-DD
                original = key.split(":", 1)[1]
            values = out.setdefault(self._kind[ph], [])
            if original not in values:
                values.append(original)
        return out

    def placeholders(self) -> list[str]:
        return list(self._original)
