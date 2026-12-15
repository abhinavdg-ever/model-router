"""The only module that opens network connections: retries, backoff, error classification."""
from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from model_router.common.config import RouterConfig
from model_router.common.schemas import ConnectionStatus

RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504}
MAX_WAIT_S = 30.0
NOT_DEPLOYED_HINTS = ("deploymentnotfound",)
CONTENT_FILTER_HINTS = ("content_filter", "responsibleaipolicyviolation", "content management policy")


@dataclass
class HttpOutcome:
    status: int | None                    # None when no response arrived
    body: dict[str, Any] | None = None    # parsed JSON, when there was some
    text: str = ""
    attempts: int = 0
    kind: str | None = None               # error kind; None on HTTP 200
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.kind is None


def error_text(body: dict[str, Any] | None, text: str) -> str:
    """The provider's error message, short. Never includes the request."""
    err: Any = body.get("error", body) if isinstance(body, dict) else None
    if isinstance(err, dict):
        code = err.get("code") or err.get("type") or ""
        msg = err.get("message") or ""
        return f"{code}: {msg}".strip(": ")[:400]
    return (text or "")[:400]


def classify(status: int, body: dict[str, Any] | None, text: str) -> tuple[str, dict[str, Any]]:
    blob = (text or "").lower()
    if status in (401, 403):
        return "auth_error", {}
    if status == 404 or any(h in blob for h in NOT_DEPLOYED_HINTS):
        return "not_deployed", {}
    if status == 429:
        return "rate_limited", {}
    if status == 400:
        return "bad_request", ({"content_filter": True} if any(h in blob for h in CONTENT_FILTER_HINTS) else {})
    if status in (408, 504):
        return "unreachable", {}
    return "error", {}


def retry_wait(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        for header, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
            value = response.headers.get(header)
            if value:
                try:
                    return min(max(float(value) * scale, 0.0), MAX_WAIT_S)
                except ValueError:
                    pass
    base = min(2 ** attempt * 0.5, 8.0)
    return base * random.uniform(0.75, 1.25)


class Http:
    """One pooled httpx.Client per ModelRouter."""

    def __init__(self, cfg: RouterConfig, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.cfg = cfg
        self.sleep = sleep
        self.client = httpx.Client(timeout=cfg.timeout_s, transport=transport,
                                   limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))

    def close(self) -> None:
        self.client.close()

    def post_json(self, url: str, headers: dict[str, str], body: dict[str, Any],
                  timeout_s: float | None = None) -> HttpOutcome:
        attempt = 0
        while True:
            attempt += 1
            response = None
            try:
                response = self.client.post(url, headers=headers, json=body, timeout=timeout_s or self.cfg.timeout_s)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if attempt <= self.cfg.max_retries:
                    self.sleep(retry_wait(None, attempt - 1))
                    continue
                return HttpOutcome(None, attempts=attempt, kind="unreachable", message=type(e).__name__)

            if response.status_code in RETRY_STATUS and attempt <= self.cfg.max_retries:
                self.sleep(retry_wait(response, attempt - 1))
                continue
            return self._outcome(response, attempt)

    @staticmethod
    def _outcome(response: httpx.Response, attempts: int) -> HttpOutcome:
        text = response.text
        try:
            body = response.json()
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else None
        out = HttpOutcome(response.status_code, body, text, attempts)
        if response.status_code != 200:
            out.kind, out.details = classify(response.status_code, body, text)
            out.message = error_text(body, text) or f"HTTP {response.status_code}"
        elif body is None:
            out.kind, out.message = "error", "response was not JSON"
        return out

    def check_connection(self, headers: dict[str, str]) -> ConnectionStatus:
        """One GET to {endpoint}/openai/v1/models. No model call."""
        url = self.cfg.azure_endpoint.rstrip("/") + "/openai/v1/models"
        start = time.perf_counter()
        try:
            r = self.client.get(url, headers=headers)
        except httpx.HTTPError as e:
            return ConnectionStatus(connected=False, latency_ms=_ms(start), detail=type(e).__name__)
        detail = "ok" if r.status_code == 200 else error_text(_json(r), r.text) or f"HTTP {r.status_code}"
        return ConnectionStatus(connected=r.status_code == 200, status=r.status_code, latency_ms=_ms(start),
                                detail=detail)


def _ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _json(r: httpx.Response) -> dict[str, Any] | None:
    try:
        body = r.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None
