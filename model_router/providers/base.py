"""What the router hands a provider and what it gets back. Providers only translate wire
formats: they never retry, classify errors or touch redaction."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from model_router.common.config import RouterConfig
from model_router.common.schemas import Message, Usage
from model_router.prompt import NOTICE


@dataclass
class ProviderRequest:
    model: str
    system: str                  # instructions (+ placeholder notice)
    documents_block: str | None  # <documents>...</documents>, cacheable
    messages: list[Message]      # history + final user turn (attachments + question)
    schema: tuple[str, dict, str] | None   # (name, schema, description)
    temperature: float | None
    max_tokens: int
    dropped_params: list[str] = field(default_factory=list)   # set by the parameter fallback


@dataclass
class ProviderResponse:
    text: str
    data: dict | None            # Claude tool input; None for OpenAI
    finish_reason: str | None
    truncated: bool
    refusal: str | None
    usage: Usage
    response_id: str | None
    reported_model: str | None   # model name the response reports, for pricing


class Provider(Protocol):
    name: str
    key_header: str

    def build(self, req: ProviderRequest, cfg: RouterConfig) -> tuple[str, dict, dict]: ...  # url, headers, body

    def parse(self, body: dict) -> ProviderResponse: ...


def split_notice(system: str) -> tuple[str, str | None]:
    """(instructions, notice): the notice goes after the documents block."""
    if system.endswith(NOTICE):
        return system[:-len(NOTICE)].rstrip(), NOTICE
    return system, None


def as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
