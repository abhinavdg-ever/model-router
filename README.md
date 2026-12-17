# model-router

Call GPT or Claude deployments on one Azure AI Foundry resource with PHI removed on your machine first.
`router_run()` redacts names, DOB, phone, MRN, email and SSN locally (rules, name lists, Phileas and
spaCy `en_core_web_sm`; no LLM), sends only placeholders, and returns a validated Pydantic object with
token counts and cost. It never raises during a call.

```bash
pip install -r requirements.txt
python -m spacy download en_core_web_sm
cp model_router/router_config.example.json model_router/router_config.json   # endpoint + key; never commit it
python demo.py            # offline redaction examples
python demo.py --live     # real calls: plain text, structured output, attachments, restore_phi
```

```python
from model_router import router_run, KnownPHI

res = router_run("gpt-4o", system="Be brief.", user="Get all Medical records for Abhinav - Ph: 8105674887",
                 phi=KnownPHI.from_request(request_details))
res.ok, res.text, res.redaction.sent, res.found_phi(), res.usage, res.cost.usd
```

## HTTP API

`router_api/` serves the same calls over HTTP (FastAPI), with file uploads and Swagger behind a login:

```bash
pip install -r router_api/requirements.txt
export MODEL_ROUTER_API_KEYS="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m router_api       # http://127.0.0.1:8080/docs, password = the key
```

See [router_api/README.md](router_api/README.md).

- Package reference, security rules, CLI and tests: [model_router/README.md](model_router/README.md)
- Overview and usage guide: [docs/model_router/MODEL_ROUTER_GUIDE.md](docs/model_router/MODEL_ROUTER_GUIDE.md)
  ([.docx](docs/model_router/Model%20Router%20Architecture%20and%20Usage%20Guide.docx))
- Implementation specification: [docs/model_router/MODEL_ROUTER_SPEC.md](docs/model_router/MODEL_ROUTER_SPEC.md)

Tests: `pytest -q model_router/tests router_api/tests` (offline). All identities in examples and fixtures are synthetic.
