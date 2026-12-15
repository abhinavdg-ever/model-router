"""Verification after replacement: no known value may survive in the redacted text."""
from __future__ import annotations

import re

from model_router.common.schemas import KnownPHI
from model_router.redaction.detectors.known import KnownDetector, compile_known

STRIP = re.compile(r"[\s().-]")


class RedactionError(RuntimeError):
    """Redaction failed, so nothing was sent. The message names kinds and detectors, never values."""

    def __init__(self, message: str, kinds: list[str] | None = None) -> None:
        super().__init__(message)
        self.kinds = sorted(set(kinds or []))


def check(redacted: str, phi: KnownPHI | None, d1: KnownDetector) -> None:
    """Raise RedactionError(kinds=[...]) if any known value is still in redacted."""
    if phi is None or phi.is_empty() or not redacted:
        return
    kinds = {s.kind for s in d1.detect(redacted, phi)}
    known = compile_known(phi.model_dump_json())
    squashed = STRIP.sub("", redacted).upper()
    if len(known.mrn_norm) >= 6 and known.mrn_norm in squashed:
        kinds.add("mrn")
    if len(known.phone_digits) >= 10 and known.phone_digits in squashed:
        kinds.add("phone")
    if kinds:
        raise RedactionError(f"leak check failed: known {', '.join(sorted(kinds))} still present after "
                             "redaction", kinds=sorted(kinds))
