"""Who may call. Every /v1 route takes an API key or an access password in the X-API-Key header. The
Swagger pages ask for a browser login: any username, a key or an access password as the password."""
from __future__ import annotations

import hmac
import logging

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader, HTTPBasic, HTTPBasicCredentials

from router_api.passwords import find, matches
from router_api.settings import UI_PASSWORD_HASH, ApiSettings

log = logging.getLogger("model_router.api")

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False,
                              description="An API key or an access password")
docs_login = HTTPBasic(auto_error=False, description="Any username; an API key or access password as the password")


def _settings(request: Request) -> ApiSettings:
    return request.app.state.settings


def caller(secret: str | None, settings: ApiSettings) -> str | None:
    """'api-key', 'password:<label>', or None when the secret is neither."""
    if not secret:
        return None
    if any(hmac.compare_digest(secret.encode(), k.encode()) for k in settings.api_keys):
        return "api-key"
    label = find(secret, settings.passwords)
    if label:
        return f"password:{label}"
    return "password:ui" if settings.ui_login and matches(secret, UI_PASSWORD_HASH) else None


def require_auth(request: Request, key: str | None = Depends(api_key_header),
                 credentials: HTTPBasicCredentials | None = Depends(docs_login)) -> None:
    settings = _settings(request)
    if settings.allow_no_auth:
        return
    who = caller(key, settings) or caller(credentials.password if credentials else None, settings)
    if who is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Send an API key or access password in X-API-Key",
                            headers={"WWW-Authenticate": "APIKey"})
    request.state.caller = who
    log.info("%s %s %s", who, request.method, request.url.path)


def require_docs_login(request: Request, credentials: HTTPBasicCredentials | None = Depends(docs_login)) -> None:
    settings = _settings(request)
    if settings.allow_no_auth:
        return
    if caller(credentials.password if credentials else None, settings) is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Log in with your access password (any username)",
                            headers={"WWW-Authenticate": 'Basic realm="model-router"'})
