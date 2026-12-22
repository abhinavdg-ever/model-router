"""Token usage and cost per request ID. No PHI: ids, caller label, model, counts, cost, timing.

Kept in memory (the last 50,000 calls per process). Set MODEL_ROUTER_API_USAGE_LOG (or
INCLUSION_API_USAGE_LOG) to a file path to also append every call as one JSON line, for billing and
audit; mount that path on a volume when running in a container.
"""
from __future__ import annotations

import re
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel

from model_router import Cost, ErrorInfo, Usage

REQUEST_ID = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
MAX_IDS = 50_000


class UsageRecord(BaseModel):
    request_id: str
    time: str
    service: str
    route: str
    caller: str
    model: str
    ok: bool
    error_kind: str | None = None
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float | None = None
    latency_ms: int = 0


class RequestUsage(BaseModel):
    request_id: str
    calls: int
    input_tokens: int
    cached_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float | None
    records: list[UsageRecord]


class UsageSummary(BaseModel):
    requests: int
    calls: int
    total_tokens: int
    cost_usd: float
    recent: list[RequestUsage]


def summarise(request_id: str, records: list[UsageRecord]) -> RequestUsage:
    costs = [r.cost_usd for r in records if r.cost_usd is not None]
    return RequestUsage(request_id=request_id, calls=len(records),
                        input_tokens=sum(r.input_tokens for r in records),
                        cached_tokens=sum(r.cached_tokens for r in records),
                        output_tokens=sum(r.output_tokens for r in records),
                        total_tokens=sum(r.total_tokens for r in records),
                        cost_usd=round(sum(costs), 6) if costs else None, records=records)


class UsageLog:
    def __init__(self, path: str | None = None, max_ids: int = MAX_IDS) -> None:
        self.path = path
        self.max_ids = max_ids
        self._by_id: OrderedDict[str, list[UsageRecord]] = OrderedDict()
        self._lock = threading.Lock()

    def add(self, record: UsageRecord) -> None:
        with self._lock:
            self._by_id.setdefault(record.request_id, []).append(record)
            self._by_id.move_to_end(record.request_id)
            while len(self._by_id) > self.max_ids:
                self._by_id.popitem(last=False)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(record.model_dump_json() + "\n")

    def get(self, request_id: str) -> list[UsageRecord]:
        with self._lock:
            return list(self._by_id.get(request_id, []))

    def recent(self, limit: int) -> list[tuple[str, list[UsageRecord]]]:
        with self._lock:
            items = list(self._by_id.items())[-limit:]
        return [(k, list(v)) for k, v in reversed(items)]


def request_id_for(request: Request, given: str | None = None) -> str:
    """The id from the body, else the X-Request-ID header, else a new UUID. Kept on request.state."""
    for candidate in (given, request.headers.get("x-request-id")):
        if candidate and REQUEST_ID.match(candidate.strip()):
            request.state.request_id = candidate.strip()
            return request.state.request_id
    if given:
        raise HTTPException(422, "request_id: letters, digits and . _ : / - only, up to 128 characters")
    existing = getattr(request.state, "request_id", None)
    request.state.request_id = existing or str(uuid.uuid4())
    return request.state.request_id


def record(request: Request, *, route: str, model: str, ok: bool, usage: Usage, cost: Cost,
           error: ErrorInfo | None, latency_ms: int) -> None:
    app = request.app
    app.state.usage.add(UsageRecord(
        request_id=request_id_for(request), time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        service=app.title, route=route, caller=getattr(request.state, "caller", "anonymous"), model=model, ok=ok,
        error_kind=error.kind if error else None, input_tokens=usage.input_tokens, cached_tokens=usage.cached_tokens,
        output_tokens=usage.output_tokens, total_tokens=usage.total_tokens, cost_usd=cost.usd, latency_ms=latency_ms))


def _visible(request: Request, records: list[UsageRecord]) -> list[UsageRecord]:
    """API keys see every call; an access password sees only the calls made with it."""
    caller = getattr(request.state, "caller", "anonymous")
    if caller in ("api-key", "anonymous"):
        return records
    return [r for r in records if r.caller == caller]


def usage_routes(auth) -> APIRouter:
    routes = APIRouter(prefix="/v1/usage", tags=["usage"], dependencies=[auth])

    @routes.get("/{request_id:path}", response_model=RequestUsage, summary="Tokens and cost for one request ID")
    def by_id(request: Request, request_id: str = Path(openapi_examples={"example": {"value": "REQ-2026-000123"}})) -> RequestUsage:
        records = _visible(request, request.app.state.usage.get(request_id))
        if not records:
            raise HTTPException(404, "no calls recorded under this request ID in this process")
        return summarise(request_id, records)

    @routes.get("", response_model=UsageSummary, summary="Recent request IDs with totals")
    def recent(request: Request, limit: int = Query(100, ge=1, le=1000)) -> UsageSummary:
        grouped = [(k, _visible(request, v)) for k, v in request.app.state.usage.recent(limit)]
        items = [summarise(k, v) for k, v in grouped if v]
        return UsageSummary(requests=len(items), calls=sum(i.calls for i in items),
                            total_tokens=sum(i.total_tokens for i in items),
                            cost_usd=round(sum(i.cost_usd or 0 for i in items), 6), recent=items)

    return routes
