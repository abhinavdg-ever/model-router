"""The inclusion service calling router_api's POST /v1/run, both in process."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import router_api
from model_router import ModelRouter, RouterConfig
from inclusion_api import create_app
from inclusion_api.roi import EXAMPLE
from inclusion_api.router_client import RouterClient
from router_api.settings import ApiSettings
from test_inclusion import ENDPOINT, KEY, Azure, decision, rule

ROUTER_KEY = "r" * 32
H = {"X-API-Key": KEY}


@pytest.fixture
def azure():
    return Azure()


@pytest.fixture
def router_app(azure):
    cfg = RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a", max_retries=0,
                       prices={"gpt-4o": {"input": 2.5, "output": 10}})
    model = ModelRouter(cfg, transport=httpx.MockTransport(azure), sleep=lambda s: None)
    with TestClient(router_api.create_app(model, ApiSettings(api_keys=(ROUTER_KEY,)))) as c:
        yield c


def inclusion(remote):
    # no Azure settings here: every model call must go through router_api
    local = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="unused", max_retries=0),
                        transport=httpx.MockTransport(lambda r: httpx.Response(599)))
    return TestClient(create_app(local, ApiSettings(api_keys=(KEY,)), remote=remote))


def test_the_answer_comes_through_router_api(router_app, azure):
    azure.answer = decision(inclusion=[rule("Office/Clinic Note", [], codes=("11506-3",))])
    remote = RouterClient("http://router", ROUTER_KEY, client=router_app)
    with inclusion(remote) as c:
        r = c.post("/v1/inclusion-exclusion?format=full", headers=H, json=EXAMPLE)
    assert r.status_code == 200, r.text
    patient = r.json()["patients"][0]
    assert patient["ok"] and patient["documents"][0]["loincCodes"] == ["34108-1", "75493-7"]
    assert patient["usage"]["total_tokens"] > 0
    sent = json.dumps(azure.bodies[0])
    assert "MRN-0002" not in sent and "1958-05-18" not in sent   # redacted in router_api
    # router_api keeps the usage under the patient's request ID
    usage = router_app.get("/v1/usage/1512394:P2", headers={"X-API-Key": ROUTER_KEY})
    assert usage.status_code == 200 and usage.json()["total_tokens"] > 0


def test_a_wrong_router_key_is_reported(router_app):
    with inclusion(RouterClient("http://router", "wrong" * 8, client=router_app)) as c:
        patient = c.post("/v1/inclusion-exclusion?format=full", headers=H, json=EXAMPLE).json()["patients"][0]
    assert patient["ok"] is False and patient["error"]["kind"] == "router_error"
    assert patient["error"]["http_status"] == 401


def test_an_unreachable_router_is_reported():
    def down(request):
        raise httpx.ConnectError("refused")
    remote = RouterClient("http://router", ROUTER_KEY, client=httpx.Client(transport=httpx.MockTransport(down)))
    with inclusion(remote) as c:
        patient = c.post("/v1/inclusion-exclusion?format=full", headers=H, json=EXAMPLE).json()["patients"][0]
    assert patient["error"]["kind"] == "router_unreachable"


def test_sop_images_go_through_router_api(router_app, azure, tmp_path, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    (tmp_path / "33333333").mkdir()
    (tmp_path / "33333333" / "aliases.txt").write_text("cerner\n")
    (tmp_path / "33333333" / "request_type.txt").write_text("fhir\n")
    (tmp_path / "33333333" / "tabs.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 20)
    remote = RouterClient("http://router", ROUTER_KEY, client=router_app)
    with inclusion(remote) as c:
        patient = c.post("/v1/inclusion-exclusion?format=full", headers=H, json=EXAMPLE).json()["patients"][0]
    assert patient["sopImages"] == ["33333333/tabs.png"]
    parts = azure.bodies[0]["messages"][-1]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
