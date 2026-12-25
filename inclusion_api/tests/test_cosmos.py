"""Each patient's answer upserted to DocumentRequests, with a fake container in place of Cosmos."""
import httpx
import pytest
from fastapi.testclient import TestClient

from model_router import ModelRouter, RouterConfig
from inclusion_api.cosmos_store import CosmosConfigError, DocumentRequests, document_id
from inclusion_api.roi import EXAMPLE
from router_api.settings import ApiSettings
from test_inclusion import ENDPOINT, KEY, Azure, decision, plain_app

H = {"X-API-Key": KEY}
ROUTE = "/v1/inclusion-exclusion?format=full"


class Throttled(Exception):
    def __init__(self, status_code):
        super().__init__(f"status {status_code}")
        self.status_code = status_code


class Container:
    def __init__(self, fail=()):
        self.items, self.fail = {}, list(fail)

    def upsert_item(self, body):
        if self.fail:
            raise Throttled(self.fail.pop(0))
        self.items[body["id"]] = body
        return body


def app_client(container, partition_key="/requestId"):
    cfg = RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a", max_retries=0,
                       prices={"gpt-4o": {"input": 2.5, "output": 10}})
    azure = Azure()
    azure.answer = {**decision(inclusion=[]), "other_types": "include", "other_types_reason": "All records"}
    router = ModelRouter(cfg, transport=httpx.MockTransport(azure), sleep=lambda s: None)
    store = DocumentRequests(container, partition_key, "DocumentRequests", sleep=lambda s: None)
    return TestClient(plain_app(router, ApiSettings(api_keys=(KEY,)), cosmos=store))


def two_patients():
    second = {**EXAMPLE["patients"][0], "patientRef": "P/2", "firstName": "OTHER"}
    return {**EXAMPLE, "chaseId": "CH-1", "patients": [EXAMPLE["patients"][0], second]}


def test_one_document_per_patient():
    container = Container()
    with app_client(container) as c:
        r = c.post(ROUTE, headers=H, json=two_patients()).json()
    assert r["stored"]["container"] == "DocumentRequests" and r["stored"]["error"] is None
    assert r["stored"]["ids"] == list(container.items) == [document_id(p["requestId"]) for p in r["patients"]]
    doc = container.items[r["stored"]["ids"][1]]
    assert "/" not in doc["id"] and doc["patientRequestId"].endswith("P/2")
    assert (doc["requestId"], doc["chaseId"], doc["type"], doc["status"]) == (EXAMPLE["requestId"], "CH-1",
                                                                             "inclusion_exclusion", "ready")
    assert doc["documents"] and doc["botPayload"]["patient_fname"] == "OTHER" and doc["updatedAt"]


def test_a_retry_replaces_the_document():
    container = Container()
    with app_client(container) as c:
        c.post(ROUTE, headers=H, json=EXAMPLE)
        c.post(ROUTE, headers=H, json=EXAMPLE)
    assert len(container.items) == 1


def test_another_partition_key_path_is_filled_from_the_request_id():
    container = Container()
    with app_client(container, "/partition/key") as c:
        c.post(ROUTE, headers=H, json=EXAMPLE)
    (doc,) = container.items.values()
    assert doc["partition"]["key"] == EXAMPLE["requestId"]
    with app_client(container := Container(), "/chaseId") as c:
        c.post(ROUTE, headers=H, json={**EXAMPLE, "chaseId": "CH-7"})
    assert next(iter(container.items.values()))["chaseId"] == "CH-7"


def test_throttling_is_retried_and_other_errors_are_reported():
    container = Container(fail=[429, 503])
    with app_client(container) as c:
        r = c.post(ROUTE, headers=H, json=EXAMPLE).json()
    assert r["stored"]["error"] is None and len(container.items) == 1
    with app_client(Container(fail=[403])) as c:
        r = c.post(ROUTE, headers=H, json=EXAMPLE)
    assert r.status_code == 200 and r.json()["patients"][0]["ok"]
    assert r.json()["stored"] == {"container": "DocumentRequests", "ids": [],
                                  "error": "Throttled 403: could not write to DocumentRequests"}


def test_off_without_an_endpoint(monkeypatch):
    monkeypatch.delenv("INCLUSION_API_COSMOS_ENDPOINT", raising=False)
    assert DocumentRequests.from_env() is None


def test_settings_that_cannot_work_stop_the_start(monkeypatch):
    monkeypatch.setenv("INCLUSION_API_COSMOS_ENDPOINT", "https://acct.documents.azure.com:443/")
    monkeypatch.setenv("INCLUSION_API_COSMOS_IS_LOCAL", "false")
    monkeypatch.delenv("INCLUSION_API_COSMOS_MANAGED_IDENTITY_CLIENT_ID", raising=False)
    monkeypatch.delenv("MANAGED_IDENTITY_CLIENT_ID", raising=False)
    monkeypatch.delenv("INCLUSION_API_COSMOS_KEY", raising=False)
    with pytest.raises(CosmosConfigError, match="MANAGED_IDENTITY_CLIENT_ID"):
        DocumentRequests.from_env()
    with pytest.raises(CosmosConfigError, match="PARTITION_KEY"):
        DocumentRequests(Container(), "requestId", "DocumentRequests")


def test_azure_is_reached_only_at_the_first_write(monkeypatch):
    import inclusion_api.cosmos_store as cosmos
    calls = []
    monkeypatch.setattr(cosmos, "_connect", lambda *a, **k: calls.append((a, k)) or Container())
    monkeypatch.setenv("INCLUSION_API_COSMOS_ENDPOINT", "https://acct.documents.azure.com:443/")
    monkeypatch.delenv("INCLUSION_API_COSMOS_IS_LOCAL", raising=False)
    store = DocumentRequests.from_env()
    assert store.name == "DocumentRequests" and store.partition_key == "/requestId" and calls == []
    assert store.write([{"id": "a", "requestId": "R"}]) == (["a"], None)
    store.write([{"id": "b", "requestId": "R"}])
    (args, kwargs), = calls
    assert args[1:] == ("RemoteDownload", "DocumentRequests") and kwargs["is_local"] is True and kwargs["key"] == ""


def test_a_connection_failure_is_reported_not_raised():
    def unreachable():
        raise RuntimeError("no token")
    store = DocumentRequests(unreachable, "/requestId", "DocumentRequests")
    assert store.write([{"id": "a", "requestId": "R"}]) == ([], "RuntimeError: could not write to DocumentRequests")
