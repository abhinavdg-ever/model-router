"""End to end against httpx.MockTransport, both providers, plus the 5 security rules."""
import asyncio
import json
import logging

import httpx
import pytest
from pydantic import BaseModel

from model_router import Doc, KnownPHI, Message, ModelRouter, RouterConfig, api
from model_router.prompt import NOTICE

ENDPOINT = "https://res.services.ai.azure.com/"
PRICES = {"gpt-4o": {"input": 2.5, "cached": 1.25, "output": 10},
          "gpt-4o-mini": {"input": 0.15, "output": 0.6},
          "claude-sonnet-4-5": {"input": 3, "cached": 0.3, "cache_write": 3.75, "output": 15}}
NOTE = "Get all Medical records for Abhinav - Ph: 8105674887"
PHI = KnownPHI(first_name="Abhinav", given_name="Kumar", dob="1980-03-14", mrn="0048213", phone="8105674887",
               email="abhinav.k@example.com")
PHI_VARIANTS = ["Abhinav", "ABHINAV", "Kumar", "8105674887", "81056 74887", "48213", "1980-03-14", "14/03/1980",
                "abhinav.k@example.com"]


class Answer(BaseModel):
    """The answer."""
    patient_ref: str
    count: int


class Recorder:
    """A MockTransport handler that replays queued responses and keeps every request."""

    def __init__(self, *responses):
        self.queue = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        item = self.queue.pop(0) if len(self.queue) > 1 else self.queue[0]
        return item(request) if callable(item) else item

    @property
    def bodies(self):
        return [json.loads(r.content) for r in self.requests if r.content]


def openai(text="hi", prompt=100, completion=20, cached=0, finish="stop", model="gpt-4o-2024-08-06", refusal=None):
    msg = {"content": text, **({"refusal": refusal} if refusal else {})}
    return httpx.Response(200, json={"id": "c1", "model": model, "choices": [{"message": msg, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                                               "prompt_tokens_details": {"cached_tokens": cached}}})


def claude(text=None, data=None, stop="end_turn", model="claude-sonnet-4-5", read=0, write=0):
    content = [{"type": "tool_use", "id": "t", "name": "respond", "input": data}] if data is not None else \
        [{"type": "text", "text": text or "hi"}]
    return httpx.Response(200, json={"id": "m1", "model": model, "content": content, "stop_reason": stop,
                                     "usage": {"input_tokens": 50, "output_tokens": 10,
                                               "cache_read_input_tokens": read, "cache_creation_input_tokens": write}})


def make(handler, **kw):
    settings = {"azure_endpoint": ENDPOINT, "azure_api_key": "test-key", "max_retries": 2, "prices": PRICES, **kw}
    return ModelRouter(RouterConfig(**settings), transport=httpx.MockTransport(handler), sleep=lambda s: None)


# ---- plain text and wire format

def test_openai_plain_text_and_wire_format():
    rec = Recorder(openai("4548-4", prompt=1000, completion=10, cached=400))
    res = make(rec).run("gpt-4o", "Be brief.", "Which LOINC code is HbA1c?", max_tokens=50, temperature=0.2)
    req, body = rec.requests[0], rec.bodies[0]
    assert res.ok and res.text == "4548-4" and res.provider == "azure-openai" and res.attempts == 1
    assert str(req.url) == ENDPOINT + "openai/v1/chat/completions" and req.headers["api-key"] == "test-key"
    assert body["max_completion_tokens"] == 50 and body["temperature"] == 0.2 and "response_format" not in body
    assert res.usage.model_dump() == {"input_tokens": 1000, "cached_tokens": 400, "cache_write_tokens": 0,
                                      "output_tokens": 10, "reasoning_tokens": 0, "total_tokens": 1010}
    assert res.cost.usd == round((600 * 2.5 + 400 * 1.25 + 10 * 10) / 1e6, 6)


def test_claude_plain_text_and_wire_format():
    rec = Recorder(claude("ok", read=30, write=20))
    res = make(rec).run("claude-sonnet-4-5", "Be brief.", "hi", documents=[Doc(title="SOP", content="rules")])
    req, body = rec.requests[0], rec.bodies[0]
    assert res.ok and res.provider == "azure-claude"
    assert str(req.url) == ENDPOINT + "anthropic/v1/messages"
    assert req.headers["x-api-key"] == "test-key" and req.headers["anthropic-version"] == "2023-06-01"
    assert body["system"][0] == {"type": "text", "text": "Be brief."}
    assert body["system"][1]["cache_control"] == {"type": "ephemeral"} and "<documents>" in body["system"][1]["text"]
    assert res.usage.input_tokens == 100 and res.usage.cached_tokens == 30 and res.usage.cache_write_tokens == 20


def test_temperature_defaults_and_none():
    rec = Recorder(openai())
    r = make(rec)
    r.run("gpt-4o", "s", "u")
    r.run("gpt-4o", "s", "u", temperature=None)
    assert rec.bodies[0]["temperature"] == 0 and "temperature" not in rec.bodies[1]


# ---- prompt order

def test_prompt_order_documents_attachments_notice():
    rec = Recorder(openai())
    res = make(rec).run("gpt-4o", "Instructions.", NOTE, documents=[Doc(title="SOP", content="sop text")],
                        attachments=[Doc(title="file.txt", content="Abhinav seen")],
                        history=[Message(role="user", content="earlier"), Message(role="assistant", content="ok")])
    msgs = rec.bodies[0]["messages"]
    system = msgs[0]["content"]
    assert system.index("Instructions.") < system.index("<documents>") < system.index(NOTICE)
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    final = msgs[-1]["content"]
    assert final.index('<attachment index="1" title="file.txt">') < final.index("Get all Medical records")
    assert "[NAME_1] seen" in final and "for [NAME_1] - Ph: [PHONE_1]" in final
    assert res.redaction.sent[0]["role"] == "system" and res.redaction.counts == {"name": 2, "phone": 1}


def test_no_notice_when_nothing_redacted():
    rec = Recorder(openai())
    make(rec).run("gpt-4o", "Instructions.", "Which LOINC code is HbA1c?")
    assert NOTICE not in rec.bodies[0]["messages"][0]["content"]


# ---- structured output, both providers

@pytest.mark.parametrize("provider", ["gpt-4o", "claude-sonnet-4-5"])
def test_structured_success(provider):
    good = {"patient_ref": "[NAME_1]", "count": 3}
    rec = Recorder(openai(json.dumps(good)) if provider.startswith("gpt") else claude(data=good))
    res = make(rec).run(provider, "s", NOTE, response_model=Answer)
    assert res.ok and isinstance(res.parsed, Answer) and res.parsed.count == 3
    assert res.to_dict()["parsed"] == good
    body = rec.bodies[0]
    if provider.startswith("gpt"):
        spec = body["response_format"]["json_schema"]
        assert spec["strict"] is True and spec["name"] == "Answer" and spec["schema"]["additionalProperties"] is False
    else:
        assert body["tool_choice"] == {"type": "tool", "name": "respond"}
        assert body["tools"][0]["input_schema"]["additionalProperties"] is False
        assert res.text == json.dumps(good)


@pytest.mark.parametrize("provider", ["gpt-4o", "claude-sonnet-4-5"])
def test_structured_invalid_then_repaired(provider):
    bad, good = {"patient_ref": "[NAME_1]", "count": "many"}, {"patient_ref": "[NAME_1]", "count": 2}
    mk = (lambda d: openai(json.dumps(d))) if provider.startswith("gpt") else (lambda d: claude(data=d))
    rec = Recorder(mk(bad), mk(good))
    res = make(rec).run(provider, "s", "q", response_model=Answer)
    assert res.ok and res.parsed.count == 2 and res.attempts == 2
    repair = rec.bodies[1]["messages"]
    assert repair[-2]["role"] == "assistant" and "Your previous reply did not match" in repair[-1]["content"]
    assert res.usage.output_tokens == (40 if provider.startswith("gpt") else 20)   # summed over attempts


@pytest.mark.parametrize("provider", ["gpt-4o", "claude-sonnet-4-5"])
def test_structured_invalid_twice_is_format(provider):
    bad = {"patient_ref": "[NAME_1]", "count": "many"}
    rec = Recorder(openai(json.dumps(bad)) if provider.startswith("gpt") else claude(data=bad))
    res = make(rec).run(provider, "s", "q", response_model=Answer)
    assert not res.ok and res.error.kind == "format" and res.error.details["errors"]
    assert res.attempts == 2 and res.text and res.usage.total_tokens > 0


@pytest.mark.parametrize("provider", ["gpt-4o", "claude-sonnet-4-5"])
def test_structured_truncated_skips_repair(provider):
    rec = Recorder(openai('{"patient_ref": "[NA', finish="length") if provider.startswith("gpt")
                   else claude(data={"patient_ref": "x"}, stop="max_tokens"))
    res = make(rec).run(provider, "s", "q", response_model=Answer)
    assert res.error.kind == "format" and res.error.details["truncated"] is True and res.truncated
    assert len(rec.requests) == 1


@pytest.mark.parametrize("provider", ["gpt-4o", "claude-sonnet-4-5"])
def test_refusal_is_format(provider):
    rec = Recorder(openai("", refusal="I can't help") if provider.startswith("gpt")
                   else claude("I can't help", stop="refusal"))
    res = make(rec).run(provider, "s", "q", response_model=Answer)
    assert res.error.kind == "format" and res.error.details["refusal"]


def test_plain_text_truncated_is_still_ok():
    res = make(Recorder(openai("partial", finish="length"))).run("gpt-4o", "s", "q")
    assert res.ok and res.truncated


# ---- errors and retries

def test_429_with_retry_after_then_200():
    waits = []
    rec = Recorder(httpx.Response(429, headers={"retry-after": "3"}), openai())
    r = make(rec)
    r.http.sleep = waits.append
    res = r.run("gpt-4o", "s", "q")
    assert res.ok and res.attempts == 2 and waits == [3.0]


def test_retries_exhausted_is_rate_limited():
    res = make(Recorder(httpx.Response(429, json={"error": {"message": "slow down"}}))).run("gpt-4o", "s", "q")
    assert res.error.kind == "rate_limited" and res.attempts == 3 and res.error.http_status == 429


@pytest.mark.parametrize("status,body,kind", [
    (404, {"error": {"code": "DeploymentNotFound", "message": "no"}}, "not_deployed"),
    (401, {"error": {"message": "bad key"}}, "auth_error"),
    (403, {"error": {"message": "role"}}, "auth_error"),
    (400, {"error": {"code": "content_filter", "message": "filtered"}}, "bad_request"),
    (400, {"error": {"code": "DeploymentNotFound"}}, "not_deployed"),
])
def test_status_kinds(status, body, kind):
    res = make(Recorder(httpx.Response(status, json=body))).run("gpt-4o", "s", "q")
    assert not res.ok and res.error.kind == kind and res.attempts == 1


def test_content_filter_detail():
    res = make(Recorder(httpx.Response(400, json={"error": {"code": "content_filter"}}))).run("gpt-4o", "s", "q")
    assert res.error.details["content_filter"] is True


def test_400_naming_temperature_then_200():
    rec = Recorder(httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'temperature'"}}), openai())
    res = make(rec).run("gpt-4o", "s", "q")
    assert res.ok and "temperature" in rec.bodies[0] and "temperature" not in rec.bodies[1]


def test_400_naming_max_completion_tokens_then_200():
    rec = Recorder(httpx.Response(400, json={"error": {"message": "max_completion_tokens not supported"}}), openai())
    res = make(rec).run("gpt-4o", "s", "q", max_tokens=99)
    assert res.ok and rec.bodies[1]["max_tokens"] == 99 and "max_completion_tokens" not in rec.bodies[1]


def test_fallback_only_once_per_param():
    rec = Recorder(httpx.Response(400, json={"error": {"message": "temperature bad"}}))
    res = make(rec).run("gpt-4o", "s", "q")
    assert res.error.kind == "bad_request" and len(rec.requests) == 2
    assert res.error.details["dropped_params"] == ["temperature"]


def test_network_error_is_unreachable():
    def down(request):
        raise httpx.ConnectError("down")
    res = make(down).run("gpt-4o", "s", "q")
    assert res.error.kind == "unreachable" and res.attempts == 3


def test_config_errors():
    rec = Recorder(openai())
    assert make(rec, azure_endpoint="").run("gpt-4o", "s", "q").error.kind == "config"
    assert make(rec, azure_api_key=None).run("gpt-4o", "s", "q").error.kind == "config"
    res = make(rec).run("gpt-4o", "s", "q", attachments=[Doc(title="f", content="x")], redact=False)
    assert res.error.kind == "config" and not rec.requests
    ok = make(rec, allow_unredacted=True).run("gpt-4o", "s", "q", attachments=[Doc(title="f", content="x")],
                                                redact=False)
    assert ok.ok and not ok.redaction.enabled


def test_unexpected_exception_never_raises(monkeypatch):
    r = make(Recorder(openai()))
    monkeypatch.setattr(r.http, "post_json", lambda *a, **k: 1 / 0)
    res = r.run("gpt-4o", "s", "q")
    assert not res.ok and res.error.kind == "error" and res.error.message == "ZeroDivisionError"


# ---- pricing via the response

def test_price_lookup_via_reported_model_then_map():
    res = make(Recorder(openai(model="gpt-4o-mini-2024", prompt=1000, completion=0))).run("prod-x", "s", "q")
    assert res.cost.usd == round(1000 * 0.15 / 1e6, 6)
    res = make(Recorder(openai(model=None, prompt=1000, completion=0)), deployments={"prod-x": "gpt-4o"}).run(
        "prod-x", "s", "q")
    assert res.cost.usd == round(1000 * 2.5 / 1e6, 6)
    res = make(Recorder(openai(model=None))).run("mystery", "s", "q")
    assert res.cost.usd is None and res.cost.note == "no price for mystery"


# ---- found_phi and restore_phi

def test_found_phi_and_restore():
    rec = Recorder(openai("Records for [NAME_1] at [PHONE_1]"))
    res = make(rec).run("gpt-4o", "s", NOTE, restore_phi=True)
    assert res.text == "Records for Abhinav at 8105674887"
    assert res.found_phi() == {"name": ["Abhinav"], "phone": ["8105674887"]}
    assert "Abhinav" not in json.dumps(rec.bodies[0])   # restored only after the reply, locally
    assert "<restored PHI hidden>" in res.summary()


def test_restore_parsed():
    rec = Recorder(claude(data={"patient_ref": "[NAME_1]", "count": 1}))
    res = make(rec).run("claude-sonnet-4-5", "s", NOTE, response_model=Answer, restore_phi=True)
    assert res.parsed.patient_ref == "Abhinav" and isinstance(res.parsed, Answer)


# ---- security rules

def test_rule1_no_phi_in_result_outputs_or_logs(caplog):
    caplog.set_level(logging.DEBUG, logger="model_router")
    rec = Recorder(openai("Done for [NAME_1]"))
    r = make(rec, verbose=True)
    res = r.run("gpt-4o", "s", "Records for Abhinav Kumar, DOB 14/03/1980, MRN 0048213, ph 8105674887",
                attachments=[Doc(title="note for Abhinav", content="ABHINAV seen. Email abhinav.k@example.com")],
                phi=PHI)
    assert res.ok
    outputs = [json.dumps(res.to_dict()), res.summary(), repr(res), str(res), caplog.text]
    for out in outputs:
        for value in PHI_VARIANTS:
            assert value.lower() not in out.lower(), value


def test_rule2_http_body_has_no_known_value_in_any_variant():
    rec = Recorder(openai())
    r = make(rec)
    r.run("gpt-4o", "s", "Abhinav Kumar (MRN 00-48213) DOB 14/03/1980 ph +91 81056 74887 KUMAR, ABHINAV",
          attachments=[Doc(title="Abhinav", content="Mail abhinav.k@example.com, born March 14, 1980")],
          history=[Message(role="user", content="earlier about A. Kumar")], phi=PHI)
    r.run("claude-sonnet-4-5", "s", "abhinav kumar 8105674887", phi=PHI)
    for req in rec.requests:
        text = req.content.decode().lower()
        for value in PHI_VARIANTS + ["a. kumar", "march 14, 1980", "00-48213"]:
            assert value.lower() not in text, value


def test_rule3_redaction_exception_means_zero_requests(monkeypatch):
    from model_router.redaction.detectors import known as known_mod
    real = known_mod.KnownDetector.detect
    state = {"n": 0}

    def miss_first(self, text, p):
        state["n"] += 1
        return [] if state["n"] == 1 else real(self, text, p)
    monkeypatch.setattr(known_mod.KnownDetector, "detect", miss_first)
    rec = Recorder(openai())
    res = make(rec).run("gpt-4o", "s", "note on zorblax", phi=KnownPHI(first_name="Zorblax"))
    assert res.error.kind == "redaction" and res.attempts == 0 and rec.requests == []
    assert res.redaction.error and res.error.details["kinds"] == ["name"]


def test_rule3_spacy_missing_means_zero_requests(monkeypatch):
    from model_router.redaction.detectors import names_ner
    monkeypatch.setattr(names_ner, "_nlp", None)
    import spacy

    def boom(*a, **k):
        raise OSError("missing")
    monkeypatch.setattr(spacy, "load", boom)
    rec = Recorder(openai())
    res = make(rec).run("gpt-4o", "s", NOTE)
    assert res.error.kind == "redaction" and rec.requests == []


def test_rule4_system_documents_schema_not_redacted_but_warned(caplog):
    from model_router.common import logging as rlog
    rlog._warned.clear()
    caplog.set_level(logging.WARNING, logger="model_router")
    rec = Recorder(openai())
    make(rec).run("gpt-4o", "About Abhinav.", "q", documents=[Doc(title="SOP", content="Abhinav rules")],
                  phi=KnownPHI(first_name="Abhinav"))
    system = rec.bodies[0]["messages"][0]["content"]
    assert "About Abhinav." in system and "Abhinav rules" in system
    assert "appears in system" in caplog.text and "appears in documents" in caplog.text
    assert "Abhinav" not in caplog.text


def test_redact_system_option():
    rec = Recorder(openai())
    make(rec).run("gpt-4o", "About Abhinav.", "q", phi=KnownPHI(first_name="Abhinav"), redact_system=True)
    assert "Abhinav" not in rec.bodies[0]["messages"][0]["content"]


def test_rule5_restore_only_after_response():
    seen = []

    def handler(request):
        seen.append(request.content.decode())
        return openai("[NAME_1]")
    res = make(handler).run("gpt-4o", "s", NOTE, restore_phi=True)
    assert "Abhinav" not in seen[0] and res.text == "Abhinav"
    assert res.redaction.sent[-1]["content"].endswith("[NAME_1] - Ph: [PHONE_1]")


def test_vault_never_serialised():
    res = make(Recorder(openai())).run("gpt-4o", "s", NOTE)
    d = res.to_dict()
    assert "_vault" not in d and "vault" not in json.dumps(d).lower() and "Abhinav" not in repr(res)


# ---- api singleton

def test_module_functions_use_one_router():
    r = make(Recorder(openai("pong")))
    api.set_router(r)
    try:
        assert api.router_run("gpt-4o", "s", "ping").text == "pong"
        assert asyncio.run(api.arouter_run("gpt-4o", "s", "ping")).text == "pong"
        assert api.router_detect(NOTE).text.endswith("[NAME_1] - Ph: [PHONE_1]")
        assert api.get_router() is r
    finally:
        api.set_router(None)


def test_check_connection():
    rec = Recorder(httpx.Response(200, json={"data": []}))
    status = make(rec).check_connection()
    assert status.connected and str(rec.requests[0].url) == ENDPOINT + "openai/v1/models"
    assert make(Recorder(httpx.Response(401))).check_connection().connected is False


# ---- reasoning effort

def test_luna_gets_medium_reasoning_and_no_temperature():
    rec = Recorder(openai())
    assert make(rec).run("gpt-6-luna", "s", "q").ok
    assert rec.bodies[0]["reasoning_effort"] == "medium" and "temperature" not in rec.bodies[0]


def test_other_models_get_no_reasoning_effort():
    rec = Recorder(openai())
    make(rec).run("gpt-4o", "s", "q")
    assert "reasoning_effort" not in rec.bodies[0] and rec.bodies[0]["temperature"] == 0


def test_reasoning_effort_by_deployment_alias_and_per_call():
    rec = Recorder(openai())
    router = make(rec, deployments={"prod-luna": "gpt-6-luna"})
    router.run("prod-luna", "s", "q")
    router.run("gpt-6-luna", "s", "q", reasoning_effort="high")
    router.run("gpt-6-luna", "s", "q", reasoning_effort=None)
    assert [b.get("reasoning_effort") for b in rec.bodies] == ["medium", "high", None]
    assert rec.bodies[2]["temperature"] == 0


def test_a_deployment_that_rejects_reasoning_effort_is_called_again_without_it():
    rec = Recorder(httpx.Response(400, json={"error": {"message": "Unrecognized request argument: reasoning_effort"}}),
                   openai())
    res = make(rec).run("gpt-6-luna", "s", "q")
    assert res.ok and "reasoning_effort" in rec.bodies[0] and "reasoning_effort" not in rec.bodies[1]


def test_reasoning_tokens_are_counted():
    reply = httpx.Response(200, json={"id": "c", "model": "gpt-6-luna", "choices": [
        {"message": {"content": "hi"}, "finish_reason": "stop"}], "usage": {
        "prompt_tokens": 100, "completion_tokens": 300, "completion_tokens_details": {"reasoning_tokens": 250}}})
    res = make(Recorder(reply)).run("gpt-6-luna", "s", "q")
    assert (res.usage.output_tokens, res.usage.reasoning_tokens) == (300, 250)
