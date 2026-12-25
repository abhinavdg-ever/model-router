# router_api

HTTP API over `model_router`. Same redaction, same results, plus file uploads. Every model call goes
through `ModelRouter.run`, so the five security rules in [model_router/README.md](../model_router/README.md)
apply unchanged.

```bash
pip install -r router_api/requirements.txt
python -m spacy download en_core_web_sm
# in .env: MODEL_ROUTER_API_KEYS and/or MODEL_ROUTER_API_PASSWORDS
python -m router_api                               # 127.0.0.1:8080
```

Running it on Windows, macOS/Linux, Docker or a VM: [docker/model-router/README.md](../docker/model-router/README.md).

Azure settings come from `model_router/router_config.json` (or `MODEL_ROUTER_CONFIG` and the `AZURE_*`
variables), exactly as for the package.

## Security

- Every `/v1` route needs an `X-API-Key` header holding an **API key** (`MODEL_ROUTER_API_KEYS`, for
  systems) or an **access password** (`MODEL_ROUTER_API_PASSWORDS`, for people). Keys are compared in
  constant time.
- Access passwords are made with `python -m router_api.passwords new <label>`: it prints the password to
  hand over and a `label=sha256...` entry for `.env`. Only the salted hash is stored. The label shows in
  the logs (`password:alice POST /v1/run`) and in usage records; delete the entry to revoke one person.
- `/docs` (Swagger) and `/openapi.json` ask for a browser login: any username, an API key or access
  password as the password. In Swagger, press **Authorize** and paste it once to try the routes.
- The service will not start without a key or password. `MODEL_ROUTER_API_NO_AUTH=true` turns auth off
  for local development only.
- `MODEL_ROUTER_API_DOCS=false` removes the Swagger pages entirely (production).
- Responses carry `Cache-Control: no-store`. Validation errors never echo the submitted values. Unexpected
  errors return `internal error` and log only the exception type.
- It listens on 127.0.0.1 by default. Put TLS in front (a reverse proxy, Azure App Service, Container Apps)
  before setting `MODEL_ROUTER_API_HOST=0.0.0.0`: the key and patient files travel in the request.
- Swagger UI loads its JavaScript and CSS from the jsDelivr CDN. Where that is not allowed, set
  `MODEL_ROUTER_API_DOCS=false` and use `/openapi.json` with your own tooling.

## Routes

| Route | |
| --- | --- |
| `POST /v1/run` | JSON body. Same arguments as `router_run`, plus `response_schema` (JSON Schema) and `images` (reference pictures such as SOP screenshots: `{"title", "media_type", "data"}` in base64; up to 20, 5 MB each; sent as they are, never redacted, so keep patient details out) |
| `POST /v1/run/files` | Multipart form: `attachments` (patient files, redacted) and `documents` (SOPs, not redacted) |
| `GET /v1/usage/{request_id}` | Tokens and cost recorded under a request ID |
| `GET /v1/usage` | The latest request IDs with totals |
| `POST /v1/redact` | Local redaction of text. Nothing is sent |
| `POST /v1/redact/file` | Local redaction of an uploaded file. Nothing is sent |
| `GET /v1/deployments/{model}` | Is this deployment there? One 1-token probe |
| `POST /v1/deployments/check` | `{"models": [...]}`, checked in parallel |
| `GET /v1/connection` | Can the resource be reached? No model call |
| `POST /v1/cost` | Price a token count from the config |
| `GET /health` | Liveness, no auth, no details |

`/v1/run` and `/v1/run/files` return 200 with `ok` and `error.kind` for anything that reaches the model,
as `router_run` does. 4xx means the request itself was wrong: 401 key, 413 file too large or too many files,
415 file type, 422 validation or unreadable file.

### Files

Text formats (`.txt .md .csv .json .xml .html .hl7 .log .yaml`), PDF with a text layer (via pypdf) and
DOCX. Scanned PDFs and images are refused with 422: run OCR first. Each file becomes a `Doc` titled with
its file name. Limits: `MODEL_ROUTER_API_MAX_FILE_MB` (10) per file, `MODEL_ROUTER_API_MAX_FILES` (20) per
request.

```bash
curl -H "X-API-Key: $KEY" http://127.0.0.1:8080/v1/run/files \
  -F model=gpt-4o \
  --form-string "system=Answer in one short line." \
  --form-string "user=What was the HbA1c?" \
  -F attachments=@note.pdf \
  -F documents=@sop.docx \
  --form-string 'phi={"firstname": "Maria", "lastname": "Gonzalez"}' \
  --form-string 'response_schema={"type": "object", "properties": {"hba1c": {"type": "number"}}, "required": ["hba1c"]}'
```

Only `model`, `system` and `user` are required. `phi`, `response_schema` and `history` are JSON strings in the
form; `restore_phi`, `redact_system` and `return_found_phi` are `true`/`false`, off by default.

### Structured output over HTTP

`response_schema` is a JSON Schema object. It is turned into a Pydantic model and handled as
`response_model` is in the package: strict schema to GPT, a forced tool to Claude, validation, one repair.
Supported: objects, arrays, string/number/integer/boolean/null, `enum`, `const`, `anyOf`/`oneOf`, type
lists, `date` and `date-time` formats, local `$ref` in `$defs`. Recursive schemas are refused (422).

### Getting PHI back

The response never holds real values unless asked. `restore_phi: true` puts them back into `text` and
`parsed`; `return_found_phi: true` adds `found_phi` (removed values by kind). Use either only when the
caller is allowed to see the patient data.

## Settings

| Variable | Default | |
| --- | --- | --- |
| `MODEL_ROUTER_API_KEYS` | none | API keys for systems. Comma-separated, 24+ characters each |
| `MODEL_ROUTER_API_PASSWORDS` | none | Access passwords for people, as `label=hash` entries. Keys or passwords required |
| `MODEL_ROUTER_API_USAGE_LOG` | none | File to append usage records (JSON lines) to |
| `MODEL_ROUTER_API_NO_AUTH` | `false` | Local development only |
| `MODEL_ROUTER_API_DOCS` | `true` | Swagger at `/docs` behind a login |
| `MODEL_ROUTER_API_HOST` / `_PORT` | `127.0.0.1` / `8080` | |
| `MODEL_ROUTER_API_MAX_FILE_MB` | `10` | Per file |
| `MODEL_ROUTER_API_MAX_FILES` | `20` | Per request |
| `MODEL_ROUTER_API_CORS` | none | Comma-separated origins, when a browser app calls the API |

Run several workers with `uvicorn "router_api.app:create_app" --factory --workers 4`. Each worker loads
spaCy once (about 1.5 s) before it accepts requests.

## Tests

```bash
pytest -q router_api/tests      # offline: Azure is a mock transport
```

Hosting (Docker, Container Apps, AKS): see the root [README](../README.md#9-host-it).
