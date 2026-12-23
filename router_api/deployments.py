"""Is a model deployed (model-router service); can the resource be reached (both services)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field

from model_router import ConnectionStatus, DeploymentStatus, ModelRouter
from router_api.service_deps import router_of


class ModelInfo(BaseModel):
    model: str = Field(description="Deployment name to send as model")
    provider: str = Field(description="claude or azure_openai")
    input_per_1m: float | None = Field(default=None, description="USD per 1M input tokens")
    output_per_1m: float | None = Field(default=None, description="USD per 1M output tokens")


class DeploymentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"models": ["gpt-4o", "claude-haiku-4-5"]}]})

    models: list[str] = Field(min_length=1, max_length=50)


def deployment_routes(auth) -> APIRouter:
    routes = APIRouter(prefix="/v1", tags=["deployments"], dependencies=[auth])

    @routes.get("/models", response_model=list[ModelInfo], summary="The models in the config, with prices. No model call")
    def models(router: ModelRouter = Depends(router_of)) -> list[ModelInfo]:
        cfg = router.config
        out = []
        for name in dict.fromkeys([*cfg.deployments, *cfg.prices]):
            price = cfg.prices.get(cfg.deployments.get(name, name)) or cfg.prices.get(name)
            out.append(ModelInfo(model=name, provider="claude" if name.startswith("claude") else "azure_openai",
                                 input_per_1m=price.input if price else None,
                                 output_per_1m=price.output if price else None))
        return out

    @routes.post("/deployments/check", response_model=list[DeploymentStatus],
                 summary="Check several deployments at once")
    def several(body: DeploymentsRequest, router: ModelRouter = Depends(router_of)) -> list[DeploymentStatus]:
        return router.check_deployments(body.models)

    @routes.get("/deployments/{model}", response_model=DeploymentStatus,
                summary="Is this deployment there? One 1-token probe")
    def one(model: str = Path(openapi_examples={"example": {"value": "gpt-4o"}}),
            router: ModelRouter = Depends(router_of)) -> DeploymentStatus:
        return router.check_deployment(model)

    return routes


def connection_routes(auth, tag: str = "deployments") -> APIRouter:
    routes = APIRouter(prefix="/v1", tags=[tag], dependencies=[auth])

    @routes.get("/connection", response_model=ConnectionStatus, summary="Can the Azure endpoint be reached? No model call")
    def connection(router: ModelRouter = Depends(router_of)) -> ConnectionStatus:
        return router.check_connection()

    return routes
