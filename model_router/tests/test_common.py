import json

import httpx
import pytest

from model_router.common.config import RouterConfig
from model_router.common.http import Http, classify, retry_wait
from model_router.common.pricing import compute_cost, find_price
from model_router.common.schemas import KnownPHI, Usage


# ---- config

def test_unknown_key_raises_valueerror():
    with pytest.raises(ValueError, match="nope"):
        RouterConfig(nope=1)


@pytest.mark.parametrize("key", ["redact_email", "redact_ssn", "redact_names"])
def test_redaction_has_no_switch_for_always_removed_kinds(key):
    with pytest.raises(ValueError):
        RouterConfig(redaction={key: False})


def test_load_file_then_env_overrides(tmp_path, monkeypatch):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"azure_endpoint": "https://file/", "azure_api_key": "file-key", "max_tokens": 7}))
    monkeypatch.setenv("MODEL_ROUTER_CONFIG", str(p))
    monkeypatch.setenv("AZURE_AI_API_KEY", "env-key")
    cfg = RouterConfig.load()
    assert cfg.azure_endpoint == "https://file/" and cfg.api_key == "env-key" and cfg.max_tokens == 7


def test_missing_file_gives_defaults():
    cfg = RouterConfig.load()
    assert cfg.temperature == 0 and cfg.max_tokens == 1024 and cfg.timeout_s == 60 and cfg.redaction.enabled


def test_safe_hides_secret():
    cfg = RouterConfig(azure_api_key="super-secret")
    assert "super-secret" not in json.dumps(cfg.safe()) and "super-secret" not in repr(cfg)
    assert cfg.safe()["azure_api_key_set"] is True


def test_invalid_config_message_has_no_value():
    with pytest.raises(ValueError) as e:
        RouterConfig(max_tokens="secret-looking-value")
    assert "secret-looking-value" not in str(e.value)


# ---- KnownPHI.from_request

def test_from_request_maps_aliases_case_insensitive():
    phi = KnownPHI.from_request({"FirstName": "Abhinav", "GIVENNAME": "Kumar", "FamilyName": "Rao",
                                 "BirthDate": "1980-03-14", "UHID": "HYD-1", "Mobile": "81056 74887",
                                 "Email": "a@b.com", "unknown": "x", "lastname": " "})
    assert (phi.first_name, phi.given_name, phi.last_name, phi.mrn, phi.phone, phi.email) == \
        ("Abhinav", "Kumar", "Rao", "HYD-1", "81056 74887", "a@b.com")
    assert phi.dob.isoformat() == "1980-03-14"


def test_from_request_blank_is_none_and_field_map_extends():
    phi = KnownPHI.from_request({"first_name": "", "pt_cell": "8105674887"}, {"pt_cell": "phone"})
    assert phi.first_name is None and phi.phone == "8105674887"


def test_knownphi_repr_hides_values():
    assert "Abhinav" not in repr(KnownPHI(first_name="Abhinav"))


# ---- pricing

PRICES = {"gpt-4o": {"input": 2.5, "cached": 1.25, "output": 10},
          "gpt-4o-mini": {"input": 0.15, "output": 0.6},
          "claude-sonnet-4-5": {"input": 3, "cached": 0.3, "cache_write": 3.75, "output": 15}}


def test_cost_formula_with_cache():
    cfg = RouterConfig(prices=PRICES)
    u = Usage(input_tokens=1000, cached_tokens=200, cache_write_tokens=100, output_tokens=50, total_tokens=1050)
    cost = compute_cost(u, cfg, "claude-sonnet-4-5")
    expected = (700 * 3 + 200 * 0.3 + 100 * 3.75 + 50 * 15) / 1e6
    assert cost.usd == round(expected, 6) and cost.note is None


def test_price_lookup_order_reported_then_map_then_name():
    cfg = RouterConfig(prices=PRICES, deployments={"prod-coding": "gpt-4o-mini"})
    assert find_price(cfg, "prod-coding", "gpt-4o-2024-08-06")[0] == "gpt-4o"   # reported, longest prefix
    assert find_price(cfg, "prod-coding", None)[0] == "gpt-4o-mini"             # deployments map
    assert find_price(cfg, "gpt-4o-mini-eu", None)[0] == "gpt-4o-mini"          # longest prefix of name


def test_no_price_is_not_an_error():
    cost = compute_cost(Usage(input_tokens=5), RouterConfig(), "mystery")
    assert cost.usd is None and cost.note == "no price for mystery"


# ---- http

def test_classify():
    assert classify(401, None, "")[0] == "auth_error"
    assert classify(403, None, "")[0] == "auth_error"
    assert classify(404, None, "")[0] == "not_deployed"
    assert classify(400, None, '{"error":{"code":"DeploymentNotFound"}}')[0] == "not_deployed"
    assert classify(400, None, "content_filter triggered") == ("bad_request", {"content_filter": True})
    assert classify(400, None, "bad")[0] == "bad_request"


def test_retry_wait_honours_headers_and_caps():
    assert retry_wait(httpx.Response(429, headers={"retry-after": "2"}), 0) == 2
    assert retry_wait(httpx.Response(429, headers={"retry-after-ms": "1500"}), 0) == 1.5
    assert retry_wait(httpx.Response(429, headers={"retry-after": "999"}), 0) == 30
    assert 0.375 <= retry_wait(None, 0) <= 0.625
    assert retry_wait(None, 10) <= 10


def _http(handler, **kw):
    waits = []
    cfg = RouterConfig(azure_endpoint="https://x/", **kw)
    return Http(cfg, transport=httpx.MockTransport(handler), sleep=waits.append), waits


def test_retries_then_success():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, json={"ok": 1})
    http, waits = _http(handler)
    out = http.post_json("https://x/a", {}, {})
    assert out.ok and out.attempts == 3 and len(waits) == 2


def test_never_retries_other_4xx():
    http, waits = _http(lambda req: httpx.Response(401, json={"error": {"message": "no"}}))
    out = http.post_json("https://x/a", {}, {})
    assert out.kind == "auth_error" and out.attempts == 1 and not waits


def test_network_error_becomes_unreachable():
    def handler(req):
        raise httpx.ConnectError("down")
    http, waits = _http(handler, max_retries=2)
    out = http.post_json("https://x/a", {}, {})
    assert out.kind == "unreachable" and out.attempts == 3 and out.status is None


def test_underscore_keys_are_notes():
    cfg = RouterConfig(_note="x", azure_endpoint="https://e/", redaction={"_why": "y", "enabled": False})
    assert cfg.azure_endpoint == "https://e/" and cfg.redaction.enabled is False
    with pytest.raises(ValueError):
        RouterConfig(note="not a note")


def test_example_config_loads():
    from pathlib import Path
    cfg = RouterConfig.load(Path(__file__).resolve().parents[1] / "router_config.example.json")
    assert cfg.auth_method == "api_key" and "gpt-4o" in cfg.prices


@pytest.mark.parametrize("given", ["https://res.services.ai.azure.com", "https://res.services.ai.azure.com/",
                                   "https://res.services.ai.azure.com/openai/v1", "https://res.services.ai.azure.com/openai/v1/",
                                   "https://res.services.ai.azure.com/anthropic/v1"])
def test_an_endpoint_copied_with_its_api_path_is_the_resource(given):
    from model_router import RouterConfig
    assert RouterConfig(azure_endpoint=given).azure_endpoint.rstrip("/") == "https://res.services.ai.azure.com"
