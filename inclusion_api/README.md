# inclusion_api

Give it the patient's name and DOB, the service note and one or more SOPs; it returns which documents to
retrieve (inclusion) and which not (exclusion), each with the date range, the reason and the SOP section
it rests on. Pass the documents you have on hand and every one comes back in exactly one place:
included, excluded, unassigned or conflicting. Tokens and cost are kept per request ID.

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
| `request_id` | optional | Your id (or send an `X-Request-ID` header). Generated when missing. Usage is kept under it |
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

## Token usage by request ID

```bash
curl http://127.0.0.1:8081/v1/usage/REQ-2026-000123 -H "X-API-Key: $KEY"
```

```json
{"request_id": "REQ-2026-000123", "calls": 2, "input_tokens": 2240, "cached_tokens": 1024,
 "output_tokens": 540, "total_tokens": 2780, "cost_usd": 0.0097,
 "records": [{"time": "2026-12-17T23:04:51+00:00", "route": "/v1/inclusion-exclusion", "caller": "password:alice",
              "model": "gpt-4o", "ok": true, "total_tokens": 1390, "cost_usd": 0.0055, "latency_ms": 4210, "...": "..."}]}
```

- Calls with the same `request_id` add up (retries, a second pass with another model).
- `GET /v1/usage?limit=100`: the latest request IDs with their totals.
- An API key sees every call. An access password sees only the calls made with it.
- Records hold ids, the caller label, model, token counts, cost and timing: no patient data.
- Kept in memory per process (the last 50,000 request IDs), so a restart clears it and each replica keeps
  its own. For billing or audit, set `INCLUSION_API_USAGE_LOG=/data/usage.jsonl`: every call is also
  appended there as one JSON line. In Docker, mount a volume at that folder.

## Is the model deployed?

```bash
curl http://127.0.0.1:8081/v1/deployments -H "X-API-Key: $KEY"                 # the model this service uses (INCLUSION_API_MODEL)
curl http://127.0.0.1:8081/v1/deployments/claude-sonnet-4-5 -H "X-API-Key: $KEY" # any deployment
curl http://127.0.0.1:8081/v1/connection -H "X-API-Key: $KEY"                  # endpoint reachable, no model call
```

`deployed` is `true`, `false` (404, the name does not exist on the resource) or `null` (could not tell:
wrong Azure key, network). Each check sends a one-word prompt with a 1-token answer: no patient data,
a fraction of a cent. `POST /v1/deployments/check` with `{"models": [...]}` checks several at once.
Run it after deploying and before sending real traffic.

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
| `INCLUSION_API_USAGE_LOG` | none | File to append usage records to |
| `INCLUSION_API_HOST` / `_PORT` | `127.0.0.1` / `8081` | |
| `INCLUSION_API_DOCS` | `true` | Swagger at `/docs` behind a login |
| `INCLUSION_API_MAX_FILE_MB` / `_MAX_FILES` | `10` / `20` | Upload limits |
| `INCLUSION_API_CORS` | none | Origins for browser apps |

At least one key or password is required. Azure settings are shared with `model_router`.

Tests: `pytest -q inclusion_api/tests`.
