import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from model_router import ModelRouter, RouterConfig
from router_api import create_app
from router_api.schema_model import SchemaError, model_from_schema
from router_api.settings import ApiSettings

KEY = "k" * 32
OTHER_KEY = "z" * 32
ENDPOINT = "https://res.services.ai.azure.com/"
NOTE = "Get all Medical records for Abhinav - Ph: 8105674887"
H = {"X-API-Key": KEY}


class Azure:
    """Mock Azure: answers with whatever is queued, records every request body."""

    def __init__(self):
        self.bodies, self.replies = [], []

    def __call__(self, request):
        self.bodies.append(json.loads(request.content) if request.content else None)
        if self.replies:
            return self.replies.pop(0)
        if "anthropic" in str(request.url):
            return httpx.Response(200, json={"model": "claude-haiku-4-5", "content": [{"type": "text", "text": "ok"}],
                                             "stop_reason": "end_turn", "usage": {"input_tokens": 5, "output_tokens": 2}})
        return httpx.Response(200, json={"model": "gpt-4o", "choices": [{"message": {"content": "4548-4"},
                                                                          "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 30, "completion_tokens": 8}})


@pytest.fixture
def azure():
    return Azure()


@pytest.fixture
def client(azure):
    cfg = RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="azure-key", max_retries=0,
                       prices={"gpt-4o": {"input": 2.5, "cached": 1.25, "output": 10}})
    router = ModelRouter(cfg, transport=httpx.MockTransport(azure), sleep=lambda s: None)
    with TestClient(create_app(router, ApiSettings(api_keys=(KEY, OTHER_KEY), max_file_mb=0.01, max_files=3))) as c:
        yield c


def pdf_bytes(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 712 Td ({text}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def docx_bytes(*paragraphs: str) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


# ---- security

def test_v1_routes_need_a_valid_key(client):
    assert client.post("/v1/redact", json={"text": "x"}).status_code == 401
    assert client.post("/v1/redact", json={"text": "x"}, headers={"X-API-Key": "wrong" * 8}).status_code == 401
    assert client.post("/v1/redact", json={"text": "x"}, headers={"X-API-Key": OTHER_KEY}).status_code == 200


def test_docs_need_login_with_an_api_key(client):
    assert client.get("/docs").status_code == 401
    assert client.get("/openapi.json").status_code == 401
    assert client.get("/docs", auth=("anyone", "nope")).status_code == 401
    page = client.get("/docs", auth=("anyone", KEY))
    assert page.status_code == 200 and "swagger" in page.text.lower()
    spec = client.get("/openapi.json", auth=("anyone", KEY)).json()
    assert spec["components"]["securitySchemes"]["APIKeyHeader"] == {
        "type": "apiKey", "in": "header", "name": "X-API-Key",
        "description": "An API key or an access password"}
    assert {"APIKeyHeader": []} in spec["paths"]["/v1/run"]["post"]["security"]


def test_health_is_public_and_says_nothing_else(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_refuses_to_start_without_keys():
    with pytest.raises(RuntimeError, match="MODEL_ROUTER_API_KEYS or MODEL_ROUTER_API_PASSWORDS"):
        create_app(settings=ApiSettings())
    with pytest.raises(RuntimeError, match="24 characters"):
        create_app(settings=ApiSettings(api_keys=("short",)))


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("MODEL_ROUTER_API_KEYS", f" {KEY} ,{OTHER_KEY},")
    monkeypatch.setenv("MODEL_ROUTER_API_DOCS", "false")
    s = ApiSettings.from_env()
    assert s.api_keys == (KEY, OTHER_KEY) and s.docs_enabled is False


def test_docs_can_be_turned_off(azure):
    router = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a"), transport=httpx.MockTransport(azure))
    with TestClient(create_app(router, ApiSettings(api_keys=(KEY,), docs_enabled=False))) as c:
        assert c.get("/docs", auth=("a", KEY)).status_code == 404


def test_no_auth_mode_for_local_development(azure):
    router = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a"), transport=httpx.MockTransport(azure))
    with TestClient(create_app(router, ApiSettings(allow_no_auth=True))) as c:
        assert c.post("/v1/redact", json={"text": "x"}).status_code == 200


def test_responses_are_not_cached(client):
    assert client.post("/v1/redact", json={"text": "x"}, headers=H).headers["cache-control"] == "no-store"


def test_validation_errors_do_not_echo_input(client):
    r = client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": NOTE, "bogus": "Abhinav"})
    assert r.status_code == 422 and "Abhinav" not in r.text and "8105674887" not in r.text


# ---- run (JSON)

def test_run_plain(client, azure):
    r = client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": "Which LOINC code is HbA1c?"})
    body = r.json()
    assert r.status_code == 200 and body["ok"] and body["text"] == "4548-4" and body["cost"]["usd"] > 0
    assert azure.bodies[0]["temperature"] == 0 and body["found_phi"] is None


def test_run_redacts_and_returns_found_phi_only_when_asked(client, azure):
    r = client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": NOTE,
                                                "phi": {"firstname": "Abhinav"}, "return_found_phi": True}).json()
    sent = json.dumps(azure.bodies[0])
    assert "Abhinav" not in sent and "8105674887" not in sent and "[NAME_1]" in sent
    assert r["found_phi"] == {"name": ["Abhinav"], "phone": ["8105674887"]}
    r = client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": NOTE}).json()
    assert r["found_phi"] is None and "Abhinav" not in json.dumps(r)


def test_temperature_null_is_not_sent(client, azure):
    client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": "q", "temperature": None})
    assert "temperature" not in azure.bodies[0]


def test_run_structured_with_response_schema(client, azure):
    schema = {"title": "Answer", "description": "The answer.", "type": "object",
              "properties": {"patient_ref": {"type": "string"}, "count": {"type": "integer"},
                             "class": {"type": "string", "enum": ["a", "b"]}},
              "required": ["patient_ref", "count", "class"]}
    azure.replies.append(httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
        {"patient_ref": "[NAME_1]", "count": 2, "class": "a"})}, "finish_reason": "stop"}], "usage": {}}))
    r = client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": NOTE,
                                                "response_schema": schema}).json()
    assert r["ok"] and r["parsed"] == {"patient_ref": "[NAME_1]", "count": 2, "class": "a"}
    sent = azure.bodies[0]["response_format"]["json_schema"]
    assert sent["name"] == "Answer" and sent["strict"] is True and "class" in sent["schema"]["properties"]


def test_bad_response_schema_is_422(client):
    r = client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": "q",
                                                "response_schema": {"type": "string"}})
    assert r.status_code == 422 and "response_schema" in r.text


def test_model_failure_is_200_with_kind(client, azure):
    azure.replies.append(httpx.Response(404, json={"error": {"code": "DeploymentNotFound", "message": "x"}}))
    r = client.post("/v1/run", headers=H, json={"model": "nope", "system": "s", "user": "q"}).json()
    assert r["ok"] is False and r["error"]["kind"] == "not_deployed"


# ---- run with files

def test_run_files_attachment_redacted_document_not(client, azure):
    files = [("attachments", ("note.txt", b"Patient: Maria J. Gonzalez DOB: 03/14/1980", "text/plain")),
             ("documents", ("sop.txt", b"Fetch DiagnosticReport for Dr. Okafor's patients", "text/plain"))]
    r = client.post("/v1/run/files", headers=H, files=files,
                    data={"model": "claude-haiku-4-5", "system": "s", "user": "Summarise"}).json()
    body = azure.bodies[0]
    user_turn = body["messages"][-1]["content"]
    assert r["ok"] and "Gonzalez" not in user_turn and "[NAME_1]" in user_turn and 'title="note.txt"' in user_turn
    assert any("Okafor" in block["text"] for block in body["system"])


def test_run_files_pdf_and_docx(client, azure):
    files = [("attachments", ("a.pdf", pdf_bytes("Patient: Priya Nair Age 49"), "application/pdf")),
             ("attachments", ("b.docx", docx_bytes("Mother: Lakshmi Iyer", "Mob 98450 12345"),
                              "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))]
    r = client.post("/v1/run/files", headers=H, files=files,
                    data={"model": "gpt-4o", "system": "s", "user": "Summarise", "return_found_phi": "true"}).json()
    sent = azure.bodies[0]["messages"][-1]["content"]
    assert r["ok"] and "Priya" not in sent and "Lakshmi" not in sent and "98450" not in sent
    assert set(r["found_phi"]["name"]) == {"Priya Nair", "Lakshmi Iyer"}


def test_run_files_phi_and_model_options(client, azure):
    files = [("attachments", ("n.txt", b"RAO, SURESH seen", "text/plain"))]
    data = {"model": "gpt-4o", "system": "s", "user": "q", "phi": json.dumps({"firstname": "Suresh", "lastname": "Rao"}),
            "history": json.dumps([{"role": "user", "content": "about Suresh"}, {"role": "assistant", "content": "ok"}]),
            "temperature": "0.3", "max_tokens": "50"}
    r = client.post("/v1/run/files", headers=H, files=files, data=data).json()
    body = azure.bodies[0]
    assert r["ok"] and body["temperature"] == 0.3 and "Suresh" not in json.dumps(body)
    assert 50 in body.values()
    assert client.post("/v1/run/files", headers=H, files=files, data={**data, "phi": "not json"}).status_code == 422
    assert client.post("/v1/run/files", headers=H, files=files, data={**data, "phi": "[]"}).status_code == 422
    assert client.post("/v1/run/files", headers=H, files=files,
                       data={**data, "history": '[{"role": "x"}]'}).status_code == 422
    assert client.post("/v1/run/files", headers=H, files=files, data={**data, "response_schema": "[1]"}).status_code == 422


def test_run_files_response_schema(client, azure):
    azure.replies.append(httpx.Response(200, json={"model": "gpt-4o", "choices": [
        {"message": {"content": '{"hba1c": 7.2}'}, "finish_reason": "stop"}], "usage": {}}))
    schema = {"type": "object", "properties": {"hba1c": {"type": "number"}}, "required": ["hba1c"]}
    r = client.post("/v1/run/files", headers=H, files=[("attachments", ("n.txt", b"HbA1c 7.2", "text/plain"))],
                    data={"model": "gpt-4o", "system": "s", "user": "q", "response_schema": json.dumps(schema)}).json()
    assert r["ok"] and r["parsed"] == {"hba1c": 7.2}


@pytest.mark.parametrize("name,content,code", [
    ("x.exe", b"MZ", 415), ("scan.pdf", pdf_bytes(""), 422), ("big.txt", b"a" * 20000, 413),
    ("bad.docx", b"not a zip", 422), ("empty.txt", b"   ", 422),
])
def test_file_errors(client, name, content, code):
    r = client.post("/v1/run/files", headers=H, files=[("attachments", (name, content, "application/octet-stream"))],
                    data={"model": "gpt-4o", "system": "s", "user": "q"})
    assert r.status_code == code and name in r.json()["detail"]


def test_too_many_files(client):
    files = [("attachments", (f"{i}.txt", b"x", "text/plain")) for i in range(4)]
    r = client.post("/v1/run/files", headers=H, files=files, data={"model": "gpt-4o", "system": "s", "user": "q"})
    assert r.status_code == 413


def test_run_files_needs_key(client):
    assert client.post("/v1/run/files", data={"model": "m", "system": "s", "user": "q"}).status_code == 401


# ---- redaction, deployments, cost

def test_redact_json_and_file(client, azure):
    r = client.post("/v1/redact", headers=H, json={"text": NOTE}).json()
    assert r["text"] == "Get all Medical records for [NAME_1] - Ph: [PHONE_1]" and r["counts"] == {"name": 1, "phone": 1}
    r = client.post("/v1/redact/file", headers=H, files={"file": ("n.docx", docx_bytes("Pt: RAO, SURESH | Age 62"))},
                    data={"phi": json.dumps({"firstname": "Suresh"})}).json()
    assert r["text"] == "Pt: [NAME_1] | Age 62"
    assert azure.bodies == []


def test_deployments(client, azure):
    assert client.get("/v1/deployments/gpt-4o", headers=H).json()["deployed"] is True
    azure.replies.append(httpx.Response(404, json={"error": {"code": "DeploymentNotFound"}}))
    got = client.post("/v1/deployments/check", headers=H, json={"models": ["missing", "claude-haiku-4-5"]}).json()
    assert [(d["model"], d["deployed"]) for d in got] == [("missing", False), ("claude-haiku-4-5", True)]
    assert client.post("/v1/deployments/check", headers=H, json={"models": []}).status_code == 422


def test_connection(client, azure):
    assert client.get("/v1/connection", headers=H).json()["connected"] is True


def test_cost(client):
    r = client.post("/v1/cost", headers=H, json={"model": "gpt-4o", "input_tokens": 1450, "output_tokens": 190}).json()
    assert r["usd"] == 0.005525
    r = client.post("/v1/cost", headers=H, json={"model": "mystery", "input_tokens": 1, "output_tokens": 1}).json()
    assert r["usd"] is None and r["note"] == "no price for mystery"


# ---- JSON Schema to Pydantic

def test_schema_model_nested_refs_dates_and_awkward_names():
    schema = {"type": "object", "title": "RecordRequest",
              "$defs": {"Doc": {"type": "object", "properties": {"when": {"type": "string", "format": "date"},
                                                                  "kind": {"const": "lab"}},
                                "required": ["kind"]}},
              "properties": {"documents": {"type": "array", "items": {"$ref": "#/$defs/Doc"}},
                             "contact-ref": {"type": ["string", "null"]}, "schema": {"type": "boolean"},
                             "score": {"anyOf": [{"type": "number"}, {"type": "null"}]}},
              "required": ["documents", "contact-ref", "schema"]}
    Model = model_from_schema(schema)
    obj = Model.model_validate({"documents": [{"when": "2026-10-02", "kind": "lab"}], "contact-ref": None,
                                "schema": True})
    assert obj.model_dump(mode="json", by_alias=True) == {"documents": [{"when": "2026-10-02", "kind": "lab"}],
                                                           "contact-ref": None, "schema": True, "score": None}
    with pytest.raises(Exception):
        Model.model_validate({"documents": [{"kind": "x"}], "contact-ref": None, "schema": True})


@pytest.mark.parametrize("schema", [
    {"type": "array"}, {"type": "object"},
    {"type": "object", "properties": {"a": {"$ref": "#/$defs/A"}}, "$defs": {"A": {"type": "object", "properties": {
        "a": {"$ref": "#/$defs/A"}}}}},
    {"type": "object", "properties": {"a": {"$ref": "http://x/schema"}}},
])
def test_schema_model_refusals(schema):
    with pytest.raises(SchemaError):
        model_from_schema(schema)


def test_run_usage_by_request_id(client):
    r = client.post("/v1/run", headers=H, json={"model": "gpt-4o", "system": "s", "user": "q", "request_id": "job-7"})
    assert r.json()["request_id"] == "job-7" and r.headers["x-request-id"] == "job-7"
    u = client.get("/v1/usage/job-7", headers=H).json()
    assert u["calls"] == 1 and u["total_tokens"] == 38 and u["records"][0]["route"] == "/v1/run"
    r = client.post("/v1/run/files", headers=H, data={"model": "gpt-4o", "system": "s", "user": "q"},
                    files=[("attachments", ("n.txt", b"x note", "text/plain"))])
    assert client.get(f"/v1/usage/{r.json()['request_id']}", headers=H).json()["records"][0]["route"] == "/v1/run/files"


def test_router_api_has_no_default_models_route(client):
    assert client.get("/v1/deployments", headers=H).status_code in (404, 405)


def test_swagger_form_examples_are_accepted(client):
    """Try it out sends every prefilled field, so the examples must be valid together."""
    spec = client.get("/openapi.json", auth=("anyone", KEY)).json()
    ref = spec["paths"]["/v1/run/files"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    fields = spec["components"]["schemas"][ref.rsplit("/", 1)[1]]["properties"]
    form = {name: str(f["examples"][0]) for name, f in fields.items() if "examples" in f}
    assert set(fields) == {"model", "system", "user", "attachments", "documents", "phi", "response_schema",
                           "temperature", "max_tokens", "request_id", "history", "restore_phi", "redact_system",
                           "return_found_phi"}
    form |= {"attachments": "", "documents": ""}   # what Swagger sends for blank lists
    r = client.post("/v1/run/files", files={k: (None, v) for k, v in form.items()}, headers={"X-API-Key": KEY})
    assert r.status_code == 200, r.json()
    assert r.json()["ok"] and r.json()["parsed"] is None


def test_models_lists_the_config_with_prices(client):
    r = client.get("/v1/models", headers=H)
    assert r.status_code == 200
    gpt = next(m for m in r.json() if m["model"] == "gpt-4o")
    assert gpt["provider"] == "azure_openai" and gpt["input_per_1m"] > 0


def test_the_default_model_comes_first_and_is_marked(client, monkeypatch):
    models = client.get("/v1/models", headers=H).json()
    assert models[0]["model"] == "gpt-6-luna" and models[0]["default"]
    assert sum(m["default"] for m in models) == 1
    monkeypatch.setenv("MODEL_ROUTER_API_DEFAULT_MODEL", "gpt-4o")
    models = client.get("/v1/models", headers=H).json()
    assert models[0]["model"] == "gpt-4o" and models[0]["default"]


def test_the_example_config_prices_luna():
    import json
    from pathlib import Path
    prices = json.loads((Path(__file__).parents[2] / "model_router" / "router_config.example.json").read_text())["prices"]
    assert prices["gpt-6-luna"] == {"input": 0.10, "cached": 0.01, "output": 0.50}


def test_run_sends_reference_images_unredacted_and_the_note_redacted(client, azure):
    body = {"model": "gpt-4o", "system": "s", "user": "Records for Maria Gonzalez, DOB 03/14/1980",
            "images": [{"title": "sop.png", "media_type": "image/png", "data": "iVBORw0KGgo="}]}
    r = client.post("/v1/run", headers=H, json=body)
    assert r.status_code == 200, r.text
    parts = azure.bodies[-1]["messages"][-1]["content"]
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,iVBORw0KGgo="
    assert "Gonzalez" not in parts[-1]["text"]


def test_run_refuses_other_image_types(client):
    body = {"model": "gpt-4o", "system": "s", "user": "u",
            "images": [{"title": "x.tiff", "media_type": "image/tiff", "data": "AAAA"}]}
    assert client.post("/v1/run", headers=H, json=body).status_code == 422


def test_models_show_the_reasoning_effort(client):
    models = {m["model"]: m for m in client.get("/v1/models", headers=H).json()}
    assert models["gpt-6-luna"]["reasoning_effort"] == "medium" and models["gpt-4o"]["reasoning_effort"] is None


def test_run_can_set_or_drop_reasoning_effort(client, azure):
    client.post("/v1/run", headers=H, json={"model": "gpt-6-luna", "system": "s", "user": "u", "reasoning_effort": "low"})
    client.post("/v1/run", headers=H, json={"model": "gpt-6-luna", "system": "s", "user": "u", "reasoning_effort": None})
    assert azure.bodies[-2]["reasoning_effort"] == "low" and "reasoning_effort" not in azure.bodies[-1]
