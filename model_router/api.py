"""Module-level functions: one lazily created ModelRouter, reused for the whole process."""
from __future__ import annotations

import asyncio
import threading
from typing import Any

from model_router.common.schemas import DeploymentStatus, Detection, KnownPHI, LLMResult
from model_router.router import UNSET, ModelRouter

_router: ModelRouter | None = None
_lock = threading.Lock()


def get_router() -> ModelRouter:
    """The shared router, built on first use from router_config.json and the environment."""
    global _router
    if _router is None:
        with _lock:
            if _router is None:
                _router = ModelRouter()
    return _router


def set_router(router: ModelRouter | None) -> None:
    """Swap the shared router (tests, or a service with its own config). None = rebuild lazily."""
    global _router
    with _lock:
        _router = router


def router_run(model: str, system: str, user: str, *, documents=None, attachments=None, images=None, response_model=None,
               reasoning_effort: Any = UNSET,
               phi: KnownPHI | None = None, history=None, temperature: Any = UNSET, max_tokens: int | None = None,
               timeout_s: float | None = None, restore_phi: bool = False, redact_system: bool = False,
               redact: bool | None = None) -> LLMResult[Any]:
    return get_router().run(model, system, user, documents=documents, attachments=attachments, images=images,
                            reasoning_effort=reasoning_effort,
                            response_model=response_model, phi=phi, history=history, temperature=temperature,
                            max_tokens=max_tokens, timeout_s=timeout_s, restore_phi=restore_phi,
                            redact_system=redact_system, redact=redact)


async def arouter_run(model: str, system: str, user: str, **kwargs: Any) -> LLMResult[Any]:
    """router_run in a worker thread; same arguments."""
    return await asyncio.to_thread(router_run, model, system, user, **kwargs)


def router_check_deployment(model: str) -> DeploymentStatus:
    """Whether a deployment answers on the resource, from one 1-token probe."""
    return get_router().check_deployment(model)


def router_detect(text: str, phi: KnownPHI | None = None) -> Detection:
    """Local only, no model call: kinds, counts, spans and the redacted text."""
    return get_router().detect(text, phi)
