import json

import httpx
import pytest
from fastapi.testclient import TestClient

from model_router import ModelRouter, RouterConfig
from inclusion_api import create_app
from router_api.settings import ApiSettings

KEY = "i" * 32
H = {"X-API-Key": KEY}
ENDPOINT = "https://res.services.ai.azure.com/"
PATIENT = {"patient_name": "Maria J. Gonzalez", "dob": "03/14/1980"}
NOTE = "Retrieve records for Maria Gonzalez DOB 03/14/1980, DOS 01/01/2026 - 12/31/2026, HEDIS CDC."
SOP = {"title": "Retrieval SOP v3", "content": "2.1 Include lab results within the DOS range. "
                                                "4.2 Exclude billing statements."}
CANDIDATES = [{"id": "DocumentReference/MRN48213-101", "title": "Lab report", "date": "2026-10-02"},
              {"id": "DocumentReference/MRN48213-102", "title": "Billing statement", "date": "2026-10-02"},
              {"id": "DocumentReference/MRN48213-103", "title": "Fax cover sheet"}]


def decision(inclusion=None, exclusion=None, needs_review=None):
    return {"inclusion": inclusion or [], "exclusion": exclusion or [], "needs_review": needs_review or []}


def rule(doc_type, labels, ref="Retrieval SOP v3 2.1"):
    return {"document_type": doc_type, "date_from": "2026-01-01", "date_to": "2026-12-31",
            "reason": "SOP rule", "sop_reference": ref, "candidates": labels}


class Azure:
    def __init__(self):
        self.bodies, self.answer = [], decision()

    def __call__(self, request):
        self.bodies.append(json.loads(request.content) if request.content else None)
        return httpx.Response(200, json={"model": "gpt-4o", "choices": [{"message": {
            "content": json.dumps(self.answer)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 120}})


@pytest.fixture
def azure():
    return Azure()


@pytest.fixture
def client(azure):
    cfg = RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a", max_retries=0,
                       prices={"gpt-4o": {"input": 2.5, "output": 10}})
    router = ModelRouter(cfg, transport=httpx.MockTransport(azure), sleep=lambda s: None)
    with TestClient(create_app(router, ApiSettings(api_keys=(KEY,), max_file_mb=0.01))) as c:
        yield c


def test_needs_key_and_docs_login(client):
    assert client.post("/v1/inclusion-exclusion", json={}).status_code == 401
    assert client.get("/v1/inclusion-exclusion/x").status_code == 401
    assert client.get("/docs").status_code == 401
    assert client.get("/docs", auth=("u", KEY)).status_code == 200


def test_maps_labels_back_to_ids_and_flags_the_rest(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["D1", "d9"])],
                            exclusion=[rule("Billing statements", ["D2"], "Retrieval SOP v3 4.2")],
                            needs_review=["Is a fax cover sheet part of the record?"])
    r = client.post("/v1/inclusion-exclusion", headers=H, json={
        **PATIENT, "service_note": NOTE, "sops": [SOP], "candidates": CANDIDATES, "phi": {"firstname": "Maria"}}).json()
    assert r["ok"] and r["model"] == "gpt-4o" and r["cost"]["usd"] > 0
    assert r["inclusion"][0]["candidate_ids"] == ["DocumentReference/MRN48213-101"]
    assert r["exclusion"][0]["candidate_ids"] == ["DocumentReference/MRN48213-102"]
    assert r["unassigned_ids"] == ["DocumentReference/MRN48213-103"] and r["conflicting_ids"] == []
    assert r["needs_review"] == ["Is a fax cover sheet part of the record?"]


def test_sends_labels_not_ids_and_redacts_the_note_not_the_sop(client, azure):
    client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP],
                                                            "candidates": CANDIDATES})
    sent = json.dumps(azure.bodies[0])
    assert "MRN48213" not in sent and "D1 | Lab report | 2026-10-02" in sent
    assert "Gonzalez" not in sent and "03/14/1980" not in sent and "01/01/2026" in sent
    assert "4.2 Exclude billing statements." in sent
    assert azure.bodies[0]["response_format"]["json_schema"]["name"] == "Decision"


def test_conflicts_are_removed_from_both_lists(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["D1", "D2"])], exclusion=[rule("Billing", ["D2"])])
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP],
                                                                "candidates": CANDIDATES}).json()
    assert r["conflicting_ids"] == ["DocumentReference/MRN48213-102"]
    assert r["inclusion"][0]["candidate_ids"] == ["DocumentReference/MRN48213-101"]
    assert r["exclusion"][0]["candidate_ids"] == []


def test_without_candidates_returns_types(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", [])])
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP]}).json()
    assert r["inclusion"][0]["document_type"] == "Lab results" and r["unassigned_ids"] == []
    assert "No documents are listed" in json.dumps(azure.bodies[0])


def test_model_choice(client, azure, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_MODEL", "gpt-4.1")
    client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP]})
    client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP], "model": "gpt-5"})
    assert [b["model"] for b in azure.bodies] == ["gpt-4.1", "gpt-5"]


def test_model_failure_is_ok_false(client, azure):
    azure.answer = {"inclusion": "not a list"}
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP]}).json()
    assert r["ok"] is False and r["error"]["kind"] == "format" and r["inclusion"] == []


def test_sop_required(client):
    assert client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": []}).status_code == 422


def test_files_route(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["D1"])])
    r = client.post("/v1/inclusion-exclusion/files", headers=H,
                    files=[("sops", ("sop.txt", SOP["content"].encode(), "text/plain")),
                           ("service_note_file", ("note.txt", NOTE.encode(), "text/plain"))],
                    data={"candidates": json.dumps(CANDIDATES[:1]), **PATIENT}).json()
    sent = json.dumps(azure.bodies[0])
    assert r["ok"] and r["inclusion"][0]["candidate_ids"] == ["DocumentReference/MRN48213-101"]
    assert "Gonzalez" not in sent and '"sop.txt"' in sent.replace('\\"', '"')


@pytest.mark.parametrize("data,files,code", [
    ({**PATIENT}, [("sops", ("sop.txt", b"rule", "text/plain"))], 422),
    ({**PATIENT, "service_note": "x", "candidates": "[{\"title\": 1}]"}, [("sops", ("sop.txt", b"rule", "text/plain"))], 422),
    ({**PATIENT, "service_note": "x", "candidates": "nope"}, [("sops", ("sop.txt", b"rule", "text/plain"))], 422),
    ({**PATIENT, "service_note": "x"}, [("sops", ("sop.exe", b"MZ", "application/octet-stream"))], 415),
])
def test_files_route_errors(client, data, files, code):
    assert client.post("/v1/inclusion-exclusion/files", headers=H, data=data, files=files).status_code == code


def test_own_keys_from_env(monkeypatch):
    monkeypatch.setenv("INCLUSION_API_KEYS", KEY)
    monkeypatch.setenv("MODEL_ROUTER_API_KEYS", "m" * 32)
    s = ApiSettings.from_env("INCLUSION_API_", port=8081)
    assert s.api_keys == (KEY,) and s.port == 8081
    with pytest.raises(RuntimeError, match="INCLUSION_API_KEYS"):
        ApiSettings(prefix="INCLUSION_API_").check()


# ---- patient name and DOB

from datetime import date  # noqa: E402

from inclusion_api.decide import age_text, name_parts  # noqa: E402


@pytest.mark.parametrize("full,parts", [
    ("Maria J. Gonzalez", {"first_name": "Maria", "last_name": "Gonzalez"}),
    ("GONZALEZ, MARIA J", {"first_name": "MARIA", "last_name": "GONZALEZ"}),
    ("Maria Elena Gonzalez", {"first_name": "Maria", "given_name": "Elena", "last_name": "Gonzalez"}),
    ("Gonzalez", {"last_name": "Gonzalez"}),
])
def test_name_parts(full, parts):
    assert name_parts(full) == parts


def test_age_text():
    assert age_text(date(1980, 3, 14), date(2026, 3, 13)) == "45"
    assert age_text(date(1980, 3, 14), date(2026, 3, 14)) == "46"
    assert age_text(date(1930, 1, 1), date(2026, 1, 1)) == "90 or older"


def test_name_and_dob_redacted_everywhere_age_sent(client, azure):
    note = "Records for GONZALEZ, MARIA (born 1980-03-14). Pt Maria seen by Dr. Okafor."
    client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": note, "sops": [SOP],
                                                            "candidates": CANDIDATES})
    sent = json.dumps(azure.bodies[0])
    assert "Gonzalez" not in sent.title() and "Maria" not in sent.title()
    assert "1980" not in sent and "03/14" not in sent
    assert "Patient: [NAME_1], age " in sent


@pytest.mark.parametrize("dob,message", [("14th of never", "dob: use"), ("2999-01-01", "dob: in the future")])
def test_bad_dob(client, azure, dob, message):
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "dob": dob, "service_note": NOTE,
                                                                "sops": [SOP]})
    assert r.status_code == 422 and message in r.text and azure.bodies == []


def test_patient_fields_required(client):
    r = client.post("/v1/inclusion-exclusion", headers=H, json={"service_note": NOTE, "sops": [SOP]})
    assert r.status_code == 422 and {e["loc"][-1] for e in r.json()["detail"]} == {"patient_name", "dob"}


def test_several_sops(client, azure):
    sops = [SOP, {"title": "General SOP", "content": "1.1 Exclude duplicates."}]
    client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": sops})
    sent = json.dumps(azure.bodies[0])
    assert "Retrieval SOP v3" in sent and "General SOP" in sent and "1.1 Exclude duplicates." in sent


# ---- answers by request ID

def test_get_answer_by_request_id_with_usage(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["D1"])])
    body = {**PATIENT, "service_note": NOTE, "sops": [SOP], "candidates": CANDIDATES, "request_id": "REQ-2026-000123"}
    first = client.post("/v1/inclusion-exclusion", headers=H, json=body)
    assert first.json()["request_id"] == "REQ-2026-000123" and first.headers["x-request-id"] == "REQ-2026-000123"
    got = client.get("/v1/inclusion-exclusion/REQ-2026-000123", headers=H).json()
    assert got == first.json()
    assert got["usage"]["total_tokens"] == 1020 and got["calls"] == 1 and got["total_usage"]["total_tokens"] == 1020
    assert got["inclusion"][0]["candidate_ids"] == ["DocumentReference/MRN48213-101"]
    second = client.post("/v1/inclusion-exclusion", headers=H, json=body).json()
    assert second["calls"] == 2 and second["total_usage"]["total_tokens"] == 2040 and second["usage"]["total_tokens"] == 1020
    assert second["total_cost"]["usd"] == round(2 * (900 * 2.5 + 120 * 10) / 1e6, 6)
    assert client.get("/v1/inclusion-exclusion/REQ-2026-000123", headers=H).json()["calls"] == 2
    assert client.get("/v1/inclusion-exclusion/unknown", headers=H).status_code == 404
    assert client.get("/v1/inclusion-exclusion/REQ-2026-000123").status_code == 401


def test_request_id_from_header_or_generated(client):
    r = client.post("/v1/inclusion-exclusion", headers={**H, "X-Request-ID": "hdr-1"},
                    json={**PATIENT, "service_note": NOTE, "sops": [SOP]})
    assert r.json()["request_id"] == "hdr-1"
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP]})
    generated = r.json()["request_id"]
    assert len(generated) == 36 and client.get(f"/v1/inclusion-exclusion/{generated}", headers=H).status_code == 200
    bad = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP],
                                                                   "request_id": "has spaces"})
    assert bad.status_code == 422


def test_only_connection_post_and_get(client):
    spec = client.get("/openapi.json", auth=("u", KEY)).json()
    assert sorted((path, m) for path, ms in spec["paths"].items() for m in ms) == [
        ("/v1/connection", "get"), ("/v1/inclusion-exclusion", "post"), ("/v1/inclusion-exclusion/files", "post"),
        ("/v1/inclusion-exclusion/{request_id}", "get")]
    assert client.get("/v1/connection", headers=H).status_code == 200
    assert client.get("/v1/usage", headers=H).status_code == 404
    assert client.get("/v1/deployments/gpt-4o", headers=H).status_code == 404


def test_usage_file(azure, tmp_path):
    log = tmp_path / "usage.jsonl"
    router = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a"), transport=httpx.MockTransport(azure))
    with TestClient(create_app(router, ApiSettings(api_keys=(KEY,), usage_log=str(log)))) as c:
        c.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP],
                                                           "request_id": "R1"})
    line = json.loads(log.read_text().splitlines()[0])
    assert line["request_id"] == "R1" and line["total_tokens"] == 1020 and "Gonzalez" not in log.read_text()


def test_password_callers_see_only_their_own_answers(azure):
    from router_api.passwords import hash_password
    router = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a"), transport=httpx.MockTransport(azure))
    settings = ApiSettings(api_keys=(KEY,), passwords={"alice": hash_password("alice-password-123"),
                                                       "bob": hash_password("bob-password-12345")})
    with TestClient(create_app(router, settings)) as c:
        body = {**PATIENT, "service_note": NOTE, "sops": [SOP], "request_id": "R-A"}
        c.post("/v1/inclusion-exclusion", headers={"X-API-Key": "alice-password-123"}, json=body)
        assert c.get("/v1/inclusion-exclusion/R-A", headers={"X-API-Key": "alice-password-123"}).status_code == 200
        assert c.get("/v1/inclusion-exclusion/R-A", headers={"X-API-Key": "bob-password-12345"}).status_code == 404
        assert c.get("/v1/inclusion-exclusion/R-A", headers=H).status_code == 200
