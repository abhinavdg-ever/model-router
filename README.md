# model-router

Call GPT or Claude deployments on one Azure AI Foundry resource with PHI removed on your machine first.
Names, DOB, phone, MRN, email and SSN are replaced with placeholders such as `[NAME_1]` locally (rules,
name lists, Phileas and spaCy; no LLM), only the placeholders are sent, and you get back the answer,
token counts and cost.

| Part | What it is | Run it |
| --- | --- | --- |
| `model_router/` | The Python package | `from model_router import router_run` |
| `router_api/` | HTTP API over the package, with file uploads | `python -m router_api` (port 8080) |
| `inclusion_api/` | Service note + SOPs in, documents to include and exclude out | `python -m inclusion_api` (port 8081) |

- [1. Install](#1-install)
- [2. Provide the keys](#2-provide-the-keys)
- [3. Check the setup](#3-check-the-setup)
- [4. Use it from Python](#4-use-it-from-python)
- [5. Use the HTTP API](#5-use-the-http-api)
- [6. Inclusion/exclusion API](#6-inclusionexclusion-api)
- [API reference](#api-reference)
- [7. Command line](#7-command-line)
- [8. What is redacted, and what is not](#8-what-is-redacted-and-what-is-not)
- [9. Host it](#9-host-it)
- [10. Troubleshooting](#10-troubleshooting)

## 1. Install

Python 3.11 or newer.

```bash
git clone https://github.com/abhinavdg-ever/model-router.git
cd model-router
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt            # package + both APIs
python -m spacy download en_core_web_sm
```

Only need the package? `pip install -r model_router/requirements.txt` is enough.
For Entra ID instead of an Azure key, also `pip install azure-identity`.

## 2. Provide the keys

| Secret | What it is | Where it goes |
| --- | --- | --- |
| Azure key | Lets this code call your Azure AI Foundry resource | `AZURE_AI_API_KEY` in `.env` |
| API keys | Let systems call the HTTP services. You make these up | `MODEL_ROUTER_API_KEYS`, `INCLUSION_API_KEYS` |
| Access passwords | Let people use the services and Swagger. You hand them out | `MODEL_ROUTER_API_PASSWORDS`, `INCLUSION_API_PASSWORDS` (hashes only) |

Each service needs at least one API key or access password.

### `.env`

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"   # run once per API key you need
```

Edit `.env`:

```bash
AZURE_AI_ENDPOINT=https://<resource>.services.ai.azure.com/
AZURE_AI_API_KEY=<Azure portal: resource > Keys and Endpoint>
MODEL_ROUTER_API_KEYS=<a generated key>
INCLUSION_API_KEYS=<another generated key>
```

### Access passwords for people

An access password works like an API key (same `X-API-Key` header, same Swagger login) but is meant
to hand to a person. Each has a label, so logs and usage show who called, and one can be revoked alone.

```bash
python -m router_api.passwords new alice                            # for the model-router service
python -m router_api.passwords new alice --service inclusion-api    # for the inclusion-api service
```

It prints the password (give it to Alice privately; it is not stored anywhere) and an entry such as
`alice=sha256.p0Q2...` to paste into `.env`:

```bash
INCLUSION_API_PASSWORDS=alice=sha256.p0Q2...,coding-team=sha256.Hk7d...
```

Restart the service after changing it. Revoke: delete the entry and restart.

- `.env` is read from the folder you run in by `python -m router_api`, `python -m inclusion_api`,
  `python -m model_router` and `demo.py`. `MODEL_ROUTER_ENV_FILE=/path/to/file` points elsewhere.
- Variables already set in the environment win, so on a server set them as real environment variables
  or secrets instead of a file (section 9).
- Several keys per service, comma-separated, let you rotate: add the new key, move callers, drop the old.
- `.env` is gitignored. Never commit it.
- When you `import model_router` in your own app, `.env` is not read for you: set the variables, or call
  `from model_router.common.envfile import load_env_file; load_env_file()` at start-up.

### Model settings: `router_config.json` (optional)

Prices, timeouts, retries, deployment aliases and redaction options. The defaults work; copy the example
when you want to change them:

```bash
cp model_router/router_config.example.json model_router/router_config.json
```

Environment variables override the file. Field list: [model_router/README.md](model_router/README.md).

### Entra ID instead of the Azure key

```bash
MODEL_ROUTER_AUTH=entra_id
AZURE_TENANT_ID=...         # all three for a service principal;
AZURE_CLIENT_ID=...         # only AZURE_CLIENT_ID for a user-assigned managed identity;
AZURE_CLIENT_SECRET=...     # none of them for az login or a system-assigned identity
```

Give the identity the **Cognitive Services OpenAI User** role on the resource.

## 3. Check the setup

```bash
python -m model_router check gpt-4o claude-haiku-4-5
```

Prints the config without secrets, the credential in use, whether the endpoint answers, and for each
model `"deployed": true` or `false`. Each model check costs a few tokens.

```bash
python demo.py            # offline: redaction examples, nothing is sent
python demo.py --live     # real calls to gpt-4o and claude-haiku-4-5
```

## 4. Use it from Python

```python
from model_router import router_run

res = router_run("gpt-4o", system="You are a clinical coding assistant.", user="Which LOINC code is HbA1c?")
print(res.ok, res.text, res.usage.total_tokens, res.cost.usd)
```

`router_run` never raises during a call. Check `res.ok`; on failure `res.error.kind` says why
(`not_deployed`, `auth_error`, `rate_limited`, `unreachable`, `redaction`, `format`, ...).

### With patient data

```python
from model_router import router_run, KnownPHI, Doc

res = router_run(
    "claude-haiku-4-5",
    system="Summarise the record in one line. Refer to people by their placeholders.",
    user="Get all Medical records for Abhinav - Ph: 8105674887",
    phi=KnownPHI.from_request({"firstname": "Abhinav", "phone": "8105674887"}),   # what you already know
    attachments=[Doc(title="note.txt", content=open("note.txt").read())],        # always redacted
    documents=[Doc(title="SOP", content=sop_text)],                              # not redacted, cached
    restore_phi=True,                                                            # real names back, locally
)
res.redaction.sent      # exactly what Azure saw
res.found_phi()         # what was removed, on this machine only
```

`phi` is optional; it makes redaction exact for the identities you already know.

### Structured answers

```python
from pydantic import BaseModel

class LabResult(BaseModel):
    test: str
    value: float
    unit: str

res = router_run("gpt-4o", system="Extract the lab result.", user="HbA1c 7.9 % on 2026-10-02",
                 response_model=LabResult)
res.parsed.value        # 7.9, validated; one automatic repair if the model gets the shape wrong
```

### Is a model deployed?

```python
from model_router import router_check_deployment
router_check_deployment("gpt-4o").deployed      # True / False / None (couldn't tell: auth or network)
```

Async code: `await arouter_run(...)`, same arguments. Redaction only, nothing sent:
`router_detect(text, phi)`.

## 5. Use the HTTP API

```bash
python -m router_api            # reads .env; http://127.0.0.1:8080
```

### Test UI

`frontend-test/` is a browser UI for both services: inclusion / exclusion requests with the answer as a table
(or raw JSON) and the SOPs applied, and plain model calls. It asks for the shared test password. See
[frontend-test/README.md](frontend-test/README.md); `GET /v1/models` lists the models it offers.

### Swagger

Open http://127.0.0.1:8080/docs. The browser asks for a login: **any username, your access password
(or an API key) as the password**. Then press **Authorize**, paste the same value into `X-API-Key`, and
use **Try it out** on any route. File routes show a file picker.

### From code or curl

Every `/v1` call sends an API key or access password in the `X-API-Key` header.

```bash
KEY=<API key or access password>

curl -s http://127.0.0.1:8080/v1/run -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"model": "gpt-4o", "system": "Be brief.", "user": "Which LOINC code is HbA1c?"}'

# files: attachments are redacted, documents are not
curl -s http://127.0.0.1:8080/v1/run/files -H "X-API-Key: $KEY" \
  -F model=gpt-4o \
  --form-string "system=Answer in one line." \
  --form-string "user=What was the HbA1c?" \
  -F attachments=@note.pdf \
  -F documents=@sop.docx

curl -s http://127.0.0.1:8080/v1/deployments/gpt-4o -H "X-API-Key: $KEY"

curl -s http://127.0.0.1:8080/v1/redact -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"text": "Get all Medical records for Abhinav - Ph: 8105674887"}'
```

```python
import httpx

api = httpx.Client(base_url="http://127.0.0.1:8080", headers={"X-API-Key": KEY}, timeout=120)
r = api.post("/v1/run", json={"model": "gpt-4o", "system": "Be brief.", "user": "Which LOINC code is HbA1c?"})
print(r.json()["text"])

with open("note.pdf", "rb") as f:
    r = api.post("/v1/run/files", data={"model": "gpt-4o", "system": "Summarise.", "user": "Summarise the note"},
                 files=[("attachments", ("note.pdf", f, "application/pdf"))])
```

| Route | |
| --- | --- |
| `POST /v1/run` | JSON. Same arguments as `router_run`; `response_schema` (JSON Schema) for structured answers |
| `POST /v1/run/files` | Form with file uploads: text, PDF with a text layer, DOCX |
| `POST /v1/redact`, `/v1/redact/file` | Redaction only |
| `GET /v1/deployments/{model}`, `POST /v1/deployments/check` | Deployed or not |
| `GET /v1/connection` | Endpoint reachable? No model call |
| `POST /v1/cost` | Price a token count |
| `GET /v1/usage/{request_id}`, `GET /v1/usage` | Tokens and cost per request ID |

Every response carries a `request_id`: yours (the `request_id` field or an `X-Request-ID` header) or a
generated one. A call that reaches the model returns 200 with `ok` and `error.kind`. 401 means a missing or wrong key;
413, 415 and 422 mean a problem with the request or a file. More: [router_api/README.md](router_api/README.md).

## 6. Inclusion/exclusion API

A separate service with one POST: the ROI request in, the documents to retrieve for each patient out. Its model
calls go through the model-router service (`INCLUSION_API_ROUTER_URL`), which redacts and keeps tokens and cost.

```bash
python -m router_api            # port 8080
python -m inclusion_api         # port 8081; http://127.0.0.1:8081/docs
```

`request.json`:

```json
{
  "requestId": "1512394", "chaseId": "10402", "source": "ROI",
  "ehr": "33333333",
  "facility": {"facilityId": "22222227", "facilityName": "Copper Queen"},
  "project": {"projectName": "Project A 2026", "clientName": "Client A"},
  "patients": [{"patientRef": "P2", "patientId": "MRN-0002", "firstName": "TEST", "lastName": "PATIENT 2",
                "dateOfBirth": "1958-05-18", "memberId": "MBR-0002", "specialInstructions": ""}],
  "serviceNote": "Most recent EKG and all office visits from 1/1/2025 through 2026 YTD",
  "dateRange": {"from": "2025-01-01", "to": "2026-12-09"}
}
```

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion -H "X-API-Key: $KEY" -H "Content-Type: application/json" --data @request.json
curl http://127.0.0.1:8081/v1/inclusion-exclusion/1512394:P2 -H "X-API-Key: $KEY"   # one patient's answer again
```

Each patient's `documents` is the list to retrieve: `documentType`, `loincCodes` (FHIR) or `tabs` (browser),
`specialInstructions` (e.g. "Most recent 1 only"), `dosFrom`, `dosTo`, `dosSpecificDates`. The EHR, facility
and client pick the SOPs in `sops/` and whether it is FHIR or browser. `inclusion` and `exclusion` hold every
decision with its reason; `needsReview` the questions a person should answer.

Full reference: [inclusion_api/README.md](inclusion_api/README.md).

## API reference

Both services take an API key or access password in the `X-API-Key` header on every `/v1` route.
Swagger at `/docs` (login: any username, key or password as the password). `/health` needs no login.

**model-router** (port 8080)

| Method | Route | |
| --- | --- | --- |
| POST | `/v1/run` | Redact, call GPT or Claude, validate. JSON: `model`, `system`, `user`, `documents`, `attachments`, `phi`, `response_schema`, `request_id`, ... |
| POST | `/v1/run/files` | Form: `model`, `system`, `user`, `attachments` (files, redacted), `documents` (files, not redacted), `phi`, `response_schema`, `temperature`, `max_tokens`, `request_id`, ... |
| POST | `/v1/redact` | Redact text locally; nothing is sent |
| POST | `/v1/redact/file` | Redact an uploaded file locally; nothing is sent |
| GET | `/v1/deployments/{model}` | Is this model deployed? `deployed`: true / false / null |
| POST | `/v1/deployments/check` | Several at once: `{"models": ["gpt-4o", "claude-haiku-4-5"]}` |
| GET | `/v1/connection` | Can the Azure endpoint be reached? No model call |
| POST | `/v1/cost` | Price a token count |
| GET | `/v1/usage/{request_id}` | Tokens and cost recorded under a request ID |
| GET | `/v1/usage` | Latest request IDs with totals |

**inclusion-api** (port 8081)

| Method | Route | |
| --- | --- | --- |
| POST | `/v1/inclusion-exclusion` | The ROI request: `ehr`, `facility`, `project`, `patients`, `serviceNote`, `dateRange`, ... Returns per patient the documents with LOINC codes or tabs, special instructions and DOS |
| GET | `/v1/inclusion-exclusion/{request_id}` | One patient's answer again (`<requestId>:<patientRef>`), with its tokens and cost |
| GET | `/v1/connection` | Can the Azure endpoint be reached? No model call |

Details: [router_api/README.md](router_api/README.md), [inclusion_api/README.md](inclusion_api/README.md).

## 7. Command line

```bash
python -m model_router connection
python -m model_router check gpt-4o claude-haiku-4-5
python -m model_router redact "Pt: RAO, SURESH | Mob 98450 12345" --phi '{"firstname": "Suresh"}'
python -m model_router run gpt-4o --user "Which LOINC code is HbA1c?" --summary
python -m model_router cost gpt-4o --input 1450 --output 190
```

## 8. What is redacted, and what is not

| Part of the call | Redacted? |
| --- | --- |
| `user`, `history`, `attachments` | Always |
| `system` | No: your instructions. Keep PHI out, or pass `redact_system=True` |
| `documents` (SOPs) | No: they are cached for cost. Keep PHI out |

Removed: patient and relative names, names after a title (`Dr. [NAME_2]`), DOB, phone, MRN, email, SSN,
Aadhaar, labelled IDs, and any value you pass in `phi`. Kept: ages, visit and service dates, facility
names, codes and drug names. If anything known still appears after redaction, the call is stopped before
sending (`error.kind == "redaction"`).

## 9. Host it

Each service has its own Docker image and its own step-by-step guide for Windows (Command Prompt and
PowerShell), macOS/Linux, Docker on your computer, and a VM with Docker and HTTPS:

| Service | Dockerfile | Guide |
| --- | --- | --- |
| model-router (port 8080) | `docker/model-router/Dockerfile` | [docker/model-router/README.md](docker/model-router/README.md) |
| inclusion-api (port 8081) | `docker/inclusion-api/Dockerfile` | [docker/inclusion-api/README.md](docker/inclusion-api/README.md) |

Build from the repository root:

```bash
docker build -f docker/model-router/Dockerfile -t model-router .
docker build -f docker/inclusion-api/Dockerfile -t inclusion-api .

docker run -d --name model-router --env-file .env -e MODEL_ROUTER_API_HOST=0.0.0.0 -p 127.0.0.1:8080:8080 --restart unless-stopped model-router
docker run -d --name inclusion-api --env-file .env -e INCLUSION_API_HOST=0.0.0.0 -p 127.0.0.1:8081:8081 --restart unless-stopped inclusion-api
```

Or both at once: `docker compose up -d --build` (`docker-compose.yml`). For a Windows
desktop or a Linux VM on ports 1010 and 1011, follow [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

The images hold no secrets (endpoint, keys and passwords come from the environment), run as uid 10001
and log to stdout. spaCy loads at start-up (about 1.5 s) before the port opens. Prices and redaction
settings come from `router_config.example.json` in the image; to change them, mount your own file and
set `MODEL_ROUTER_CONFIG`.

### Push to Azure Container Registry

```bash
az acr login --name <registry>
docker tag inclusion-api <registry>.azurecr.io/inclusion-api:1.0
docker push <registry>.azurecr.io/inclusion-api:1.0
```

Or build in Azure without local Docker:
`az acr build --registry <registry> --image inclusion-api:1.0 --file docker/inclusion-api/Dockerfile .`
(and the same for `model-router`).

### Azure Container Apps (simplest)

```bash
az containerapp env create -g <rg> -n model-router-env -l <region>

az containerapp create -g <rg> -n inclusion-api --environment model-router-env \
  --image <registry>.azurecr.io/inclusion-api:1.0 --registry-server <registry>.azurecr.io \
  --target-port 8081 --ingress external --min-replicas 1 --cpu 1 --memory 2Gi \
  --secrets azure-key=<azure key> api-keys=<INCLUSION_API_KEYS value> passwords=<INCLUSION_API_PASSWORDS value> \
  --env-vars AZURE_AI_ENDPOINT=https://<resource>.services.ai.azure.com/ AZURE_AI_API_KEY=secretref:azure-key \
             INCLUSION_API_KEYS=secretref:api-keys INCLUSION_API_PASSWORDS=secretref:passwords INCLUSION_API_DOCS=false
```

Repeat with `-n model-router`, the `model-router` image, `--target-port 8080` and the `MODEL_ROUTER_API_*`
variables. Ingress
gives HTTPS. Use `--ingress internal` when only apps in the same environment call it.

### AKS

Per service: a Deployment with its image, the endpoint, keys and passwords from a Secret (or Key Vault
through the CSI driver), and a Service on 8080 or 8081. In outline:

```yaml
containers:
  - name: inclusion-api
    image: <registry>.azurecr.io/inclusion-api:1.0
    ports: [{containerPort: 8081}]
    env:
      - {name: AZURE_AI_ENDPOINT, value: "https://<resource>.services.ai.azure.com/"}
      - {name: INCLUSION_API_DOCS, value: "false"}
      - {name: AZURE_AI_API_KEY, valueFrom: {secretKeyRef: {name: model-router, key: azure-key}}}
      - {name: INCLUSION_API_KEYS, valueFrom: {secretKeyRef: {name: model-router, key: inclusion-api-keys}}}
      - {name: INCLUSION_API_PASSWORDS, valueFrom: {secretKeyRef: {name: model-router, key: inclusion-api-passwords}}}
    readinessProbe: {httpGet: {path: /health, port: 8081}}
    livenessProbe: {httpGet: {path: /health, port: 8081}}
    resources: {requests: {cpu: 250m, memory: 1Gi}, limits: {memory: 2Gi}}
    securityContext: {runAsNonRoot: true, runAsUser: 10001, allowPrivilegeEscalation: false}
```

With AKS workload identity, drop `AZURE_AI_API_KEY`, set `MODEL_ROUTER_AUTH=entra_id`, and give the
identity the Cognitive Services OpenAI User role on the resource.

### A VM

Docker plus Caddy for HTTPS, step by step: section 6 of
[docker/model-router/README.md](docker/model-router/README.md#6-run-on-a-vm-with-docker).

### Before going live

- HTTPS only: API keys and patient text travel in each request. Container Apps ingress, Application
  Gateway or an ingress controller provide it.
- Set `*_DOCS=false` in production, or keep Swagger only on an internal URL.
- Keys and password hashes in Key Vault or platform secrets, never in the image or in git. Use different
  keys per service and per calling system, one access password per person, and rotate by listing old
  and new together.
- Usage per request ID is kept in memory per replica; set `*_USAGE_LOG` to a file on a volume (or ship
  stdout logs) when you need it for billing or audit.
- Size: about 1 GB memory per worker (spaCy). Each request spends most of its time waiting on Azure, so
  2 workers or 2 replicas handle a steady load; scale on replicas.
- The Azure deployment's tokens-per-minute quota is usually the real limit: watch for `rate_limited`.
- Swagger loads its page assets from the jsDelivr CDN; where outbound internet is blocked, turn docs off.

## 10. Troubleshooting

| You see | Do this |
| --- | --- |
| `config`: azure_endpoint is not set | Set `AZURE_AI_ENDPOINT` in `.env`, and run from the folder that holds it |
| `auth_error` | Wrong Azure key, or the Entra identity lacks the role |
| `not_deployed` | The deployment name differs from the portal; `python -m model_router check <name>` |
| Service won't start: set ..._KEYS or ..._PASSWORDS | Add a key or a password entry to `.env` (or the container's env) |
| `..._PASSWORDS entry 1 (alice): not a password hash` | Paste the `label=sha256...` line the generator printed, not the password |
| 401 from the API | Send `X-API-Key` (key or access password); in Swagger, log in with it and press Authorize |
| 422 "no text found" on a PDF | It is a scan; run OCR first |
| First call slow | spaCy loads once per process; redaction then takes milliseconds |

More: package reference and security rules in [model_router/README.md](model_router/README.md),
architecture guide in [docs/model_router/MODEL_ROUTER_GUIDE.md](docs/model_router/MODEL_ROUTER_GUIDE.md),
spec in [docs/model_router/MODEL_ROUTER_SPEC.md](docs/model_router/MODEL_ROUTER_SPEC.md).

Tests (offline): `pytest -q model_router/tests router_api/tests inclusion_api/tests`.
All identities in examples are synthetic.
