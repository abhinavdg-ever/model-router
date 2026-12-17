"""Dependencies shared by the route modules."""
from fastapi import Request

from model_router import ModelRouter


def router_of(request: Request) -> ModelRouter:
    return request.app.state.router
