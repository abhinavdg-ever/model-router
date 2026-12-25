# inclusion_api

One POST: send the ROI request as the intake system has it, and get back, for each patient, the documents to
retrieve: LOINC codes (FHIR) or tabs (browser automation), special instructions and dates of service.

```
intake system --POST /v1/inclusion-exclusion--> inclusion_api --POST /v1/run--> router_api --> Azure OpenAI
                                                (SOP folder,                     (redaction,
                                                 FHIR or browser)                 tokens and cost)
```

- The EHR, facility and client in the request pick the SOPs from the `sops/` folder, and whether the records
  are pulled by FHIR or by browser automation.
- Every model call goes through `router_api` (`INCLUSION_API_ROUTER_URL`). The patient's details are removed
  there before anything is sent, and the tokens and cost are kept there under the patient's request ID.
- The model is `INCLUSION_API_MODEL` (default `gpt-4o`); a request may name another in `model`.

How to run it (Windows, macOS/Linux, Docker, VM): [docker/inclusion-api/README.md](../docker/inclusion-api/README.md).

## Request

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion -H "X-API-Key: $KEY" -H "Content-Type: application/json" -d '{
  "requestId": "1512394", "chaseId": "10402", "source": "ROI",
  "ehr": "33333333",
  "facility": {"facilityId": "22222227", "facilityName": "Copper Queen"},
  "project": {"projectName": "Project A 2026", "clientName": "Client A"},
  "patients": [{"patientRef": "P2", "patientId": "MRN-0002", "firstName": "TEST", "lastName": "PATIENT 2",
                "dateOfBirth": "1958-05-18", "memberId": "MBR-0002",
                "datesOfService": ["2025-01-10", "2025-04-09"], "specialInstructions": ""}],
  "serviceNote": "All medical records from 1/1/2025 through 2026 YTD",
  "dateRange": {"from": "2025-01-01", "to": "2026-12-09"}
}'
```

| Field | |
|---|---|
| `ehr` | EHR ID (`33333333`), or a name from its `aliases.txt` (`cerner`) |
| `facility.facilityId` | adds that facility's SOPs when it has a folder |
| `project.clientId` / `clientName` | adds that client's SOPs at the facility when it has a folder |
| `patients` | 1 to 50; each is answered separately, under request ID `<requestId>:<patientRef>` |
| `serviceNote`, `dateRange` | what is asked for; `dateRange` wins over the note's wording ("YTD") |
| `requestType` | optional, the ROI request type, one of: Continued Care, Transition of Care, Health Insurance, Patient/Individual, Others, Workers Compensation, Disability, Attorney, Life Insurance, HITECH, Subpoena, Government. For FHIR with no dates anywhere in the request, the EHR's `request_types.json` turns it into a date range (2 or 5 years back, or DOB to present; 5 years when not given) |
| `orderDate` | optional, `YYYY-MM-DD`: the order created date the range counts back from; default today |
| `billingType` | optional: `Billable` or `Non-Billable`; filled in from `requestType` |
| `retrievalType` | optional: `fhir` or `browser`, used only where no SOP folder sets it. The response's `retrievalType` says which was used |
| `model` | optional: another deployment than `INCLUSION_API_MODEL` |
| `sops` | optional: extra SOPs as `{title, content}`, applied after the folder's |

Names, DOB, patient ID and member ID are redacted before the model call; the model gets the age.

## Response

The POST answers with the retrieval bot's JSON only: an object for one patient, a list for several, in the
format of the EHR's `bot_format.json` (an EHR without one takes `sops/general/bot_format.json`). The
`X-Bot-Format` header names the file. If a patient's answer fails, the POST returns 502 with the patients and
errors instead of an incomplete bot JSON. Cerner's (FHIR) bot JSON keeps every document type with its own
LOINC codes, title keywords, special instructions and dates under `Documents`, so nothing of the answer is lost:

```json
{"emr_name": "cerner", "retrieval_type": "fhir", "chase_id": "CS-001", "patient_fname": "TEST", "...": "...",
 "Inclusion_LOINC": ["11524-6"],
 "Documents": [{"Document_Type": "Electrocardiogram (EKG)", "Category": "Cardiac Testing", "LOINC": ["11524-6"],
                "Tabs": [], "Title_Keywords": ["Electrocardiogram (EKG)"], "Exclude_Keywords": [],
                "Special_Instructions": "Most recent 1 only", "Instructions": "",
                "DateRange": {"From Date": "01/01/2025", "To Date": "12/09/2026"}, "Dates": []}],
 "DateRange": {"From Date": "01/01/2025", "To Date": "12/09/2026"}}
```

`?format=full` returns the whole answer instead (the test UI uses it), described below; so does
`GET /v1/inclusion-exclusion/{requestId}` per patient, and Cosmos keeps it.

With `format=full`, per patient, `documents` is the list to retrieve:

```json
{"documentType": "Electrocardiogram-EKG", "loincCodes": ["11524-6"], "tabs": [],
 "specialInstructions": "Most recent 1 only", "dosFrom": "2025-01-01", "dosTo": "2026-12-09", "dosSpecificDates": []}
```

- `subtypes`: the specific titles to search for and attach (from `document_types.json`);
  `instructions`: the standing instructions for that type or tab.
- FHIR: `loincCodes` (from the EHR's `document_types.json` where the type is there), `tabs` empty.
- Browser: `tabs` to open, `loincCodes` empty.
- `dosRule`: when the request gave no dates, where they came from, e.g. `Attorney (Billable): 5 years back
  from 2026-12-01; latest: Last 1 Specific Report for each Document; if none found: Extend the range`.
- `botPayload`: the retrieval bot's JSON for the patient, in the client's format, from the most specific
  `bot_format.json` in the SOP folder (`botFormat` names it); null when there is none. `ID` and
  `password` are always left empty for the bot to fill. Cerner has a FHIR one in the same shape (`Inclusion_LOINC`,
  `Title_Keywords`, `Exclusion_Documents`, `Special_Instructions`, no credentials).
- `sopDocuments`: the SOP files applied and the master files used. `GET /v1/sops/preview?path=<path>` returns a file's text as the
  model reads it, and `GET /v1/sops/file?path=<path>` the file itself (PDF and Word as the original). Only files
  inside the SOP folder are served.
- `inclusion` and `exclusion` hold every decision with its reason and SOP reference; `needsReview` the
  questions the SOPs leave open; `usage` and `cost` the model call. `totalUsage` and `totalCost` add up all
  patients.

## SOP folder

SOPs can live in the `sops/` folder at the top of the repo instead of being sent with each request:

```
sops/general/                                     every request that names an EHR
sops/33333333/                                    EHR ID 33333333 (Cerner); aliases.txt: cerner
sops/33333333/document_types.json                 its master list: names, LOINC codes, include or not
sops/33333333/facilities/22222227/                Copper Queen Community Hospital
sops/666666666/document_types.json                athena's master list: the tabs to open or not
sops/77777777/facilities/11111111/clients/hcsc/   Elation (dummy ID), Suvisha (dummy ID), client HCSC
sops/88888888/                                    eClinicalWorks (dummy ID)
```

Drop in `.md`, `.txt`, `.pdf`, `.docx`, `.doc` or `.json` files, and pictures (`.png`, `.jpg`, `.gif`,
`.webp`). The pictures inside a `.docx` or PDF (screenshots of tabs, scanned pages) and picture files go to the
model as images with the call, general to client, at most `INCLUSION_API_SOP_IMAGES` (default 16; the most
specific are kept; 0 sends none). SOPs hold no patient details, so neither their text nor their pictures are
redacted; the service note and patient details still are. Pictures under 3 KB (icons, lines) are skipped. A
`.docx` of screenshots only is fine. `format=full` lists them in `sopImages`. A JSON SOP (e.g. exported from a database)
is `{"title", "content"}`, a list of them, or any JSON, sent as text. `.doc` needs `antiword` (in the Docker
image) or macOS `textutil`. `aliases.txt`, `request_type.txt` and the `.json` masters are settings, never SOPs. They apply from the general to the specific (general, EHR,
facility, client), and where they differ the later one wins. A new folder is a new EHR (named by its EHR ID, with its names in `aliases.txt`), facility or client;
a client folder is `project.clientId`, or `project.clientName` in lower case with dashes. Files are read on each request, so no
restart is needed; Docker mounts `./sops`, so no rebuild either. `INCLUSION_API_SOP_DIR` points elsewhere.

`document_types.json` is the master list of document types: for FHIR the types and their LOINC codes, for a
browser EHR the tabs the bot opens. The EHR folder's file is the full list. A facility or client
`document_types.json` changes items of it by name, only the fields it sets (e.g. `{"name": "Lab Reports",
"include": true}`), and cannot add a name the EHR's list lacks. `GET /v1/document-types?ehr=&facilityId=&client=`
returns the list a request there uses, and the UI's Document types page shows it.

```json
{"kind": "document_types", "ehr": "33333333", "ehr_name": "Cerner", "facility_id": null,
 "facility_name": null, "client": null, "description": "...", "exclude_keywords": [],
 "items": [{"name": "History and Physical", "category": "History & Physical", "include": true,
            "loinc": ["34117-2"], "subtypes": ["History and Physical", "Preadmission History & Assessment"], "description": null, "reason": null, "instructions": null}]}
```

`exclude_keywords` lists words whose titles are left out (the model is told, and the bot JSON carries them); at
the top of the file they apply to every item.

`bot_format.json` (EHR, facility or client level) is the bot's JSON with placeholders, e.g. Elation:
`"Inclusion_Notes": ["{subtypes:Visit notes}"], "Inclusion_Reports": ["{tabs:Reports}"]`. `:<category>` picks
one group of tabs or types; dates follow `date_format` (default `%m/%d/%Y`). All placeholders are listed in
`inclusion_api/bot_format.py`; `{excluded}` lists what was left out, `{loinc}` the codes. eCW, Elation, athena
and Cerner have one. `subtypes` are the specific titles a type or tab covers: the model matches
by them (they are sent unredacted, like the SOPs), and the answer returns them. `request_types.json` has the
same outer format with `kind: "request_types"`, `default_years` and rows of `name`, `billing_type`, `years`,
`dob_to_present`, `latest`, `counted_from`, `if_none_found`. Every included item gets a row; the model sets its dates and special
instructions. Items with `include: false` are excluded without the model, with their `reason`. `loinc`
(FHIR) gives the codes; `description` and `instructions` (e.g. "Take separately") go to the model.

`request_type.txt` (`fhir` or `browser`) in the EHR, facility or client folder decides how records are retrieved
there; the most specific one wins, also over the request's `retrievalType`, which is needed only where no folder
sets one. Each patient's `documents` lists what to retrieve, one entry per document type: `loincCodes` (FHIR)
or `tabs` (browser), `specialInstructions`, `dosFrom`, `dosTo`, `dosSpecificDates`.

For a browser request without `tabs`, the tabs come from `document_types.json`.

## Cosmos DB: DocumentRequests

With `INCLUSION_API_COSMOS_ENDPOINT` set, each patient's answer is upserted to the container `DocumentRequests`
(database `RemoteDownload`), one document per patient, and the response's `stored` lists the ids written. The
container is referenced, never created. Settings are in `.env.example` and `inclusion_api/cosmos_store.py`.

- `id`: the patient's request ID (`<requestId>:<patientRef>`, with `/ \ ? #` replaced by `-`), so a retry
  replaces the document. The partition key path (`INCLUSION_API_COSMOS_PARTITION_KEY`, default `/requestId`)
  must match the container's; a field the document does not have takes the request ID.
- The document: `type` (`inclusion_exclusion`), `requestId`, `patientRequestId`, `importId`, `chaseId`,
  `source`, `ehr`, `retrievalType`, facility and client, `patientId`, `status` (`ready` or `failed`),
  `botFormat`, `botPayload`, `updatedAt`, and the patient's answer (`documents`, `inclusion`, `exclusion`,
  dates, `sopDocuments`, `usage`, `cost`). It holds the patient's name, DOB and MRN (the bot needs them).
- Auth: an empty key means Azure AD. `IS_LOCAL=true` uses `az login` (on a VM it wins over the VM's own
  identity); `IS_LOCAL=false` uses the user-assigned managed identity in
  `INCLUSION_API_COSMOS_MANAGED_IDENTITY_CLIENT_ID`. In Docker there is no `az login`, so use the managed identity.
  The identity needs Cosmos DB Built-in Data Contributor.
- With CommonFrameworks_Wrappers on `PYTHONPATH`, its `native_python.cosmos_connection` makes the
  connection; otherwise the same pattern here does (Gateway mode). Azure is first reached at the first write.
- 408, 429 and 503 are retried. A write that still fails does not fail the request: the answer is returned
  with `stored.error`, and the log says which.

## Get an answer again by request ID

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion/1512394:P2 -H "X-API-Key: $KEY"
```

Returns the same body the POST returned, including `usage` and `cost` for that call. When several
POSTs used the same `request_id` (a retry, a second model), you get the latest answer, and `calls`,
`total_usage` and `total_cost` add up all of them.

- An API key can read every answer; an access password only the answers it asked for.
- Answers are kept in memory only (the last 10,000 request IDs) and never written to disk, because with
  `restore_phi` they can hold real names. A restart clears them, and each replica keeps its own.
- For a permanent record of tokens and cost, set `INCLUSION_API_USAGE_LOG=/data/usage.jsonl`: one JSON
  line per call (request ID, caller, model, tokens, cost, timing; no patient data).

## Connection check

```bash
curl http://127.0.0.1:8081/v1/connection -H "X-API-Key: $KEY"
```

`connected: true` when the Azure endpoint answers. No model call, no cost. To check whether a model is
deployed, use the model-router service (`GET /v1/deployments/{model}`).

## API

| Method | Route | |
| --- | --- | --- |
| POST | `/v1/inclusion-exclusion` | The ROI request above. One answer per patient |
| GET | `/v1/inclusion-exclusion/{request_id}` | One patient's answer again, by `<requestId>:<patientRef>` |
| GET | `/v1/connection` | Can the Azure endpoint be reached |
| GET | `/health` | Liveness, no login |
| GET | `/docs` | Swagger, behind a login |

## How it works

- The name and DOB become the known identifiers for redaction, so every form of the name (`GONZALEZ,
  MARIA`, `Maria`, `M. Gonzalez`) and the DOB in its common formats are removed from the service note and the
  document titles. The model sees `Patient: [NAME_1], age 46 as of 2026-12-17`.
  When neither is passed, only automatic detection removes patient details.
- Candidates go to the model as `D1`, `D2`, ..., tabs as `T1`, `T2`, ...; your ids never leave the service and are mapped back.
  Labels the model invents are dropped.
- The answer is a validated schema (`FhirDecision` or `Decision` in `schemas.py`): strict JSON schema for GPT, a forced
  tool for Claude, one repair attempt on a malformed reply.
- The instructions (`decide.py`) tell the model to apply the SOPs as written, add no rules of its own,
  and raise a `needs_review` question where an SOP and the note disagree.
- Dates of service are kept (they are needed); DOB, names, phones and MRNs are removed.

Request types, LOINC and DOS output tested live on gpt-4o with a synthetic SOP. Before those were added,
gpt-4o and claude-haiku-4-5 were tested with synthetic SOPs: both placed every sample document and
cited the right SOP and section, across two SOPs. Use the bigger models (gpt-4.1, gpt-5,
claude-sonnet-4-5) for long or conflicting SOPs.

## Settings

| Variable | Default | |
| --- | --- | --- |
| `INCLUSION_API_KEYS` | | API keys for systems, comma-separated, 24+ characters |
| `INCLUSION_API_PASSWORDS` | | Access passwords for people (hashes): `python -m router_api.passwords new <label> --service inclusion-api` |
| `INCLUSION_API_ROUTER_URL` | none | router_api's address, e.g. `http://127.0.0.1:8080`; every model call goes there. Unset: the model router runs inside this service |
| `INCLUSION_API_ROUTER_KEY` | | One of router_api's API keys (`MODEL_ROUTER_API_KEYS`) |
| `INCLUSION_API_ROUTER_TIMEOUT_S` | `300` | |
| `INCLUSION_API_MODEL` | `gpt-4o` | Default deployment |
| `INCLUSION_API_SOP_DIR` | `sops/` | The SOP folder |
| `INCLUSION_API_LOOKBACK_YEARS` | none | Years to look back by request type when the note has no dates: `fhir=<years>,browser=<years>` |
| `INCLUSION_API_USAGE_LOG` | none | File to append one usage line per call to (no patient data) |
| `INCLUSION_API_HOST` / `_PORT` | `127.0.0.1` / `8081` | |
| `INCLUSION_API_DOCS` | `true` | Swagger at `/docs` behind a login |
| `INCLUSION_API_CORS` | none | Origins for browser apps |

At least one key or password is required. Azure settings are shared with `model_router`.

Tests: `pytest -q inclusion_api/tests`.
