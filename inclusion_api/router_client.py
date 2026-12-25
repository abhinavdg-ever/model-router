"""router_api over HTTP: redaction, the model call, tokens and cost all happen in the model router.

Set INCLUSION_API_ROUTER_URL (e.g. http://127.0.0.1:8080) and INCLUSION_API_ROUTER_KEY (one of router_api's
API keys). The answer's JSON Schema goes with the request and the parsed answer comes back validated.
"""
from __future__ import annotations

import os
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from model_router import Doc, ErrorInfo, Image, KnownPHI, LLMResult

RUN = "/v1/run"
FIELDS = ("ok", "text", "model", "provider", "usage", "cost", "redaction", "finish_reason", "truncated", "attempts",
          "latency_ms", "error")


class RouterClient:
    def __init__(self, url: str, key: str, timeout_s: float = 300, client: httpx.Client | None = None) -> None:
        self.url = url.rstrip("/")
        self.headers = {"X-API-Key": key}
        self.client = client or httpx.Client(timeout=timeout_s)

    @classmethod
    def from_env(cls, prefix: str) -> RouterClient | None:
        url = os.environ.get(prefix + "ROUTER_URL", "").strip()
        if not url:
            return None
        key = os.environ.get(prefix + "ROUTER_KEY", "").strip()
        if not key:
            raise RuntimeError(f"{prefix}ROUTER_KEY: give one of router_api's API keys")
        return cls(url, key, float(os.environ.get(prefix + "ROUTER_TIMEOUT_S", "300")))

    def run(self, model: str, system: str, user: str, *, documents: list[Doc], response_model: type[BaseModel],
            images: list[Image] | None = None,
            phi: KnownPHI, restore_phi: bool, max_tokens: int, temperature: float,
            request_id: str | None = None) -> LLMResult[Any]:
        body = {"model": model, "system": system, "user": user, "documents": [d.model_dump() for d in documents],
                "phi": _details(phi), "response_schema": response_model.model_json_schema(),
                "restore_phi": restore_phi, "max_tokens": max_tokens, "temperature": temperature,
                "request_id": request_id, "images": [i.model_dump() for i in images or []]}
        try:
            r = self.client.post(self.url + RUN, json=body, headers=self.headers)
        except httpx.HTTPError as e:
            return _failed("router_unreachable", f"router_api at {self.url}: {type(e).__name__}")
        if r.status_code != 200:
            return _failed("router_error", f"router_api answered {r.status_code}: {_detail(r)}", r.status_code)
        answer = r.json()
        result = LLMResult[response_model](**{k: answer[k] for k in FIELDS if k in answer})
        if answer.get("parsed") is not None:
            try:
                result.parsed = response_model.model_validate(answer["parsed"])
            except ValidationError:
                return _failed("invalid_answer", "router_api's parsed answer does not fit the schema")
        return result


def _details(phi: KnownPHI) -> dict[str, Any]:
    """KnownPHI back to request details, which router_api maps the same way."""
    return {k: v for k, v in phi.model_dump(mode="json").items() if v not in (None, [], "")}


def _detail(r: httpx.Response) -> str:
    try:
        detail = r.json().get("detail")
    except ValueError:
        return r.reason_phrase
    return str(detail)[:300] if detail else r.reason_phrase


def _failed(kind: str, message: str, status: int | None = None) -> LLMResult[Any]:
    return LLMResult[Any](ok=False, error=ErrorInfo(kind=kind, message=message, http_status=status))
