"""D3: Phileas phone, email, SSN and identifier filters (priority 60).

Only Phileas' span offsets are used, never its replaced text. Dates, ages, ZIP codes and
addresses are not enabled. If Phileas is missing, D3 is skipped with one warning, unless
require_phileas is set, which makes it a redaction error.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from model_router.common.config import RedactionConfig
from model_router.common.schemas import KnownPHI
from model_router.redaction.detectors.base import PRIORITY, digits, norm_mrn
from model_router.redaction.spans import Span

log = logging.getLogger("model_router")

# our type -> Phileas policy entry
POLICY = {
    "phone": ("phoneNumber", {}),
    "email": ("emailAddress", {}),
    "ssn": ("ssn", {}),
}
# Phileas has no generic identifier filter: a pattern filter for labelled IDs stands in for it
IDENTIFIER_PATTERN = (r"(?i)\b(?:MRN|UHID|Member ID|Patient ID|Subscriber ID|Medical Record (?:No\.?|Number))"
                      r"[:#.\s-]*[A-Za-z0-9-]*\d[A-Za-z0-9-]*")
# Phileas filter type -> our kind
KIND = {"phone-number": "phone", "email-address": "email", "ssn": "ssn", "identifier": "mrn"}


class PhileasUnavailable(RuntimeError):
    pass


class PhileasDetector:
    name = "phileas"

    def __init__(self, cfg: RedactionConfig | None = None) -> None:
        self.cfg = cfg or RedactionConfig()
        self._service: Any = None
        self._policy: Any = None
        self._lock = threading.Lock()
        self._warned = False
        self.available: bool | None = None

    def _load(self) -> bool:
        if self.available is not None:
            return self.available
        with self._lock:
            if self.available is None:
                try:
                    from phileas.policy.policy import Policy
                    from phileas.services.filter_service import FilterService
                    identifiers: dict[str, Any] = {}
                    for t in self.cfg.phileas_types:
                        if t == "identifier":
                            identifiers["patterns"] = [{"pattern": IDENTIFIER_PATTERN, "label": "identifier"}]
                        else:
                            key, opts = POLICY[t]
                            identifiers[key] = dict(opts)
                    self._policy = Policy.from_dict({"name": "model-router", "identifiers": identifiers})
                    self._service = FilterService()
                    self.available = True
                except ImportError:
                    self.available = False
        return self.available

    def _skip(self, why: str) -> list[Span]:
        if self.cfg.require_phileas:
            raise PhileasUnavailable(f"Phileas {why} and require_phileas is true")
        if not self._warned:
            self._warned = True
            log.warning("Phileas %s; D3 skipped (D2 covers phone, email, SSN and IDs)", why)
        return []

    def detect(self, text: str, phi: KnownPHI | None = None) -> list[Span]:
        if not text:
            return []
        if not self._load():
            return self._skip("is not installed")
        result = self._service.filter(policy=self._policy, context="model-router", document_id="prompt", text=text)
        spans = []
        for s in getattr(result, "spans", None) or []:
            kind = KIND.get(getattr(s, "filter_type", ""))
            start, end = getattr(s, "character_start", None), getattr(s, "character_end", None)
            if kind is None or start is None or end is None or not 0 <= start < end <= len(text):
                continue
            value = text[start:end]
            if kind == "mrn":   # pattern covers the label too; keep only the value
                tail = value.rstrip()
                cut = max(tail.rfind(c) for c in ": #\t") + 1
                start, value = start + cut, value[cut:]
                if not value:
                    continue
                key = "mrn:" + norm_mrn(value)
            elif kind == "phone":
                key = "phone:" + digits(value)[-10:]
            elif kind == "ssn":
                key = "ssn:" + digits(value)
            else:
                key = "email:" + value.lower()
            spans.append(Span(start, start + len(value), kind, key, PRIORITY[self.name], self.name))
        return spans
