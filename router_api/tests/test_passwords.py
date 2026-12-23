import re

import httpx
import pytest
from fastapi.testclient import TestClient

from model_router import ModelRouter, RouterConfig
from router_api import create_app
from router_api.passwords import find, hash_password, main, parse_passwords
from router_api.settings import ApiSettings

ALICE = "alice-access-pass-1"
TEAM = "coding-team-pass-22"


@pytest.fixture
def client():
    router = ModelRouter(RouterConfig(azure_endpoint="https://r.services.ai.azure.com/", azure_api_key="a"),
                         transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    settings = ApiSettings(passwords={"alice": hash_password(ALICE), "coding-team": hash_password(TEAM)})
    with TestClient(create_app(router, settings)) as c:
        yield c


def test_hash_is_salted_and_checks():
    a, b = hash_password(ALICE), hash_password(ALICE)
    assert a != b and ALICE not in a
    assert find(ALICE, {"x": a}) == "x" and find("wrong-password-xx", {"x": a}) is None and find("", {"x": a}) is None


def test_password_works_like_a_key(client, caplog):
    caplog.set_level("INFO", logger="model_router.api")
    assert client.post("/v1/redact", json={"text": "x"}, headers={"X-API-Key": ALICE}).status_code == 200
    assert client.post("/v1/redact", json={"text": "x"}, headers={"X-API-Key": TEAM}).status_code == 200
    assert client.post("/v1/redact", json={"text": "x"}, headers={"X-API-Key": "nope-nope-nope-1"}).status_code == 401
    logged = caplog.text
    assert "password:alice POST /v1/redact" in logged and "password:coding-team" in logged and ALICE not in logged


def test_swagger_login_with_password(client):
    assert client.get("/docs", auth=("anything", ALICE)).status_code == 200
    assert client.get("/docs", auth=("alice", "wrong-password-xx")).status_code == 401
    assert client.post("/v1/redact", json={"text": "x"}, auth=("anything", TEAM)).status_code == 200


def test_starts_with_passwords_only(monkeypatch):
    monkeypatch.setenv("INCLUSION_API_PASSWORDS", f"alice={hash_password(ALICE)}, team={hash_password(TEAM)}")
    s = ApiSettings.from_env("INCLUSION_API_")
    s.check()
    assert set(s.passwords) == {"alice", "team"} and s.api_keys == ()


@pytest.mark.parametrize("raw,message", [
    ("alice", "entry 1: expected label=hash"),
    ("alice=plaintext", "entry 1 (alice): not a password hash"),
    ("bad name=sha256.a.b", "entry 1: expected label=hash"),
])
def test_bad_entries_refused_without_echo(raw, message, monkeypatch):
    with pytest.raises(ValueError, match=re.escape(message)):
        parse_passwords(raw)
    monkeypatch.setenv("MODEL_ROUTER_API_PASSWORDS", raw)
    with pytest.raises(RuntimeError, match="MODEL_ROUTER_API_PASSWORDS"):
        ApiSettings.from_env()


def test_cli_prints_password_and_entry(capsys):
    assert main(["new", "alice"]) == 0
    out = capsys.readouterr().out.splitlines()
    password, entry = out[1].strip(), out[-1].strip()
    label, _, stored = entry.partition("=")
    assert label == "alice" and len(password) >= 16 and find(password, parse_passwords(entry)) == "alice"
    main(["new", "team", "--service", "inclusion-api", "--password", TEAM])
    assert "INCLUSION_API_PASSWORDS" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["new", "team", "--password", "short"])


def test_the_ui_password_works_only_when_ui_login_is_on(monkeypatch):
    import router_api.security as security
    monkeypatch.setattr(security, "UI_PASSWORD_HASH", hash_password("shared-ui-password-1"))
    assert security.caller("shared-ui-password-1", ApiSettings(ui_login=True)) == "password:ui"
    assert security.caller("shared-ui-password-1", ApiSettings()) is None
    assert security.caller("shared-ui-password-2", ApiSettings(ui_login=True)) is None


def test_ui_login_is_on_by_default_and_can_be_turned_off(monkeypatch):
    assert ApiSettings.from_env().ui_login
    monkeypatch.setenv("INCLUSION_API_UI_LOGIN", "false")
    assert not ApiSettings.from_env("INCLUSION_API_").ui_login
