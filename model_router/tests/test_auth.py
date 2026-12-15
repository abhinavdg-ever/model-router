"""Entra ID for both providers, with a fake azure.identity (no network, no package needed)."""
import json
import sys
import time
import types

import httpx
import pytest

from model_router import ModelRouter, RouterConfig
from model_router.common.auth import Auth, AuthConfigError, AuthError

ENDPOINT = "https://res.services.ai.azure.com/"


class FakeCredential:
    instances: list["FakeCredential"] = []

    def __init__(self, *args, **kwargs):
        self.args, self.kwargs, self.scopes = args, kwargs, []
        FakeCredential.instances.append(self)

    def get_token(self, scope):
        self.scopes.append(scope)
        return types.SimpleNamespace(token=f"tok-{len(self.scopes)}", expires_on=time.time() + 3600)


class ClientSecretCredential(FakeCredential):
    pass


class DefaultAzureCredential(FakeCredential):
    pass


@pytest.fixture
def identity(monkeypatch):
    FakeCredential.instances = []
    azure = types.ModuleType("azure")
    module = types.ModuleType("azure.identity")
    module.ClientSecretCredential = ClientSecretCredential
    module.DefaultAzureCredential = DefaultAzureCredential
    azure.identity = module
    monkeypatch.setitem(sys.modules, "azure", azure)
    monkeypatch.setitem(sys.modules, "azure.identity", module)
    return module


def entra(**kw):
    return RouterConfig(azure_endpoint=ENDPOINT, auth_method="entra_id", **kw)


def test_service_principal(identity):
    auth = Auth(entra(entra_tenant_id="t", entra_client_id="c", entra_client_secret="s3cret"))
    assert auth.headers() == {"Authorization": "Bearer tok-1"}
    cred = FakeCredential.instances[0]
    assert isinstance(cred, ClientSecretCredential) and cred.args == ("t", "c", "s3cret")
    assert cred.scopes == ["https://cognitiveservices.azure.com/.default"]
    assert "service principal" in auth.describe() and "s3cret" not in auth.describe()


def test_user_assigned_managed_identity(identity):
    Auth(entra(entra_client_id="mi-client")).headers()
    cred = FakeCredential.instances[0]
    assert isinstance(cred, DefaultAzureCredential) and cred.kwargs == {"managed_identity_client_id": "mi-client"}


def test_default_credential_and_custom_scope(identity):
    Auth(entra(entra_scope="https://ai.azure.com/.default")).headers()
    cred = FakeCredential.instances[0]
    assert isinstance(cred, DefaultAzureCredential) and cred.kwargs == {}
    assert cred.scopes == ["https://ai.azure.com/.default"]


def test_token_cached_until_near_expiry(identity):
    auth = Auth(entra())
    auth.headers(), auth.headers()
    assert FakeCredential.instances[0].scopes == ["https://cognitiveservices.azure.com/.default"]
    auth._expires_at = time.time() + 60   # inside the 5-minute refresh window
    assert auth.headers() == {"Authorization": "Bearer tok-2"}


def test_secret_without_tenant_is_config_error(identity):
    with pytest.raises(AuthConfigError):
        Auth(entra(entra_client_secret="s")).headers()


def test_missing_package_is_config_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "azure.identity", None)
    with pytest.raises(AuthConfigError, match="azure-identity"):
        Auth(entra()).headers()


def test_refused_token_hides_details(identity, monkeypatch):
    def refuse(self, scope):
        raise RuntimeError("tenant t / client c secret s3cret rejected")
    monkeypatch.setattr(DefaultAzureCredential, "get_token", refuse)
    with pytest.raises(AuthError) as e:
        Auth(entra()).headers()
    assert "s3cret" not in str(e.value) and "RuntimeError" in str(e.value)


def test_env_overrides_and_safe(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_ROUTER_AUTH", "entra_id")
    monkeypatch.setenv("AZURE_TENANT_ID", "t")
    monkeypatch.setenv("AZURE_CLIENT_ID", "c")
    monkeypatch.setenv("AZURE_CLIENT_SECRET", "s3cret")
    cfg = RouterConfig.load()
    assert cfg.auth_method == "entra_id" and cfg.entra_tenant_id == "t" and cfg.client_secret == "s3cret"
    assert "s3cret" not in json.dumps(cfg.safe()) and "s3cret" not in repr(cfg)
    assert cfg.safe()["entra_client_secret_set"] is True
    assert RouterConfig(**{"azure_endpoint": ENDPOINT, "entra_client_secret": "x"}).with_env().client_secret == "s3cret"


@pytest.mark.parametrize("model,url", [("gpt-4o", "openai/v1/chat/completions"),
                                       ("claude-haiku-4-5", "anthropic/v1/messages")])
def test_both_providers_send_bearer_and_no_key(identity, model, url):
    seen = []

    def handler(request):
        seen.append(request)
        if "anthropic" in str(request.url):
            return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                                             "usage": {"input_tokens": 1, "output_tokens": 1}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    router = ModelRouter(entra(entra_tenant_id="t", entra_client_id="c", entra_client_secret="s"),
                         transport=httpx.MockTransport(handler), sleep=lambda s: None)
    res = router.run(model, "s", "Which LOINC code is HbA1c?")
    req = seen[0]
    assert res.ok and str(req.url) == ENDPOINT + url
    assert req.headers["authorization"] == "Bearer tok-1"
    assert "api-key" not in req.headers and "x-api-key" not in req.headers


def test_entra_errors_become_result_kinds(monkeypatch, identity):
    monkeypatch.setitem(sys.modules, "azure.identity", None)
    res = ModelRouter(entra(), transport=httpx.MockTransport(lambda r: httpx.Response(200))).run("gpt-4o", "s", "q")
    assert res.error.kind == "config"


def test_entra_refusal_is_auth_error(identity, monkeypatch):
    monkeypatch.setattr(DefaultAzureCredential, "get_token", lambda self, scope: 1 / 0)
    calls = []
    router = ModelRouter(entra(), transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200)))
    res = router.run("gpt-4o", "s", "q")
    assert res.error.kind == "auth_error" and calls == []
