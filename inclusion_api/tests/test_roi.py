"""POST /v1/inclusion-exclusion (the ROI request) and the SOP folder."""
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from model_router import ModelRouter, RouterConfig
from inclusion_api.roi import EXAMPLE
from router_api.settings import ApiSettings
from test_inclusion import ENDPOINT, KEY, PLAIN, Azure, decision, plain_app, rule

H = {"X-API-Key": KEY}
ROUTE = "/v1/inclusion-exclusion"


@pytest.fixture
def azure():
    return Azure()


@pytest.fixture
def client(azure):
    cfg = RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a", max_retries=0,
                       prices={"gpt-4o": {"input": 2.5, "output": 10}})
    router = ModelRouter(cfg, transport=httpx.MockTransport(azure), sleep=lambda s: None)
    with TestClient(plain_app(router, ApiSettings(api_keys=(KEY,)))) as c:
        yield c


def ekg(dates=(), **extra):
    return {**rule("Electrocardiogram (EKG)", [], codes=("99999-9",)), "dos_from": None, "dos_to": None,
            "dos_dates": list(dates), "special_instructions": "Most recent 1 only", **extra}


def test_example_request_one_answer_per_patient(client, azure):
    azure.answer = decision(inclusion=[rule("Office/Clinic Note", [], codes=("11506-3",))])
    r = client.post(ROUTE, headers=H, json=EXAMPLE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["requestId"] == "1512394" and body["chaseId"] == "10402" and body["ehr"] == "33333333"
    patient = body["patients"][0]
    assert patient["patientRef"] == "P2" and patient["requestId"] == "1512394:P2" and patient["ok"]
    row = patient["inclusion"][0]
    # the Cerner master's code, not the model's
    assert row["documentType"] == "Office/Clinic Note" and row["loinc"] == {
        "code": "34108-1", "name": "Office/Clinic Note", "source": "sop"}
    assert row["dosFrom"] == "2026-01-01" and row["dosTo"] == "2026-12-31" and row["dosSpecificDate"] is None
    assert body["totalUsage"]["input_tokens"] == 900
    again = client.get("/v1/inclusion-exclusion/1512394:P2", headers=H).json()
    assert again["request_id"] == "1512394:P2"


def test_identifiers_stay_local_and_the_ehr_sops_are_sent(client, azure):
    client.post(ROUTE, headers=H, json=EXAMPLE)
    sent = json.dumps(azure.bodies[0])
    for value in ("MRN-0002", "MBR-0002", "1958-05-18", "FAC-0001", "10402", "user.02"):
        assert value not in sent
    assert "Request date range: 2025-01-01 to 2026-12-09" in sent
    assert "2025-01-10, 2025-04-09, 2025-07-10" in sent and "Client: Client A" in sent
    assert "general/retrieval-rules.md" in sent and "33333333/cerner-retrieval.md" in sent
    assert "666666666/" not in sent and "77777777/" not in sent


def test_special_instructions_and_one_row_per_specific_date(client, azure):
    azure.answer = decision(inclusion=[ekg(["2025-04-09", "2025-07-10"])])
    row1, row2 = client.post(ROUTE, headers=H, json=EXAMPLE).json()["patients"][0]["inclusion"]
    assert row1["specialInstructions"] == "Most recent 1 only"
    assert (row1["dosSpecificDate"], row2["dosSpecificDate"]) == ("2025-04-09", "2025-07-10")
    assert row1["dosFrom"] is None and row1["dosTo"] is None and row1["loinc"]["code"] == "11524-6"


def test_browser_rows_carry_tab_names(client, azure):
    azure.answer = decision(inclusion=[ekg(candidates=["T2"])])
    body = {**EXAMPLE, "retrievalType": "browser", "ehr": "elation", "tabs": ["Lab Results", "Cardiology"]}
    row = client.post(ROUTE, headers=H, json=body).json()["patients"][0]["inclusion"][0]
    assert row["tabName"] == "Cardiology" and row["documentType"] == "Electrocardiogram (EKG)" and row["loinc"] is None
    assert "general/retrieval-rules.md" in json.dumps(azure.bodies[0])


def test_unknown_ehr_and_no_sop_are_refused(client):
    r = client.post(ROUTE, headers=H, json={**EXAMPLE, "ehr": "epic"})
    assert r.status_code == 422 and "available: 33333333 (cerner), 666666666 (athena), 77777777 (elation)" in r.json()["detail"]
    r = client.post(ROUTE, headers=H, json={**EXAMPLE, "ehr": None})
    assert r.status_code == 422 and "give ehr" in r.text


def test_a_new_folder_is_a_new_ehr(client, azure, tmp_path, monkeypatch):
    (tmp_path / "general").mkdir()
    (tmp_path / "general" / "base.txt").write_text("Exclude invoices.")
    (tmp_path / "epic").mkdir()
    (tmp_path / "epic" / "ekg.md").write_text("Include the most recent EKG only.")
    (tmp_path / "epic" / "README.md").write_text("Not an SOP.")
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    assert client.post(ROUTE, headers=H, json={**EXAMPLE, "ehr": "Epic"}).status_code == 200
    sent = json.dumps(azure.bodies[0])
    assert "Exclude invoices." in sent and "most recent EKG only" in sent and "Not an SOP." not in sent


def test_ehr_on_the_plain_request(client, azure):
    r = client.post(PLAIN, headers=H, json={
        "request_type": "fhir", "ehr": "cerner", "service_note": "All records 2025."})
    assert r.status_code == 200, r.text
    assert "33333333/cerner-retrieval.md" in json.dumps(azure.bodies[0])


def test_the_master_names_the_types_and_excludes_without_the_model(client, azure):
    patient = client.post(ROUTE, headers=H, json=EXAMPLE).json()["patients"][0]
    sent = json.dumps(azure.bodies[0])
    # excluded types never reach the model; included ones go with the titles they cover
    assert "Emergency Department Note | covers: ED Note - Physician, ED Note - Provider" in sent
    assert "Consents, Authorizations and Forms" not in sent
    consent = next(r for r in patient["exclusion"] if r["documentType"] == "Consents, Authorizations and Forms")
    assert consent["reason"].startswith("Excluded by SOP: Consent Forms") and consent["loinc"]["code"] == "59284-0"
    assert consent["sopReference"] == "33333333/document_types.json"
    assert "Messages and Correspondence" in patient["summary"]["excluded"] and len(patient["summary"]["excluded"]) == 5


def test_emr_id_facility_and_the_sop_matrix_terms(client, azure):
    body = {**EXAMPLE, "ehr": "33333333", "facility": {"facilityId": "22222227"}, "billingType": "Billable",
            "requestType": "Attorney", "orderDate": "2026-12-01"}
    assert client.post(ROUTE, headers=H, json=body).status_code == 200
    sent = json.dumps(azure.bodies[0])
    assert "generic_sop.md" in sent
    assert "facilities/22222227/facility_sop.md" in sent
    assert "Billing type: Billable" in sent and "Request type: Attorney" in sent and "Order date: 2026-12-01" in sent
    assert "Retrieval channel: fhir" in sent


def test_a_facility_without_a_folder_gets_the_ehr_sops_only(client, azure):
    client.post(ROUTE, headers=H, json=EXAMPLE)
    assert "facilities/" not in json.dumps(azure.bodies[0])


def test_one_rule_over_many_master_types_gives_a_row_each(client, azure):
    azure.answer = decision(inclusion=[{**rule("All clinical documents", []), "type_labels": ["P1", "P2", "P3"]}])
    patient = client.post(ROUTE, headers=H, json=EXAMPLE).json()["patients"][0]
    # a FHIR row per LOINC code, so a type with several codes has several rows
    assert list(dict.fromkeys(r["documentType"] for r in patient["inclusion"])) == [
        "History and Physical", "Discharge Summary", "Emergency Department Note"]
    assert "History and Physical" not in patient["unassignedIds"] and "Anesthesia Note" in patient["unassignedIds"]


def test_other_types_covers_every_master_type_no_rule_names(client, azure):
    azure.answer = {**decision(inclusion=[ekg()]), "other_types": "include", "other_types_reason": "All records"}
    azure.answer["rules"][0]["type_labels"] = ["P7"]   # Electrocardiogram (EKG) in the Cerner master
    patient = client.post(ROUTE, headers=H, json=EXAMPLE).json()["patients"][0]
    rows = {r["documentType"]: r for r in patient["inclusion"]}
    assert len(rows) == 24 and patient["unassignedIds"] == []
    assert rows["Electrocardiogram (EKG)"]["specialInstructions"] == "Most recent 1 only"
    assert rows["Progress Note"]["reason"] == "All records" and rows["Progress Note"]["dosFrom"] == "2026-01-01"


def test_sops_apply_by_ehr_facility_and_client(client, azure, tmp_path, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    for path in ("general/base.md", "33333333/generic_sop.md", "33333333/facilities/22222227/facility_sop.md",
                 "33333333/facilities/22222227/clients/client-a/client_sop.md",
                 "33333333/facilities/99999999/clients/client-a/other_facility.md"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("1.1 Retrieve everything.")
    (tmp_path / "33333333/aliases.txt").write_text("cerner\n")
    body = {**EXAMPLE, "facility": {"facilityId": "22222227"}, "project": {"clientName": "Client A"}}
    assert client.post(ROUTE, headers=H, json=body).status_code == 200
    titles = re.findall(r"(?:general|33333333)/[\w/.-]+\.md", json.dumps(azure.bodies[0]))
    assert titles == ["general/base.md", "33333333/generic_sop.md", "33333333/facilities/22222227/facility_sop.md",
                      "33333333/facilities/22222227/clients/client-a/client_sop.md"]


def test_client_folder_names():
    from inclusion_api.sop_library import folder_name
    assert folder_name("Client A") == "client-a" and folder_name(" ACME, Inc. ") == "acme-inc"
    assert folder_name("../..") is None and folder_name("") is None


def athena_body(**extra):
    return {**EXAMPLE, "retrievalType": "browser", "ehr": "666666666", "facility": {"facilityId": "22222222"}, **extra}


def test_tabs_json_gives_the_tabs_and_excludes_the_no_tabs_without_the_model(client, azure):
    azure.answer = {**decision(inclusion=[]), "other_types": "include", "other_types_reason": "All records"}
    patient = client.post(ROUTE, headers=H, json=athena_body()).json()["patients"][0]
    sent = json.dumps(azure.bodies[0])
    assert "Clinical Documents" in sent and "Take separately" in sent and "Flowsheets" not in sent
    assert "666666666/facilities/22222222/facility_sop.md" in sent
    included = {r["documentType"]: r["tabName"] for r in patient["inclusion"]}
    assert len(included) == 10 and all(k == v for k, v in included.items())
    flowsheets = next(r for r in patient["exclusion"] if r["documentType"] == "Flowsheets")
    assert flowsheets["tabName"] == "Flowsheets" and flowsheets["reason"].startswith("Excluded by SOP: tab marked No")
    assert flowsheets["sopReference"] == "666666666/facilities/22222222/tabs.json"
    assert len(patient["exclusion"]) == 30 and patient["unassignedIds"] == []


def test_given_tabs_win_over_tabs_json(client, azure):
    client.post(ROUTE, headers=H, json=athena_body(tabs=["Chart"]))
    sent = json.dumps(azure.bodies[0])
    assert "T1 | Chart" in sent and "Clinical Documents" not in sent


def test_another_facility_has_no_tabs_json(client, azure):
    client.post(ROUTE, headers=H, json=athena_body(facility={"facilityId": "99999999"}))
    assert "Clinical Documents" not in json.dumps(azure.bodies[0])


def test_rules_sharing_a_tab_give_one_row(client, azure):
    labels = ["T1", "T2"]
    azure.answer = decision(inclusion=[rule("Office visit", labels, label="P1"), rule("Annual visit", labels, label="P2")])
    for x in azure.answer["rules"]:
        del x["loinc_codes"]
    patient = client.post(ROUTE, headers=H, json=athena_body()).json()["patients"][0]
    assert [r["tabName"] for r in patient["inclusion"]] == ["Clinical Documents", "Encounter Documents"]
    assert [r["documentType"] for r in patient["inclusion"]] == ["Clinical Documents", "Encounter Documents"]


def test_elation_client_sops_follow_the_facility(client, azure):
    body = {**EXAMPLE, "retrievalType": "browser", "ehr": "elation", "facility": {"facilityId": "11111111"},
            "project": {"clientName": "Wellmed"}}
    assert client.post(ROUTE, headers=H, json=body).status_code == 200
    titles = re.findall(r"(?:general|77777777)/[\w/.-]+\.md", json.dumps(azure.bodies[0]))
    assert titles == ["general/retrieval-rules.md", "77777777/facilities/11111111/facility_sop.md",
                      "77777777/facilities/11111111/clients/wellmed/client_sop.md"]


def test_documents_list_fhir_codes_and_browser_tabs(client, azure):
    azure.answer = decision(inclusion=[ekg(), rule("Office/Clinic Note", [], codes=("11506-3",))])
    fhir = client.post(ROUTE, headers=H, json=EXAMPLE).json()["patients"][0]["documents"]
    assert {"documentType": "Electrocardiogram (EKG)", "loincCodes": ["11524-6"], "tabs": [],
            "subtypes": ["Electrocardiogram (EKG)"], "instructions": None,
            "specialInstructions": "Most recent 1 only", "dosFrom": None, "dosTo": None,
            "dosSpecificDates": []} in fhir
    note = next(d for d in fhir if d["documentType"] == "Office/Clinic Note")
    assert note["loincCodes"] == ["34108-1", "75493-7"] and note["dosFrom"] == "2026-01-01"
    assert note["subtypes"] == ["Office/Clinic Note", "Surgery Office/Clinic Note"]

    azure.answer = decision(inclusion=[rule("Office visit", ["T1", "T2"], label="P1")])
    for x in azure.answer["rules"]:
        del x["loinc_codes"]
    browser = client.post(ROUTE, headers=H, json=athena_body()).json()["patients"][0]["documents"]
    assert [(d["documentType"], d["tabs"]) for d in browser] == [
        ("Clinical Documents", ["Clinical Documents"]), ("Encounter Documents", ["Encounter Documents"])]


def test_the_plain_route_has_the_documents_list_too(client, azure):
    azure.answer = decision(inclusion=[ekg()])
    body = {"request_type": "fhir", "ehr": "33333333", "service_note": "Latest EKG"}
    r = client.post(PLAIN, headers=H, json=body).json()
    assert r["documents"][0]["document_type"] == "Electrocardiogram (EKG)"
    assert r["documents"][0]["loinc_codes"] == ["11524-6"]


def test_the_sop_folder_chooses_fhir_or_browser(client, azure):
    body = {key: value for key, value in athena_body().items() if key != "retrievalType"}
    r = client.post(ROUTE, headers=H, json=body).json()
    assert r["retrievalType"] == "browser" and "Retrieval channel: browser" in json.dumps(azure.bodies[0])
    # Cerner's folder says fhir, whatever the request says
    r = client.post(ROUTE, headers=H, json={**EXAMPLE, "retrievalType": "browser"}).json()
    assert r["retrievalType"] == "fhir"


def test_without_a_folder_setting_the_request_type_is_needed(client, azure, tmp_path, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    (tmp_path / "epic").mkdir()
    (tmp_path / "epic" / "sop.md").write_text("1.1 Retrieve everything.")
    body = {key: value for key, value in EXAMPLE.items() if key != "retrievalType"}
    r = client.post(ROUTE, headers=H, json={**body, "ehr": "epic"})
    assert r.status_code == 422 and "request_type" in r.json()["detail"]
    assert client.post(ROUTE, headers=H, json={**body, "ehr": "epic", "retrievalType": "browser"}).status_code == 200


def _master_file(kind, items, **extra):
    return json.dumps({"kind": kind, "items": items, **extra})


def test_a_facility_master_wins_and_every_master_has_one_format(client, azure, tmp_path, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    (tmp_path / "33333333" / "facilities" / "22222227").mkdir(parents=True)
    (tmp_path / "33333333" / "aliases.txt").write_text("cerner\n")
    (tmp_path / "33333333" / "request_type.txt").write_text("fhir\n")
    (tmp_path / "33333333" / "sop.md").write_text("1.1 Retrieve everything.")
    (tmp_path / "33333333" / "document_types.json").write_text(_master_file("document_types", [
        {"name": "EHR-wide note", "include": True, "loinc": ["11506-3"]}]))
    (tmp_path / "33333333" / "facilities" / "22222227" / "document_types.json").write_text(_master_file(
        "document_types", [{"name": "Hospital note", "include": True, "loinc": ["34117-2"]},
                           {"name": "Consent", "include": False, "reason": "Consent forms"}]))
    body = {**EXAMPLE, "facility": {"facilityId": "22222227"}}
    patient = client.post(ROUTE, headers=H, json=body).json()["patients"][0]
    sent = json.dumps(azure.bodies[0])
    assert "Hospital note" in sent and "EHR-wide note" not in sent
    consent = patient["exclusion"][-1]
    assert consent["reason"] == "Excluded by SOP: Consent forms"
    assert consent["sopReference"] == "33333333/facilities/22222227/document_types.json"


@pytest.mark.parametrize("content", [
    json.dumps({"categories": {}}),                                                  # the old format
    _master_file("document_types", [{"name": "Note", "sop_excluded": True}]),        # an unknown field
    _master_file("tabs", [{"name": "Note"}]),                                       # tabs in document_types.json
])
def test_a_master_in_another_format_is_refused(client, tmp_path, monkeypatch, content):
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    (tmp_path / "33333333").mkdir()
    (tmp_path / "33333333" / "aliases.txt").write_text("cerner\n")
    (tmp_path / "33333333" / "request_type.txt").write_text("fhir\n")
    (tmp_path / "33333333" / "document_types.json").write_text(content)
    r = client.post(ROUTE, headers=H, json=EXAMPLE)
    assert r.status_code == 500 and "33333333/document_types.json" in r.json()["detail"]


@pytest.mark.parametrize("client_name,tabs", [
    (None, ["Visit Notes", "Imaging Reports", "Cardiac Reports", "Pulmonary Reports", "Consult Reports",
            "Procedure Reports", "Hospital Reports"]),
    ("HCSC", ["Visit Notes", "Hospital Reports", "Imaging Reports", "Consult Reports", "Lab Reports"]),
    ("Optum", ["Visit Notes"]),
    ("Wellmed", ["Visit Notes", "Imaging Reports"]),
])
def test_elation_tabs_by_facility_and_client(client, azure, client_name, tabs):
    azure.answer = {**decision(inclusion=[]), "other_types": "include", "other_types_reason": "All records"}
    body = {**EXAMPLE, "ehr": "77777777", "facility": {"facilityId": "11111111"},
            "project": {"clientName": client_name} if client_name else None}
    patient = client.post(ROUTE, headers=H, json=body).json()["patients"][0]
    assert [d["tabs"][0] for d in patient["documents"]] == tabs



def test_folder_lists_are_sent_unredacted_and_named_in_the_answer(client, azure):
    patient = client.post(ROUTE, headers=H, json=EXAMPLE).json()["patients"][0]
    sent = json.dumps(azure.bodies[0])
    assert "Trauma Note" in sent and "ED Pre-Arrival Note" in sent   # titles, not names
    assert "Document types and tabs from the SOP folder" in sent
    assert "Trauma Note" not in patient["redaction"]["sentText"] if "redaction" in patient else True
    assert patient["sopDocuments"] == ["general/retrieval-rules.md", "33333333/cerner-retrieval.md",
                                       "33333333/generic_sop.md", "33333333/document_types.json"]


def test_json_and_word_sops_and_setting_files(client, azure, tmp_path, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    folder = tmp_path / "33333333"
    folder.mkdir()
    (folder / "aliases.txt").write_text("cerner\n")
    (folder / "request_type.txt").write_text("fhir\n")
    (folder / "from_db.json").write_text(json.dumps([{"title": "Labs", "content": "1.1 Take HbA1c results."},
                                                     {"title": "Billing", "content": "2.1 Leave out invoices."}]))
    (folder / "rules.json").write_text(json.dumps({"exclude": ["Consent"]}))
    client.post(ROUTE, headers=H, json=EXAMPLE)
    sent = json.dumps(azure.bodies[0])
    assert "33333333/from_db.json: Labs" in sent and "2.1 Leave out invoices." in sent
    assert "33333333/rules.json" in sent and "Consent" in sent
    assert "aliases.txt" not in sent and "request_type.txt" not in sent


def test_an_unreadable_doc_names_the_fix(client, tmp_path, monkeypatch):
    import inclusion_api.sop_library as library
    monkeypatch.setattr(library, "DOC_READERS", ())
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    (tmp_path / "33333333").mkdir()
    (tmp_path / "33333333" / "aliases.txt").write_text("cerner\n")
    (tmp_path / "33333333" / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0 not really word")
    r = client.post(ROUTE, headers=H, json=EXAMPLE)
    assert r.status_code == 500 and "save it as .docx" in r.json()["detail"]


def no_dates(**extra):
    body = {key: value for key, value in EXAMPLE.items() if key not in ("dateRange",)}
    body["patients"] = [{**EXAMPLE["patients"][0], "datesOfService": []}]
    return {**body, "serviceNote": "Most recent EKG.", "orderDate": "2026-12-01", **extra}


@pytest.mark.parametrize("request_type,start,rule", [
    ("Attorney", "2021-12-01", "Attorney (Billable): 5 years back from 2026-12-01"),
    ("Continued Care", "2024-12-01", "Continued Care (Non-Billable): 2 years back from 2026-12-01"),
    ("Subpoena", "1958-05-18", "Subpoena (Billable): DOB to 2026-12-01"),
    (None, "2021-12-01", "No request type; 5 years back from 2026-12-01"),
])
def test_without_dates_the_request_type_sets_them(client, azure, request_type, start, rule):
    # the model copies a redacted DOB and invents its own range for the row: both are replaced
    azure.answer = {**decision(inclusion=[{**ekg(), "dos_from": "[DOB_1]", "dos_to": "2026-12-01"}]),
                    "dos_source": "none", "dos_from": None, "dos_to": None}
    extra = {"requestType": request_type} if request_type else {}
    patient = client.post(ROUTE, headers=H, json=no_dates(**extra)).json()["patients"][0]
    assert (patient["dosFrom"], patient["dosTo"], patient["dosSource"]) == (start, "2026-12-01", "request_type")
    assert patient["dosRule"].startswith(rule)
    assert [(d["dosFrom"], d["dosTo"]) for d in patient["documents"]] == [(start, "2026-12-01")]
    assert "33333333/request_types.json" in patient["sopDocuments"]
    assert "1958-05-18" not in json.dumps(azure.bodies[0])   # the DOB itself is never sent


def test_billing_type_comes_from_the_request_type(client, azure):
    client.post(ROUTE, headers=H, json=no_dates(requestType="Disability"))
    assert "Billing type: Billable" in json.dumps(azure.bodies[0])


def test_an_unknown_request_type_is_refused(client):
    r = client.post(ROUTE, headers=H, json=no_dates(requestType="Lunch"))
    assert r.status_code == 422


@pytest.mark.parametrize("path", sorted(__import__("pathlib").Path(__file__).parents[1].joinpath("samples").glob("*.json")),
                         ids=lambda p: p.name)
def test_every_sample_request_is_accepted(client, azure, path):
    r = client.post(ROUTE, headers=H, json=json.loads(path.read_text()))
    assert r.status_code == 200, r.text


def test_fhir_or_browser_now_goes_in_retrieval_type(client):
    r = client.post(ROUTE, headers=H, json={**EXAMPLE, "requestType": "fhir"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "requestType"]


def test_sop_files_can_be_previewed_and_opened(client):
    r = client.get("/v1/sops/preview", headers=H, params={"path": "33333333/generic_sop.md"})
    assert r.status_code == 200 and r.json()["name"] == "generic_sop.md" and r.json()["content"]
    master = client.get("/v1/sops/preview", headers=H, params={"path": "33333333/document_types.json"}).json()
    assert master["type"] == "json" and '"kind": "document_types"' in master["content"]
    entry = client.get("/v1/sops/preview", headers=H, params={"path": "33333333/document_types.json: Labs"})
    assert entry.status_code == 200
    raw = client.get("/v1/sops/file", headers=H, params={"path": "33333333/generic_sop.md"})
    assert raw.status_code == 200 and raw.headers["content-disposition"].startswith("inline")


@pytest.mark.parametrize("path", ["../.env", "33333333/../../.env", "/etc/passwd", "33333333/missing.md",
                                  "../model_router/router_config.example.json", "33333333/.hidden.md", "33333333"])
def test_nothing_outside_the_sop_folder_is_served(client, path):
    for route in ("/v1/sops/preview", "/v1/sops/file"):
        assert client.get(route, headers=H, params={"path": path}).status_code == 404


def test_sop_files_need_a_key(client):
    assert client.get("/v1/sops/preview", params={"path": "33333333/generic_sop.md"}).status_code == 401
