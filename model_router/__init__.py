"""Call GPT or Claude deployments on one Azure AI Foundry resource with PHI removed locally.

    from model_router import router_run, KnownPHI
    result = router_run("gpt-4o", system="...", user="Get records for Abhinav - Ph: 8105674887",
                        phi=KnownPHI.from_request(request_details))
    result.ok, result.text, result.usage, result.cost.usd

Docs: model_router/README.md
"""
from model_router.api import (arouter_run, get_router, router_check_deployment, router_detect, router_run,
                              set_router)
from model_router.common.config import RedactionConfig, RouterConfig
from model_router.common.schemas import (ConnectionStatus, Cost, DeploymentStatus, Detection, Doc, ErrorInfo, KnownPHI, LLMResult,
                                         Message, RedactionReport, Usage)
from model_router.router import UNSET, ModelRouter

__all__ = ["router_run", "arouter_run", "router_detect", "ModelRouter", "KnownPHI", "Doc", "Message", "LLMResult",
           "RouterConfig", "RedactionConfig", "Usage", "Cost", "RedactionReport", "ErrorInfo", "ConnectionStatus",
           "Detection", "DeploymentStatus", "UNSET", "get_router", "set_router", "router_check_deployment"]
