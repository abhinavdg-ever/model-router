"""Shared types: what callers pass in and what every call returns."""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

T = TypeVar("T")

# request-detail key (lowercase, no separators) -> KnownPHI field
REQUEST_FIELDS: dict[str, str] = {
    "firstname": "first_name",
    "givenname": "given_name",
    "lastname": "last_name",
    "familyname": "last_name",
    "dob": "dob",
    "birthdate": "dob",
    "mrn": "mrn",
    "uhid": "mrn",
    "memberid": "mrn",
    "phone": "phone",
    "mobile": "phone",
    "email": "email",
    "othernames": "other_names",
    "other": "other",
}


def _field_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


class KnownPHI(BaseModel):
    """Patient identifiers from the request details. Every field is optional."""

    first_name: str | None = None
    given_name: str | None = None
    last_name: str | None = None
    dob: date | None = None
    mrn: str | None = None
    phone: str | None = None
    email: str | None = None
    other_names: list[str] = []
    other: list[str] = []

    def __repr__(self) -> str:   # never print the values
        filled = [k for k, v in self.__dict__.items() if v]
        return f"KnownPHI(fields={filled})"

    __str__ = __repr__

    @classmethod
    def from_request(cls, details: Mapping[str, Any],
                     field_map: Mapping[str, str] | None = None) -> "KnownPHI":
        """Map request-detail keys (case-insensitive) to fields. Unknown keys are ignored,
        blank strings become None. field_map adds aliases, e.g. {"pt_mobile": "phone"}."""
        aliases = dict(REQUEST_FIELDS)
        aliases.update({_field_key(k): v for k, v in (field_map or {}).items()})
        values: dict[str, Any] = {}
        for key, value in details.items():
            target = aliases.get(_field_key(str(key)))
            if not target or value is None:
                continue
            if isinstance(value, str):
                value = value.strip()
                if not value:
                    continue
            if target == "dob":
                value = _parse_dob(value)
                if value is None:
                    continue
            elif target in ("other_names", "other"):
                values.setdefault(target, []).extend(value if isinstance(value, list) else [str(value)])
                continue
            else:
                value = str(value)
            values.setdefault(target, value)
        return cls(**values)

    def is_empty(self) -> bool:
        return not any(self.__dict__.values())


def _parse_dob(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d-%m-%Y", "%Y%m%d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
        except ValueError:
            continue
    return None


class Doc(BaseModel):
    title: str
    content: str


MAX_IMAGE_BYTES = 5 * 1024 * 1024


class Image(BaseModel):
    """A picture from a reference document (an SOP screenshot, a scanned policy page), sent to the model as it is.
    Never redacted: only for material without patient details."""
    title: str = Field(max_length=300)
    media_type: Literal["image/png", "image/jpeg", "image/gif", "image/webp"]
    data: str = Field(description="Base64", max_length=(MAX_IMAGE_BYTES * 4) // 3 + 4)


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class Usage(BaseModel):
    input_tokens: int = 0          # includes cached and cache-write tokens
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0         # includes reasoning tokens
    reasoning_tokens: int = 0
    total_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(**{k: getattr(self, k) + getattr(other, k) for k in Usage.model_fields})


class Cost(BaseModel):
    usd: float | None = None
    input_usd: float | None = None
    output_usd: float | None = None
    note: str | None = None          # set when there is no price


class RedactionReport(BaseModel):
    enabled: bool = False
    counts: dict[str, int] = {}
    total: int = 0
    sent: list[dict[str, str]] = []   # exact messages sent, after redaction
    error: str | None = None


class ErrorInfo(BaseModel):
    kind: str
    message: str
    http_status: int | None = None
    details: dict[str, Any] = {}


class ConnectionStatus(BaseModel):
    connected: bool
    status: int | None = None
    latency_ms: int = 0
    detail: str = ""


class DeploymentStatus(BaseModel):
    """Whether a deployment answers on the resource. deployed is None when it could not be told
    (bad credentials, network down, missing config)."""
    model: str
    provider: str
    deployed: bool | None = None
    status: int | None = None
    kind: str | None = None
    detail: str = ""
    latency_ms: int = 0


class DetectedSpan(BaseModel):
    start: int
    end: int
    kind: str
    source: str


class Detection(BaseModel):
    """router_detect() output. Offsets refer to the input text; no values are copied."""
    kinds: list[str] = []
    counts: dict[str, int] = {}
    spans: list[DetectedSpan] = []
    text: str = ""                    # redacted text


class LLMResult(BaseModel, Generic[T]):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    ok: bool = False
    parsed: T | None = None
    text: str = ""
    model: str = ""
    provider: str = ""
    usage: Usage = Field(default_factory=Usage)
    cost: Cost = Field(default_factory=Cost)
    redaction: RedactionReport = Field(default_factory=RedactionReport)
    finish_reason: str | None = None
    truncated: bool = False
    attempts: int = 0
    latency_ms: int = 0
    error: ErrorInfo | None = None

    _vault: Any = PrivateAttr(default=None)       # placeholder -> original; never serialised
    _restored: bool = PrivateAttr(default=False)  # text and parsed hold real PHI

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json", serialize_as_any=True)

    def summary(self) -> str:
        from model_router.common.logging import format_summary
        return format_summary(self)

    def found_phi(self) -> dict[str, list[str]]:
        """Removed values by kind, for local use only (e.g. an EHR lookup)."""
        return self._vault.found() if self._vault is not None else {}

    def restore(self, text: str) -> str:
        """Swap placeholders in text back to the original values, locally."""
        return self._vault.restore(text) if self._vault is not None else text
