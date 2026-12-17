"""X-API-Key on every route; HTTP Basic (any username, an API key as password) on the Swagger pages."""
from __future__ import annotations

import hmac

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader, HTTPBasic, HTTPBasicCredentials

from router_api.settings import ApiSettings

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False,
                              description="One of the keys in MODEL_ROUTER_API_KEYS")
docs_login = HTTPBasic(auto_error=False, description="Any username; an API key as the password")


def _settings(request: Request) -> ApiSettings:
    return request.app.state.settings


def _valid(key: str | None, settings: ApiSettings) -> bool:
    if not key:
        return False
    return any(hmac.compare_digest(key.encode(), k.encode()) for k in settings.api_keys)


def require_api_key(key: str | None = Depends(api_key_header),
                    settings: ApiSettings = Depends(_settings)) -> None:
    if settings.allow_no_auth:
        return
    if not _valid(key, settings):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid X-API-Key",
                            headers={"WWW-Authenticate": "APIKey"})


def require_docs_login(credentials: HTTPBasicCredentials | None = Depends(docs_login),
                       settings: ApiSettings = Depends(_settings)) -> None:
    if settings.allow_no_auth:
        return
    if credentials is None or not _valid(credentials.password, settings):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Log in with an API key as the password",
                            headers={"WWW-Authenticate": 'Basic realm="model-router docs"'})
