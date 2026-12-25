# model_router

`router_run()` removes PHI on your machine, calls a GPT or Claude deployment on one Azure AI Foundry
resource, and returns a validated Pydantic object with token counts and cost. It never raises during a
call: every failure is `result.ok == False` with `result.error.kind`.

The full guide, with diagrams, worked examples and the redaction method, is in
[docs/Model Router – Overview and Usage Guide](../docs/model_router/MODEL_ROUTER_GUIDE.md)
([.docx](../docs/model_router/Model%20Router%20Architecture%20and%20Usage%20Guide.docx)).

## Setup

```bash
pip install -r model_router/requirements.txt
python -m spacy download en_core_web_sm
cp model_router/router_config.example.json model_router/router_config.json   # set azure_endpoint, azure_api_key
python -m model_router connection        # {"connected": true, ...}
python -m model_router redact "Get all Medical records for Abhinav - Ph: 8105674887"
# {"text": "Get all Medical records for [NAME_1] - Ph: [PHONE_1]", "counts": {"name": 1, "phone": 1}}
python demo.py                           # offline examples; python demo.py --live for real calls
```

`router_config.json` holds the key: keep it out of git. Keys starting with `_` are notes and are ignored; any other unknown key
is rejected. `AZURE_AI_ENDPOINT`, `AZURE_AI_API_KEY` and
`MODEL_ROUTER_AUTH` override it; `MODEL_ROUTER_CONFIG` points at another file. Unknown keys are rejected.
Prices in `router_config.example.json` are USD per 1M tokens. The GPT models use Azure Global Standard
rates from the Azure Retail Prices API (checked 2026-12-15); Data Zone and Regional deployments cost about 10%
more. Claude uses Anthropic's list price, which is how Foundry bills it through the Marketplace. Price lookup
uses the longest matching prefix, so give each model variant its own entry, and map custom deployment
names in `deployments`.

## Entra ID instead of an API key

Set `"auth_method": "entra_id"` (or `MODEL_ROUTER_AUTH=entra_id`) and `pip install azure-identity`. Both Azure
OpenAI and Claude deployments then get `Authorization: Bearer <token>` for `entra_scope` instead of the key.
Which identity is used:

| Settings | Credential |
| --- | --- |
| `entra_tenant_id` + `entra_client_id` + `entra_client_secret` | Service principal (app registration) |
| `entra_client_id` only | User-assigned managed identity |
| none | `DefaultAzureCredential`: `az login`, managed identity, or `AZURE_*` environment variables |

`AZURE_TENANT_ID`, `AZURE_CLIENT_ID` and `AZURE_CLIENT_SECRET` override the file. The identity needs the
**Cognitive Services OpenAI User** (or **Azure AI User**) role on the resource. Tokens are cached until 5
minutes before expiry. `python -m model_router check` shows which credential is in use (never the secret).
A refused token is `kind=auth_error`; a missing package or an incomplete service principal is `kind=config`.

## Use

```python
from model_router import router_run, Doc, KnownPHI

res = router_run(
    "gpt-4o",                                        # claude-* goes to Claude, anything else to Azure OpenAI
    system="Turn the service note into a list of records to fetch. Follow the SOP.",
    user="Get all Medical records for Abhinav - Ph: 8105674887",
    documents=[Doc(title="Retrieval SOP", content=sop)],       # not redacted, cached
    attachments=[Doc(title="note.txt", content=file_text)],    # always redacted
    phi=KnownPHI.from_request(request_details),                # every field optional
    response_model=RecordRequest,                              # Pydantic class -> res.parsed
)
if res.ok:
    res.parsed                 # RecordRequest, with placeholders such as "[NAME_1]"
    res.found_phi()            # {"name": ["Abhinav"], "phone": ["8105674887"]}, this machine only
else:
    res.error.kind             # redaction | config | auth_error | not_deployed | rate_limited |
                               # unreachable | bad_request | format | error
res.usage, res.cost.usd, res.redaction.sent    # exactly what Azure saw
```

Other entry points: `await arouter_run(...)` (same arguments), `router_detect(text, phi)` (local only),
and `ModelRouter(RouterConfig(...))` with `.run()`, `.detect()`, `.check_connection()` for services and
tests with their own config.

### Is a model deployed?

```python
from model_router import router_check_deployment, get_router

s = router_check_deployment("gpt-4o")      # DeploymentStatus
s.deployed     # True, False, or None when it could not be told
s.kind         # None | not_deployed | auth_error | unreachable | config | rate_limited | bad_request
get_router().check_deployments(["gpt-4o", "claude-haiku-4-5"])   # in parallel, in the order given
```

Each check sends a fixed one-word prompt with `max_tokens` 1: no PHI, a few tokens of cost. 200, 429 and
other 400s mean the deployment exists; 404 or `DeploymentNotFound` means it does not; 401/403 and network
errors leave `deployed` as `None`. `check_connection()` only reaches the resource and costs nothing, but
cannot tell whether a given deployment exists.

| Argument | Default | |
| --- | --- | --- |
| `model`, `system`, `user` | required | `system` is not redacted; `user` is |
| `documents` | none | SOPs, policies, measure specs. Not redacted, cached |
| `attachments` | none | Patient files. Always redacted, never cached |
| `response_model` | none | Pydantic class; one repair attempt, then `kind=format` |
| `phi` | none | `KnownPHI.from_request(details)` |
| `history` | none | Earlier turns. Redacted, same placeholders |
| `temperature` | config (0) | `None` = not sent; dropped automatically if a model refuses it |
| `max_tokens`, `timeout_s` | config (1024, 60) | Reasoning tokens count toward `max_tokens` |
| `reasoning_effort` | config `reasoning_effort` (gpt-6-luna: `medium`; others none) | `none` to `xhigh`; `None` = not sent. With it, no temperature is sent; dropped automatically if a deployment refuses it. `usage.reasoning_tokens` counts them (also in `output_tokens`) |
| `images` | none | Reference pictures (`Image`: title, media_type, base64 data), e.g. SOP screenshots; never redacted |
| `restore_phi` | False | Put real values back into `text`/`parsed`, locally, after the reply |
| `redact_system` | False | Also redact the system prompt |
| `redact` | config (true) | `False` with attachments needs `allow_unredacted: true` |

## Documents versus attachments

**Documents** are reference material with no patient data: SOPs, policies, measure specs. They go in the
system prompt after your instructions, are sent as written, and are marked cacheable (Claude
`cache_control`; Azure OpenAI caches the fixed prefix automatically). **Attachments** are patient files and
record text. They go in the final user turn before the question and are always redacted. If you are not
sure, it is an attachment.

## What is removed

Name, DOB, phone, MRN / member ID, email and SSN are always removed; there is no switch. Aadhaar is
removed by default (`redact_aadhaar`). Service dates, ages, ZIP codes, addresses, LOINC / CPT / ICD / NPI
codes and drug names are kept. Five detectors propose spans, the strongest wins, and a leak check re-runs
the known-value search on the result:

| | Detector | Priority |
| --- | --- | --- |
| D1 | Values from `KnownPHI`, in any case, order, date format, phone or MRN formatting | 100 |
| D2 | Labels (`DOB:`, `MRN:`, `Patient:`, `Ph:`), titles (`Dr.`, `Mrs.`, `Shri`), email, SSN, Aadhaar, phone shapes, custom patterns | 80 |
| D3 | Phileas phone, email, SSN and identifier filters (offsets only) | 60 |
| D5 | First/last-name lists, only with evidence nearby | 50 |
| D4 | spaCy `en_core_web_sm` PERSON entities, filtered | 40 |

A name found anywhere in a call is removed from every part of that call, and one person keeps one
placeholder across the question, attachments and history. Grow `redaction/data/allowlist.txt` (or point
`redaction.allowlist_path` at your own) when a drug or test is mistaken for a name.

## The 5 security rules

1. Original user text, attachments, `KnownPHI`, the vault and `found_phi()` never appear in `to_dict()`,
   `summary()`, `repr()`, log records or exception messages.
2. With redaction on, the HTTP body contains no `KnownPHI` value in any variant.
3. A redaction error, a leak, or a missing spaCy model means zero HTTP requests (`kind=redaction`).
4. `system`, `documents` and schema descriptions are not redacted; the router warns once if a known value
   appears in them. Keep PHI out of them.
5. `restore_phi` runs only after the reply arrives and changes only the local result. A restored result's
   `text` holds real PHI: `summary()` hides it and the log line carries only redaction, usage, cost and error.

Each rule has a test in `tests/test_router.py`.

## CLI

```bash
python -m model_router connection
python -m model_router check gpt-4o claude-haiku-4-5      # config (no secrets), connection, deployed or not
python -m model_router redact "Pt: RAO, SURESH | Mob 98450 12345" --phi '{"firstname": "Suresh"}'
python -m model_router cost gpt-4o --input 1450 --output 190
python -m model_router run gpt-4o --user "Which LOINC code is HbA1c?" --summary
```

## Tests

```bash
pytest -q model_router/tests                     # offline, httpx.MockTransport
python model_router/tests/bench_redaction.py     # warm p95 < 20 ms per 2,000 chars; cold start < 2 s
MODEL_ROUTER_LIVE=1 MODEL_ROUTER_LIVE_GPT=gpt-4o MODEL_ROUTER_LIVE_CLAUDE=claude-haiku-4-5 \
  pytest -q model_router/tests/test_live.py      # real deployments
```

Fixture notes in `tests/fixtures/notes/` are synthetic: made-up identities only.

## Layout

```
model_router/
  api.py  router.py  prompt.py  structured.py  __main__.py
  common/      config, schemas, http (the only network code), auth, pricing, logging
  redaction/   spans, vault, dates, leak, detectors/ (D1-D5), data/ (name lists, allowlist)
  providers/   azure_openai.py, azure_claude.py
  tests/
```

`common/` imports nothing else from the package; `redaction/` and `providers/` never import each other.
