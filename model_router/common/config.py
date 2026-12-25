"""Settings: one JSON file (kept out of git) plus environment overrides."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

PACKAGE_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = PACKAGE_DIR / "router_config.json"

ENV_OVERRIDES = {
    "AZURE_AI_ENDPOINT": "azure_endpoint",
    "AZURE_AI_API_KEY": "azure_api_key",
    "MODEL_ROUTER_AUTH": "auth_method",
    # the standard azure-identity names, so one service principal serves every tool
    "AZURE_TENANT_ID": "entra_tenant_id",
    "AZURE_CLIENT_ID": "entra_client_id",
    "AZURE_CLIENT_SECRET": "entra_client_secret",
}
SECRETS = {"azure_api_key", "entra_client_secret"}


class _Settings(BaseModel):
    """Unknown keys are rejected. Keys starting with "_" are notes (JSON has no comments) and are dropped."""
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _drop_notes(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if not (isinstance(k, str) and k.startswith("_"))}
        return data


class RedactionConfig(_Settings):
    """Name, DOB, phone, MRN, email and SSN are always removed: there is no switch for them."""

    enabled: bool = True
    name_engine: Literal["spacy_sm", "none"] = "spacy_sm"
    preload_ner: bool = True
    use_phileas: bool = True
    require_phileas: bool = False
    phileas_types: list[Literal["phone", "email", "ssn", "identifier"]] = ["phone", "email", "ssn", "identifier"]
    redact_titled_names: bool = True
    redact_labelled_names: bool = True
    redact_aadhaar: bool = True
    redact_all_dates: bool = False
    phone_bare_digits: bool = True
    request_field_map: dict[str, str] = {}
    extra_name_labels: list[str] = []
    extra_mrn_labels: list[str] = []
    extra_patterns: dict[str, list[str]] = {}
    allowlist_path: str | None = None
    placeholder_format: str = "[{KIND}_{n}]"
    placeholder_notice: bool = True
    leak_check: bool = True


class PriceEntry(BaseModel):
    """USD per 1M tokens."""
    model_config = ConfigDict(extra="forbid")

    input: float
    output: float
    cached: float | None = None        # defaults to input
    cache_write: float | None = None   # Claude; defaults to input


class RouterConfig(_Settings):

    azure_endpoint: str = ""

    @field_validator("azure_endpoint")
    @classmethod
    def _resource_root(cls, value: str) -> str:
        """The resource root: an endpoint copied with /openai/v1 or /anthropic/v1 still works."""
        trimmed = value.strip().rstrip("/")
        for suffix in ("/openai/v1", "/anthropic/v1", "/openai", "/anthropic"):
            if trimmed.lower().endswith(suffix):
                return trimmed[: -len(suffix)] + "/"
        return value
    auth_method: Literal["api_key", "entra_id"] = "api_key"
    azure_api_key: SecretStr | None = None
    entra_scope: str = "https://cognitiveservices.azure.com/.default"
    # For auth_method entra_id. Tenant, client and secret together select a service principal; the
    # client alone selects a user-assigned managed identity; none of them falls back to
    # DefaultAzureCredential. Applies to Azure OpenAI and Claude alike.
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_client_secret: SecretStr | None = None
    anthropic_version: str = "2023-06-01"
    timeout_s: float = 60
    max_retries: int = Field(3, ge=0)
    repair_retries: int = Field(1, ge=0)
    temperature: float | None = 0
    max_tokens: int = Field(1024, ge=1)
    allow_unredacted: bool = False
    verbose: bool = False
    redaction: RedactionConfig = Field(default_factory=RedactionConfig)
    deployments: dict[str, str] = {}
    prices: dict[str, PriceEntry] = {}
    # reasoning_effort sent to these deployments (or the models they map to); others get none. A deployment
    # that rejects it is called again without it
    reasoning_effort: dict[str, Literal["none", "minimal", "low", "medium", "high", "xhigh"]] = {
        "gpt-6-luna": "medium"}

    def reasoning_for(self, model: str) -> str | None:
        return self.reasoning_effort.get(model) or self.reasoning_effort.get(self.deployments.get(model, ""))

    def __init__(self, **data: Any) -> None:
        try:
            super().__init__(**data)
        except Exception as e:   # the one place the package raises: say which key, never a value
            raise ValueError(f"Invalid model_router config: {_describe(e)}") from None

    @property
    def api_key(self) -> str:
        return self.azure_api_key.get_secret_value() if self.azure_api_key else ""

    @property
    def client_secret(self) -> str:
        return self.entra_client_secret.get_secret_value() if self.entra_client_secret else ""

    def safe(self) -> dict[str, Any]:
        """Settings without secrets, for logs and `python -m model_router check`."""
        out = self.model_dump(mode="json", exclude=SECRETS)
        out["azure_api_key_set"] = bool(self.api_key)
        out["entra_client_secret_set"] = bool(self.client_secret)
        return out

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None = None) -> "RouterConfig":
        """path, else $MODEL_ROUTER_CONFIG, else model_router/router_config.json (defaults if
        missing). Environment overrides are applied afterwards."""
        path = path or os.environ.get("MODEL_ROUTER_CONFIG") or DEFAULT_CONFIG_PATH
        p = Path(path)
        data: dict[str, Any] = {}
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid model_router config {p.name}: not JSON (line {e.lineno})") from None
        return cls(**_with_env(data))

    def with_env(self) -> "RouterConfig":
        data = self.model_dump()
        data["azure_api_key"] = self.api_key or None
        data["entra_client_secret"] = self.client_secret or None
        return RouterConfig(**_with_env(data))


def _with_env(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    for env, key in ENV_OVERRIDES.items():
        value = os.environ.get(env)
        if value:
            out[key] = value
    return out


def _describe(e: Exception) -> str:
    errors = getattr(e, "errors", None)
    if not callable(errors):
        return type(e).__name__
    parts = []
    for err in errors(include_input=False, include_url=False):
        loc = ".".join(str(x) for x in err.get("loc", ())) or "config"
        parts.append(f"{loc}: {err.get('msg', '')}")
    return "; ".join(parts)
