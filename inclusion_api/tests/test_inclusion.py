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
PATIENT = {"request_type": "fhir", "patient_name": "Maria J. Gonzalez", "dob": "03/14/1980"}
NOTE = "Retrieve records for Maria Gonzalez DOB 03/14/1980, DOS 01/01/2026 - 12/31/2026, HEDIS CDC."
SOP = {"title": "Retrieval SOP v3", "content": "2.1 Include lab results within the DOS range. "
                                                "4.2 Exclude billing statements."}
CANDIDATES = [{"id": "DocumentReference/MRN48213-101", "title": "Lab report", "date": "2026-10-02"},
              {"id": "DocumentReference/MRN48213-102", "title": "Billing statement", "date": "2026-10-02"},
              {"id": "DocumentReference/MRN48213-103", "title": "Fax cover sheet"}]


def decision(inclusion=None, exclusion=None, needs_review=None):
    return {"dos_source": "service_note", "dos_from": "2026-01-01", "dos_to": "2026-12-31", "dos_dates": [],
            "rules": [{**r, "decision": "include"} for r in inclusion or []]
            + [{**r, "decision": "exclude"} for r in exclusion or []], "needs_review": needs_review or []}


def rule(doc_type, labels, ref="Retrieval SOP v3 2.1", codes=(), label=None):
    return {"document_type": doc_type, "type_label": label, "dos_from": "2026-01-01", "dos_to": "2026-12-31", "dos_dates": [],
            "reason": "SOP rule", "sop_reference": ref, "candidates": labels, "loinc_codes": [{"code": c, "name": "n"} for c in codes]}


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
    assert r["inclusion"][0]["files"] == ["DocumentReference/MRN48213-101"]
    assert r["exclusion"][0]["files"] == ["DocumentReference/MRN48213-102"]
    assert r["unassigned_ids"] == ["DocumentReference/MRN48213-103"] and r["conflicting_ids"] == []
    assert r["needs_review"] == ["Is a fax cover sheet part of the record?"]


def test_sends_labels_not_ids_and_redacts_the_note_not_the_sop(client, azure):
    client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP],
                                                            "candidates": CANDIDATES})
    sent = json.dumps(azure.bodies[0])
    assert "MRN48213" not in sent and "D1 | Lab report | 2026-10-02" in sent
    assert "Gonzalez" not in sent and "03/14/1980" not in sent and "01/01/2026" in sent
    assert "4.2 Exclude billing statements." in sent
    assert azure.bodies[0]["response_format"]["json_schema"]["name"] == "FhirDecision"


def test_conflicts_are_removed_from_both_lists(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["D1", "D2"])], exclusion=[rule("Billing", ["D2"])])
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP],
                                                                "candidates": CANDIDATES}).json()
    assert r["conflicting_ids"] == ["DocumentReference/MRN48213-102"]
    assert r["inclusion"][0]["files"] == ["DocumentReference/MRN48213-101"]
    assert r["exclusion"] == []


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
    azure.answer = {"rules": "not a list"}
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
    assert r["ok"] and r["inclusion"][0]["files"] == ["DocumentReference/MRN48213-101"]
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

from inclusion_api.decide import age_text, lookback_range, name_parts, parse_lookback, valid_loinc  # noqa: E402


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


def test_patient_is_optional_and_request_type_is_not(client, azure):
    r = client.post("/v1/inclusion-exclusion", headers=H, json={"service_note": NOTE, "sops": [SOP]})
    assert r.status_code == 422 and {e["loc"][-1] for e in r.json()["detail"]} == {"request_type"}
    r = client.post("/v1/inclusion-exclusion", headers=H,
                    json={"request_type": "fhir", "service_note": NOTE, "sops": [SOP]}).json()
    assert r["ok"] and "Patient: not given" in json.dumps(azure.bodies[0])


def test_names_in_phi_are_used_without_patient_name(client, azure):
    for phi in ({"firstname": "Zyqwen", "lastname": "Bralto", "dob": "1980-03-14"}, {"name": "Zyqwen Bralto"}):
        client.post("/v1/inclusion-exclusion", headers=H, json={
            "request_type": "fhir", "service_note": "chart of zyqwen bralto", "sops": [SOP], "phi": phi})
    sent = json.dumps(azure.bodies)
    assert "zyqwen" not in sent.lower() and "bralto" not in sent.lower()
    assert "age " in azure.bodies[0]["messages"][-1]["content"]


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
    assert got["inclusion"][0]["files"] == ["DocumentReference/MRN48213-101"]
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


# ---- request types

def test_fhir_returns_files_and_checked_loinc_codes(client, azure):
    sop = {"title": "SOP", "content": "Include HbA1c labs, LOINC 4548-4. Exclude billing."}
    azure.answer = decision(inclusion=[rule("Lab results", ["D1"], codes=["4548-4", "11502-2", "11502-3", "lab"])],
                            exclusion=[rule("Billing", ["D2"], codes=["18842-5"])])
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [sop],
                                                                "candidates": CANDIDATES, "tabs": ["Ignored"]}).json()
    assert r["request_type"] == "fhir"
    assert all(x["files"] == ["DocumentReference/MRN48213-101"] and "tab_name" not in x for x in r["inclusion"])
    assert [(c["code"], c["source"]) for c in (x["loinc"] for x in r["inclusion"])] == [("4548-4", "sop"), ("11502-2", "model")]
    assert {x["document_type"] for x in r["inclusion"]} == {"Lab report"} and "Ignored" not in json.dumps(azure.bodies[0])


BROWSER = {**PATIENT, "request_type": "browser", "service_note": NOTE, "sops": [SOP]}


def test_browser_picks_from_the_tabs(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["T1", "T3", "T9"])],
                            exclusion=[rule("Billing", ["T2", "T3"])])
    for r in azure.answer["rules"]:
        del r["loinc_codes"]
    tabs = ["Lab Results", "Billing", {"name": "Documents", "description": "Scans"}, "Allergies"]
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**BROWSER, "tabs": tabs}).json()
    assert [x["tab_name"] for x in r["inclusion"]] == ["Lab Results", "Documents"] and r["conflicting_ids"] == []
    assert "loinc" not in r["inclusion"][0] and "files" not in r["inclusion"][0]
    assert [x["tab_name"] for x in r["exclusion"]] == ["Billing"] and r["unassigned_ids"] == ["Allergies"]
    sent = json.dumps(azure.bodies[0])
    assert "T3 | Documents | Scans" in sent
    assert "loinc" not in sent.lower()


def test_browser_without_tabs_gives_document_types(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", [])])
    del azure.answer["rules"][0]["loinc_codes"]
    r = client.post("/v1/inclusion-exclusion", headers=H, json=BROWSER).json()
    assert r["ok"] and [(x["document_type"], x["tab_name"]) for x in r["inclusion"]] == [("Lab results", None)]
    assert "No tabs are listed" in json.dumps(azure.bodies[0])


def test_browser_files_route(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["T1"])])
    del azure.answer["rules"][0]["loinc_codes"]
    data = {"request_type": "browser", "service_note": NOTE, "tabs": '["Labs", "Billing"]'}
    files = [("sops", ("sop.txt", b"Include labs", "text/plain"))]
    assert client.post("/v1/inclusion-exclusion/files", headers=H, data=data,
                       files=files).json()["inclusion"][0]["tab_name"] == "Labs"
    for bad in ({"tabs": "[1]"}, {"request_type": "fax"}):
        assert client.post("/v1/inclusion-exclusion/files", headers=H, data={**data, **bad}, files=files).status_code == 422


@pytest.mark.parametrize("code,ok", [("4548-4", True), ("11502-2", True), ("18842-5", True), ("11506-3", True),
                                     ("4548-5", False), ("HbA1c", False), ("", False)])
def test_loinc_check_digit(code, ok):
    assert valid_loinc(code) is ok


def test_swagger_examples_are_accepted(client):
    spec = client.get("/openapi.json", auth=("u", KEY)).json()
    body = spec["paths"]["/v1/inclusion-exclusion"]["post"]["requestBody"]["content"]["application/json"]
    assert set(body["examples"]) == {"fhir", "browser"}
    for example in body["examples"].values():
        assert client.post("/v1/inclusion-exclusion", headers=H, json=example["value"]).status_code == 200


def test_dos_range_or_list(client, azure):
    azure.answer = decision(inclusion=[rule("Lab results", ["D1"])])
    body = {**PATIENT, "service_note": NOTE, "sops": [SOP], "candidates": CANDIDATES}
    r = client.post("/v1/inclusion-exclusion", headers=H, json=body).json()
    for part in (r, r["inclusion"][0]):
        assert part["dos"] == {"from": "2026-01-01", "to": "2026-12-31"} and part["dos_list"] is None
    listed = {"dos_from": None, "dos_to": None, "dos_dates": ["2026-03-05", "2026-04-10"]}
    azure.answer = decision(inclusion=[{**rule("Lab results", ["D1"]), **listed}]) | listed
    r = client.post("/v1/inclusion-exclusion", headers=H,
                    json={**body, "service_note": "Records for Maria Gonzalez, DOS 03/05/2026, 04/10/2026"}).json()
    assert r["dos_list"] == r["inclusion"][0]["dos_list"] == ["2026-03-05", "2026-04-10"] and r["dos"] is None
    assert "DOS 03/05/2026, 04/10/2026" in json.dumps(azure.bodies[-1])


# ---- look-back years by request type

def test_lookback_years():
    assert parse_lookback("fhir=2, browser = 3") == {"fhir": 2, "browser": 3} and parse_lookback("") == {}
    assert lookback_range(3, date(2026, 12, 22)) == ("2023-12-22", "2026-12-22")
    assert lookback_range(3, date(2028, 2, 29)) == ("2025-02-28", "2028-02-29")
    assert lookback_range(None) is None
    for bad in ("fhir", "fhir=0", "fhir=two", "fax=2"):
        with pytest.raises(ValueError):
            parse_lookback(bad)


@pytest.mark.parametrize("request_type,years", [("fhir", 2), ("browser", 3)])
def test_lookback_used_only_when_the_note_has_no_dates(azure, monkeypatch, request_type, years):
    monkeypatch.setenv("INCLUSION_API_LOOKBACK_YEARS", "fhir=2,browser=3")
    router = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a"), transport=httpx.MockTransport(azure))
    body = {**PATIENT, "request_type": request_type, "service_note": "All records for Maria Gonzalez", "sops": [SOP]}
    with TestClient(create_app(router, ApiSettings(api_keys=(KEY,)))) as c:
        azure.answer = decision() | {"dos_source": "request_type"}
        r = c.post("/v1/inclusion-exclusion", headers=H, json=body).json()
        today = date.today()
        assert (r["dos_source"], r["dos"]["to"]) == ("request_type", today.isoformat())
        assert r["dos"]["from"].startswith(str(today.year - years)) and f"dos_from {r['dos']['from']}" in json.dumps(azure.bodies[0])
        azure.answer = decision()
        r = c.post("/v1/inclusion-exclusion", headers=H, json={**body, "service_note": NOTE}).json()
        assert (r["dos_source"], r["dos"]["from"]) == ("service_note", "2026-01-01")


def test_bad_lookback_setting_stops_the_service(monkeypatch):
    monkeypatch.setenv("INCLUSION_API_LOOKBACK_YEARS", "fhir")
    with pytest.raises(RuntimeError, match="INCLUSION_API_LOOKBACK_YEARS"):
        create_app(object(), ApiSettings(api_keys=(KEY,)))


def test_request_type_without_configured_years_means_the_sop(client, azure):
    azure.answer = decision() | {"dos_source": "request_type"}
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT,
                                                                "service_note": "All records", "sops": [SOP]}).json()
    assert (r["dos_source"], r["dos"]["from"]) == ("sop", "2026-01-01")


@pytest.mark.parametrize("configured,source", [("fhir=2", "request_type"), ("", "none")])
def test_lookback_applies_when_the_model_leaves_dates_out(azure, monkeypatch, configured, source):
    monkeypatch.setenv("INCLUSION_API_LOOKBACK_YEARS", configured)
    router = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a"), transport=httpx.MockTransport(azure))
    blank = {"dos_from": None, "dos_to": None}
    azure.answer = decision(inclusion=[{**rule("Lab results", ["D1"]), **blank}]) | blank
    with TestClient(create_app(router, ApiSettings(api_keys=(KEY,)))) as c:
        r = c.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": "All records", "sops": [SOP],
                                                               "candidates": CANDIDATES}).json()
    assert r["dos_source"] == source
    assert r["dos"] == r["inclusion"][0]["dos"] and (r["dos"] or {}).get("to") == (
        date.today().isoformat() if configured else None)


def test_shows_the_exact_redacted_text_that_was_sent(client, azure):
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP],
                                                                "candidates": CANDIDATES, "restore_phi": True}).json()
    text = r["redaction"]["sent_text"]
    assert text == azure.bodies[0]["messages"][-1]["content"]
    assert "[NAME_1]" in text and "DOS 01/01/2026 - 12/31/2026" in text
    assert "Gonzalez" not in text and "03/14/1980" not in text and r["redaction"]["counts"]["name"] >= 1


def test_sent_text_on_a_failed_call(client, azure):
    azure.answer = {"rules": "not a list"}
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": NOTE, "sops": [SOP]}).json()
    assert r["ok"] is False and "[NAME_1]" in r["redaction"]["sent_text"]


@pytest.mark.parametrize("extra,column", [({"request_type": "fhir", "candidates": CANDIDATES}, "files"),
                                          ({"request_type": "browser", "tabs": ["Labs", "Billing"]}, "tab_name")])
def test_a_passed_list_limits_the_answer(client, azure, extra, column):
    label = "D1" if column == "files" else "T1"
    azure.answer = decision(inclusion=[rule("Lab results", [label]), rule("Operative notes", [])],
                            exclusion=[rule("Billing", [])])
    if column == "tab_name":
        for x in azure.answer["rules"]:
            del x["loinc_codes"]
    r = client.post("/v1/inclusion-exclusion", headers=H,
                    json={**PATIENT, "service_note": NOTE, "sops": [SOP], **extra}).json()
    assert [x["document_type"] for x in r["inclusion"]] == ["Lab report" if column == "files" else "Lab results"]
    assert r["inclusion"][0][column]
    assert r["exclusion"] == []


def test_document_types_limit_and_name_the_answer(client, azure):
    azure.answer = decision(inclusion=[rule("lab  REPORT", ["D1"]), rule("Operative notes", ["D3"])],
                            exclusion=[rule("Billing", ["D2"])])
    types = ["Lab report", "Billing", "Imaging"]
    body = {**PATIENT, "service_note": NOTE, "sops": [SOP], "document_types": types}
    r = client.post("/v1/inclusion-exclusion", headers=H, json=body).json()
    assert r["summary"] == {"included": ["Lab report"], "excluded": ["Billing"]}
    assert "not_found" not in r and r["unassigned_ids"] == ["Imaging"]
    assert "P1 | Lab report\nP2 | Billing\nP3 | Imaging" in r["redaction"]["sent_text"]
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**body, "candidates": CANDIDATES}).json()
    assert r["summary"] == {"included": ["Lab report", "Fax cover sheet"], "excluded": ["Billing statement"]}
    assert r["unassigned_ids"] == []
    form = {**PATIENT, "service_note": NOTE, "document_types": json.dumps(types)}
    files = [("sops", ("sop.txt", b"Include labs", "text/plain"))]
    r = client.post("/v1/inclusion-exclusion/files", headers=H, data=form, files=files).json()
    assert r["summary"]["included"] == ["Lab report"]
    assert client.post("/v1/inclusion-exclusion/files", headers=H, data={**form, "document_types": "[1]"},
                       files=files).status_code == 422


def test_measure_names_are_not_redacted(client):
    note = "Records for Maria Gonzalez, HEDIS CDC measure, HEDIS BCS-E"
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**PATIENT, "service_note": note, "sops": [SOP]}).json()
    assert "[NAME_1], HEDIS CDC measure, HEDIS BCS-E" in r["redaction"]["sent_text"]


def test_a_listed_type_without_a_tab_is_still_reported(client, azure):
    azure.answer = decision(inclusion=[rule("Labs", ["T1"])], exclusion=[rule("Imaging", [])])
    for x in azure.answer["rules"]:
        del x["loinc_codes"]
    r = client.post("/v1/inclusion-exclusion", headers=H, json={**BROWSER, "tabs": ["Lab Results"],
                                                                "document_types": ["Labs", "Imaging"]}).json()
    assert r["summary"] == {"included": ["Labs"], "excluded": ["Imaging"]} and r["exclusion"] == []


def test_names_come_from_candidates_then_document_types_then_the_sop(client, azure):
    azure.answer = decision(inclusion=[rule("Laboratory", ["D1"]), rule("Discharge summary", [])],
                            exclusion=[rule("Billing", ["D2"])])
    body = {**PATIENT, "service_note": NOTE, "sops": [SOP, SOP]}
    types = {"document_types": ["Laboratory", "Billing", "Discharge summary"]}
    names = {"candidates": ["HbA1c report", "Invoice"]}

    def ask(**extra):
        return client.post("/v1/inclusion-exclusion", headers=H, json={**body, **extra}).json()

    both = ask(**types, **names)
    assert both["summary"] == {"included": ["HbA1c report"], "excluded": ["Invoice"]}
    assert both["inclusion"][0]["files"] == ["HbA1c report"]
    assert ask(**types)["summary"] == {"included": ["Laboratory", "Discharge summary"], "excluded": ["Billing"]}
    assert ask()["summary"]["included"] == ["Laboratory", "Discharge summary"]


def test_browser_candidates_come_before_document_types(client, azure):
    azure.answer = decision(inclusion=[rule("Lab report", ["T1"]), rule("Discharge summary", [])],
                            exclusion=[rule("Invoice", [])])
    for x in azure.answer["rules"]:
        del x["loinc_codes"]
    r = client.post("/v1/inclusion-exclusion", headers=H, json={
        **BROWSER, "tabs": ["Labs"], "candidates": ["Lab report", "Invoice"], "document_types": ["Other"]}).json()
    assert r["summary"] == {"included": ["Lab report"], "excluded": ["Invoice"]}
    assert r["inclusion"][0]["tab_name"] == "Labs"
    assert "Other" not in r["redaction"]["sent_text"]


@pytest.mark.parametrize("extra", [{}, {"document_types": ["Lab results", "Imaging"]}])
def test_a_type_in_both_lists_goes_to_a_person(client, azure, extra):
    azure.answer = decision(inclusion=[rule("Lab results", []), rule("Imaging", [])], exclusion=[rule("imaging", [])])
    r = client.post("/v1/inclusion-exclusion", headers=H,
                    json={**PATIENT, "service_note": NOTE, "sops": [SOP], **extra}).json()
    assert r["summary"] == {"included": ["Lab results"], "excluded": []}
    assert r["conflicting_ids"] == ["Imaging"] and r["unassigned_ids"] == []


def test_type_labels_match_whatever_the_wording(client, azure):
    azure.answer = decision(inclusion=[rule("lab results with HbA1c", [], label="p1"), rule("discharge notes", [])],
                            exclusion=[rule("billing statements", [], label="P2")])
    r = client.post("/v1/inclusion-exclusion", headers=H, json={
        **PATIENT, "service_note": NOTE, "sops": [SOP], "document_types": ["Laboratory", "Invoice"]}).json()
    assert r["summary"] == {"included": ["Laboratory"], "excluded": ["Invoice"]}
