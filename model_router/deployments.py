"""Is a deployment there? One tiny request per model, read from the status it gets back.

    200                        deployed
    404 / DeploymentNotFound   not deployed
    400 for any other reason   deployed (the deployment exists and rejected the 1-token probe)
    429                        deployed (exists, busy)
    401 / 403, network, config unknown (deployed is None), with kind saying why

The probe is a fixed one-word prompt with max_tokens=1, so it carries no PHI and costs a few tokens.
"""
from __future__ import annotations

import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from model_router.common.auth import AuthConfigError, AuthError
from model_router.common.schemas import DeploymentStatus, Message
from model_router.providers import ProviderRequest, provider_for

if TYPE_CHECKING:
    from model_router.router import ModelRouter

PROBE = "ping"
EXISTS_KINDS = {"bad_request", "rate_limited"}


def check_deployment(router: "ModelRouter", model: str) -> DeploymentStatus:
    provider = provider_for(model)
    status = DeploymentStatus(model=model, provider=provider.name)
    cfg = router.config
    if not cfg.azure_endpoint:
        status.kind, status.detail = "config", "azure_endpoint is not set"
        return status
    try:
        headers = router.auth.headers(provider.key_header)
    except AuthConfigError as e:
        status.kind, status.detail = "config", str(e)
        return status
    except AuthError as e:
        status.kind, status.detail = "auth_error", str(e)
        return status

    req = ProviderRequest(model=model, system="", documents_block=None,
                          messages=[Message(role="user", content=PROBE)], schema=None, temperature=None, max_tokens=1)
    url, wire_headers, body = provider.build(req, cfg)
    start = time.perf_counter()
    out = router.http.post_json(url, {**wire_headers, **headers}, body)
    status.latency_ms = int((time.perf_counter() - start) * 1000)
    status.status = out.status
    if out.ok:
        status.deployed, status.detail = True, "ok"
    elif out.kind == "not_deployed":
        status.deployed, status.kind, status.detail = False, out.kind, out.message
    else:
        status.deployed = True if out.kind in EXISTS_KINDS else None
        status.kind, status.detail = out.kind, out.message
    return status


def check_deployments(router: "ModelRouter", models: Iterable[str], workers: int = 4) -> list[DeploymentStatus]:
    """Several models at once, in the order given. Uses router.check_deployment, which never raises."""
    names = list(dict.fromkeys(models))
    if not names:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(names))) as pool:
        return list(pool.map(router.check_deployment, names))
