# inclusion_api

Give it the patient's name and DOB, the service note and one or more SOPs; it returns which documents to
retrieve (inclusion) and which not (exclusion), each with the date range, the reason and the SOP section
it rests on. Pass the documents you have on hand and every one comes back in exactly one place:
included, excluded, unassigned or conflicting. Answers, with their tokens and cost, can be fetched again by request ID.

It is a separate service from `router_api` (own port, own keys and passwords) and calls the models
through `model_router`, so the patient's details are removed before anything leaves the machine.

How to run it (Windows, macOS/Linux, Docker, VM): [docker/inclusion-api/README.md](../docker/inclusion-api/README.md).

## Request

`POST /v1/inclusion-exclusion`, header `X-API-Key: <API key or access password>`:

```json
{
  "request_id": "REQ-2026-000123",
  "patient_name": "Maria J. Gonzalez",
  "dob": "03/14/1980",
  "service_note": "Get all medical records for Maria Gonzalez for DOS 01/01/2026 - 12/31/2026. Measure: CDC.",
  "sops": [
    {"title": "CDC SOP v3", "content": "2.1 Include laboratory results showing HbA1c. 4.1 Exclude billing statements. 4.2 Exclude records outside the DOS range."},
    {"title": "General retrieval SOP", "content": "1.1 Exclude fax cover sheets and duplicates."}
  ],
  "candidates": [
    {"id": "DocumentReference/101", "title": "Lab report - HbA1c", "date": "2026-10-02"},
    {"id": "DocumentReference/102", "title": "Billing statement", "date": "2026-10-02"},
    {"id": "DocumentReference/103", "title": "Fax cover sheet", "date": "2026-10-02"}
  ]
}
```

| Field | | |
| --- | --- | --- |
| `patient_name` | required | `First Last`, `First M. Last` or `Last, First`. Redacted wherever it appears, in any order or case |
| `dob` | required | `YYYY-MM-DD` or `MM/DD/YYYY`. Never sent: the model gets the age (`90 or older` above 89) for SOP age rules |
| `service_note` | required | The request. Redacted |
| `sops` | required, 1+ | `{title, content}` each. Not redacted (keep PHI out of SOPs); cached, so repeat calls cost less |
| `candidates` | optional, up to 500 | `{id, title, date?, description?}`. Without them you get document types only |
| `request_id` | optional | Your id (or send an `X-Request-ID` header). Generated when missing. `GET /v1/inclusion-exclusion/{request_id}` returns the answer |
| `phi` | optional | Other identifiers to redact: `mrn`, `phone`, `email`, `other_names` (a guardian, say) |
| `model` | optional | Deployment; default `INCLUSION_API_MODEL`, else `gpt-4o` |
| `restore_phi` | `false` | Put real names back into the reasons |

With files instead: `POST /v1/inclusion-exclusion/files`, a form with `patient_name`, `dob`,
`service_note` (or `service_note_file`), one `sops` file per SOP (PDF, DOCX or text), and optionally
`candidates` (JSON text), `request_id`, `phi` (JSON text), `model`.

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion/files -H "X-API-Key: $KEY" \
  -F "patient_name=Maria J. Gonzalez" -F dob=1980-03-14 -F request_id=REQ-2026-000123 \
  -F "service_note=Get all medical records for Maria Gonzalez for DOS 01/01/2026 - 12/31/2026." \
  -F sops=@cdc_sop.pdf -F sops=@general_sop.docx -F candidates=@candidates.json
```

## Response

```json
{
  "request_id": "REQ-2026-000123",
  "ok": true,
  "inclusion": [{"document_type": "Laboratory results showing HbA1c", "date_from": "2026-01-01",
                 "date_to": "2026-12-31", "reason": "...", "sop_reference": "CDC SOP v3, 2.1",
                 "candidate_ids": ["DocumentReference/101"]}],
  "exclusion": [{"document_type": "Billing statements", "sop_reference": "CDC SOP v3, 4.1", "candidate_ids": ["DocumentReference/102"], "...": "..."},
                {"document_type": "Fax cover sheets", "sop_reference": "General retrieval SOP, 1.1", "candidate_ids": ["DocumentReference/103"], "...": "..."}],
  "needs_review": [],
  "unassigned_ids": [],
  "conflicting_ids": [],
  "model": "gpt-4o",
  "usage": {"input_tokens": 1120, "output_tokens": 270, "total_tokens": 1390, "...": 0},
  "cost": {"usd": 0.0055},
  "redaction": {"name": 3, "dob": 1},
  "error": null
}
```

- `needs_review`: questions the SOPs leave open, such as a service note asking for something an SOP
  excludes. Route these to a person.
- `unassigned_ids`: candidates no rule covered. `conflicting_ids`: candidates the model put in both
  lists; they are removed from both. Both need a person.
- `ok: false` with `error.kind` when the model call fails (`not_deployed`, `rate_limited`, `format`, ...);
  the lists are then empty and the HTTP status is still 200. 422 means the request itself was wrong
  (missing patient_name, an unreadable dob, no SOP).

## Get an answer again by request ID

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion/REQ-2026-000123 -H "X-API-Key: $KEY"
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
| POST | `/v1/inclusion-exclusion` | JSON request above. Returns the answer with `request_id`, usage and cost |
| POST | `/v1/inclusion-exclusion/files` | Same, as a form with SOP files (PDF, DOCX, text) |
| GET | `/v1/inclusion-exclusion/{request_id}` | The answer for that request ID, with tokens and cost |
| GET | `/v1/connection` | Can the Azure endpoint be reached |
| GET | `/health` | Liveness, no login |
| GET | `/docs` | Swagger, behind a login |

## How it works

- The name and DOB become the known identifiers for redaction, so every form of the name (`GONZALEZ,
  MARIA`, `Maria`, `M. Gonzalez`) and the DOB in its common formats are removed from the service note and the
  document titles. The model sees `Patient: [NAME_1], age 46 as of 2026-12-17`.
- Candidates go to the model as `D1`, `D2`, ...; your ids never leave the service and are mapped back.
  Labels the model invents are dropped.
- The answer is a validated schema (`Decision` in `schemas.py`): strict JSON schema for GPT, a forced
  tool for Claude, one repair attempt on a malformed reply.
- The instructions (`decide.py`) tell the model to apply the SOPs as written, add no rules of its own,
  and raise a `needs_review` question where an SOP and the note disagree.
- Dates of service are kept (they are needed); DOB, names, phones and MRNs are removed.

Tested live on gpt-4o and claude-haiku-4-5 with synthetic SOPs: both placed every sample document and
cited the right SOP and section, across two SOPs. Use the bigger models (gpt-4.1, gpt-5,
claude-sonnet-4-5) for long or conflicting SOPs.

## Settings

| Variable | Default | |
| --- | --- | --- |
| `INCLUSION_API_KEYS` | | API keys for systems, comma-separated, 24+ characters |
| `INCLUSION_API_PASSWORDS` | | Access passwords for people (hashes): `python -m router_api.passwords new <label> --service inclusion-api` |
| `INCLUSION_API_MODEL` | `gpt-4o` | Default deployment |
| `INCLUSION_API_USAGE_LOG` | none | File to append one usage line per call to (no patient data) |
| `INCLUSION_API_HOST` / `_PORT` | `127.0.0.1` / `8081` | |
| `INCLUSION_API_DOCS` | `true` | Swagger at `/docs` behind a login |
| `INCLUSION_API_MAX_FILE_MB` / `_MAX_FILES` | `10` / `20` | Upload limits |
| `INCLUSION_API_CORS` | none | Origins for browser apps |

At least one key or password is required. Azure settings are shared with `model_router`.

Tests: `pytest -q inclusion_api/tests`.
