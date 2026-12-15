"""Auth headers: the resource API key, or an Entra ID bearer token (azure-identity, lazy)."""
from __future__ import annotations

import threading
import time
from typing import Any

from model_router.common.config import RouterConfig

REFRESH_EARLY_S = 300


class AuthConfigError(RuntimeError):
    """Missing key or azure-identity: a config problem, reported as kind=config."""


class AuthError(RuntimeError):
    """Entra ID refused to issue a token: reported as kind=auth_error."""


class Auth:
    def __init__(self, cfg: RouterConfig) -> None:
        self.cfg = cfg
        self._token: str | None = None
        self._expires_at = 0.0
        self._credential: Any = None
        self._lock = threading.Lock()

    def headers(self, key_header: str = "api-key") -> dict[str, str]:
        """key_header is api-key for Azure OpenAI and x-api-key for Claude."""
        if self.cfg.auth_method == "api_key":
            if not self.cfg.api_key:
                raise AuthConfigError("auth_method is api_key but azure_api_key is empty "
                                      "(router_config.json or AZURE_AI_API_KEY)")
            return {key_header: self.cfg.api_key}
        return {"Authorization": f"Bearer {self.token()}"}

    def token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._expires_at - REFRESH_EARLY_S:
                return self._token
            if self._credential is None:
                try:
                    from azure.identity import DefaultAzureCredential
                except ImportError:
                    raise AuthConfigError("auth_method entra_id needs azure-identity "
                                          "(pip install azure-identity)") from None
                self._credential = DefaultAzureCredential()
            try:
                tok = self._credential.get_token(self.cfg.entra_scope)
            except Exception as e:
                raise AuthError(f"Entra ID token request failed ({type(e).__name__})") from None
            self._token, self._expires_at = tok.token, float(tok.expires_on)
            return self._token
