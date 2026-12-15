"""What every detector looks like. Detectors propose spans on the original text; they never
change text and never see each other's output."""
from __future__ import annotations

from typing import Protocol

from model_router.common.schemas import KnownPHI
from model_router.redaction.spans import Span

PRIORITY = {"known": 100, "context": 80, "phileas": 60, "gazetteer": 50, "names_ner": 40}


class Detector(Protocol):
    name: str

    def detect(self, text: str, phi: KnownPHI | None) -> list[Span]: ...


def name_key(value: str) -> str:
    return "name:" + " ".join(value.lower().replace(",", " ").split())


def digits(value: str) -> str:
    return "".join(c for c in value if c.isdigit())


def norm_mrn(value: str) -> str:
    return value.upper().replace("-", "").replace(" ", "").lstrip("0")
