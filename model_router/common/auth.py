"""Auth headers: the resource API key, or an Entra ID bearer token (azure-identity, lazy).

auth_method "api_key":  the key as api-key (Azure OpenAI) or x-api-key (Claude).
auth_method "entra_id": Authorization: Bearer <token for entra_scope>, for both providers, from
    - entra_tenant_id + entra_client_id + entra_client_secret: ClientSecretCredential (service principal)
    - entra_client_id only: DefaultAzureCredential with that user-assigned managed identity
    - nothing: DefaultAzureCredential (az login, managed identity, AZURE_* environment variables)
The identity needs the "Cognitive Services OpenAI User" (or "Azure AI User") role on the resource.
Tokens are cached until 5 minutes before they expire.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from model_router.common.config import RouterConfig

REFRESH_EARLY_S = 300


class AuthConfigError(RuntimeError):
    """Missing key, incomplete service principal or no azure-identity: reported as kind=config."""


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

    def describe(self) -> str:
        """Which credential entra_id uses, without secrets."""
        cfg = self.cfg
        if cfg.auth_method == "api_key":
            return "api_key"
        if cfg.client_secret:
            return "entra_id: service principal (client secret)"
        if cfg.entra_client_id:
            return "entra_id: DefaultAzureCredential, user-assigned managed identity"
        return "entra_id: DefaultAzureCredential"

    def _make_credential(self) -> Any:
        cfg = self.cfg
        try:
            import azure.identity as identity
        except ImportError:
            raise AuthConfigError("auth_method entra_id needs azure-identity (pip install azure-identity)") from None
        if cfg.client_secret:
            if not (cfg.entra_tenant_id and cfg.entra_client_id):
                raise AuthConfigError("entra_client_secret needs entra_tenant_id and entra_client_id")
            return identity.ClientSecretCredential(cfg.entra_tenant_id, cfg.entra_client_id, cfg.client_secret)
        kwargs = {"managed_identity_client_id": cfg.entra_client_id} if cfg.entra_client_id else {}
        return identity.DefaultAzureCredential(**kwargs)

    def token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._expires_at - REFRESH_EARLY_S:
                return self._token
            if self._credential is None:
                self._credential = self._make_credential()
            try:
                tok = self._credential.get_token(self.cfg.entra_scope)
            except Exception as e:   # type only: azure-identity messages can echo tenant and client ids
                raise AuthError(f"Entra ID token request failed ({type(e).__name__})") from None
            self._token, self._expires_at = tok.token, float(tok.expires_on)
            return self._token
