"""Answers by request ID, for GET /v1/inclusion-exclusion/{request_id}.

In memory only, never written to disk: with restore_phi an answer can hold real names. The last
10,000 request IDs per process are kept; a restart clears them. An API key reads every answer, an
access password only the ones it asked for. A second POST under the same ID replaces the answer;
the usage it reports adds up all calls under that ID.
"""
from __future__ import annotations

import threading
from collections import OrderedDict

from model_router import Cost

from inclusion_api.schemas import InclusionResponse

MAX_IDS = 10_000


class ResponseStore:
    def __init__(self, max_ids: int = MAX_IDS) -> None:
        self.max_ids = max_ids
        self._items: OrderedDict[str, tuple[str, InclusionResponse]] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, request_id: str, caller: str, response: InclusionResponse) -> InclusionResponse:
        """Keep the answer, with totals over earlier calls under the same ID, and return it."""
        with self._lock:
            previous = self._items.get(request_id)
            if previous is not None:
                response = _with_totals(response, previous[1])
            self._items[request_id] = (caller, response)
            self._items.move_to_end(request_id)
            while len(self._items) > self.max_ids:
                self._items.popitem(last=False)
        return response

    def get(self, request_id: str, caller: str) -> InclusionResponse | None:
        with self._lock:
            item = self._items.get(request_id)
        if item is None or (caller not in ("api-key", "anonymous") and item[0] != caller):
            return None
        return item[1]


def _with_totals(new: InclusionResponse, old: InclusionResponse) -> InclusionResponse:
    total = old.total_usage + new.usage
    costs = [c for c in (old.total_cost.usd, new.cost.usd) if c is not None]
    return new.model_copy(update={"calls": old.calls + 1, "total_usage": total,
                                  "total_cost": Cost(usd=round(sum(costs), 6) if costs else None)})
