"""Deployment checks, shared by every service: is a model deployed, can the resource be reached."""
from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from model_router import ConnectionStatus, DeploymentStatus, ModelRouter
from router_api.service_deps import router_of


class DeploymentsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"models": ["gpt-4o", "claude-haiku-4-5"]}]})

    models: list[str] = Field(min_length=1, max_length=50)


def deployment_routes(auth, default_models: Callable[[], list[str]] | None = None) -> APIRouter:
    routes = APIRouter(prefix="/v1", tags=["deployments"], dependencies=[auth])

    if default_models is not None:
        @routes.get("/deployments", response_model=list[DeploymentStatus],
                    summary="Are the models this service uses deployed? One 1-token probe each")
        def defaults(router: ModelRouter = Depends(router_of)) -> list[DeploymentStatus]:
            return router.check_deployments(default_models())

    @routes.post("/deployments/check", response_model=list[DeploymentStatus],
                 summary="Check several deployments at once")
    def several(body: DeploymentsRequest, router: ModelRouter = Depends(router_of)) -> list[DeploymentStatus]:
        return router.check_deployments(body.models)

    @routes.get("/deployments/{model}", response_model=DeploymentStatus,
                summary="Is this deployment there? One 1-token probe")
    def one(model: str, router: ModelRouter = Depends(router_of)) -> DeploymentStatus:
        return router.check_deployment(model)

    @routes.get("/connection", response_model=ConnectionStatus, summary="Can the Azure endpoint be reached? No model call")
    def connection(router: ModelRouter = Depends(router_of)) -> ConnectionStatus:
        return router.check_connection()

    return routes
