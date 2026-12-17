import httpx
import pytest

from model_router import ModelRouter, RouterConfig

ENDPOINT = "https://res.services.ai.azure.com/"


def router(handler, **kw):
    cfg = {"azure_endpoint": ENDPOINT, "azure_api_key": "k", "max_retries": 0, **kw}
    return ModelRouter(RouterConfig(**cfg), transport=httpx.MockTransport(handler), sleep=lambda s: None)


def reply(status, body=None):
    return lambda request: httpx.Response(status, json=body or {"choices": [{"message": {"content": "p"}}]})


@pytest.mark.parametrize("status,body,deployed,kind", [
    (200, None, True, None),
    (404, {"error": {"code": "DeploymentNotFound", "message": "no such deployment"}}, False, "not_deployed"),
    (400, {"error": {"code": "DeploymentNotFound", "message": "x"}}, False, "not_deployed"),
    (400, {"error": {"message": "max_tokens is too small"}}, True, "bad_request"),
    (429, {"error": {"message": "busy"}}, True, "rate_limited"),
    (401, {"error": {"message": "bad key"}}, None, "auth_error"),
])
def test_status_mapping(status, body, deployed, kind):
    s = router(reply(status, body)).check_deployment("gpt-4o")
    assert (s.deployed, s.kind, s.status) == (deployed, kind, status)


@pytest.mark.parametrize("model,path,key_header", [("gpt-4o", "openai/v1/chat/completions", "api-key"),
                                                   ("claude-haiku-4-5", "anthropic/v1/messages", "x-api-key")])
def test_probe_is_one_token_and_fixed(model, path, key_header):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"content": [], "choices": []})
    s = router(handler).check_deployment(model)
    body = seen[0].read().decode()
    assert s.deployed and str(seen[0].url) == ENDPOINT + path and seen[0].headers[key_header] == "k"
    assert '"ping"' in body and ('"max_tokens":1' in body.replace(" ", "")
                                 or '"max_completion_tokens":1' in body.replace(" ", ""))


def test_network_down_is_unknown():
    def down(request):
        raise httpx.ConnectError("x")
    s = router(down).check_deployment("gpt-4o")
    assert s.deployed is None and s.kind == "unreachable"


def test_config_problems_are_unknown_without_requests():
    calls = []
    r = router(lambda req: calls.append(req), azure_endpoint="")
    assert r.check_deployment("gpt-4o").kind == "config"
    r = router(lambda req: calls.append(req), azure_api_key=None)
    assert r.check_deployment("gpt-4o").kind == "config" and calls == []


def test_many_in_order_without_duplicates():
    def handler(request):
        name = request.read().decode()
        return httpx.Response(404 if "missing" in name else 200, json={"error": {"code": "DeploymentNotFound"}}
                              if "missing" in name else {"choices": []})
    got = router(handler).check_deployments(["gpt-4o", "missing-model", "gpt-4o", "claude-haiku-4-5"])
    assert [(s.model, s.deployed) for s in got] == [("gpt-4o", True), ("missing-model", False),
                                                    ("claude-haiku-4-5", True)]
    assert router(handler).check_deployments([]) == []


def test_unexpected_error_never_raises(monkeypatch):
    r = router(reply(200))
    monkeypatch.setattr(r.http, "post_json", lambda *a, **k: 1 / 0)
    s = r.check_deployment("gpt-4o")
    assert s.deployed is None and s.kind == "error" and s.detail == "ZeroDivisionError"
