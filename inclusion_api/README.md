# inclusion_api

Give it a service note and the SOPs; it returns which documents to retrieve (inclusion) and which not
(exclusion), each with the date range, the reason and the SOP section it rests on. Pass the documents you
have on hand and every one of them comes back in exactly one place: included, excluded, unassigned or
conflicting.

It is a separate service from `router_api` (own port, own keys) and calls the models through
`model_router`, so the service note is redacted before it leaves the machine.

```bash
pip install -r inclusion_api/requirements.txt
python -m spacy download en_core_web_sm
# in .env: AZURE_AI_ENDPOINT, AZURE_AI_API_KEY, INCLUSION_API_KEYS
python -m inclusion_api            # http://127.0.0.1:8081/docs, password = an INCLUSION_API_KEYS key
```

## Request

```bash
curl -s http://127.0.0.1:8081/v1/inclusion-exclusion -H "X-API-Key: $KEY" -H "Content-Type: application/json" -d '{
  "service_note": "Get all medical records for Maria Gonzalez, DOS 01/01/2026 - 12/31/2026. Measure: CDC.",
  "sops": [{"title": "CDC SOP v3", "content": "2.1 Include lab results showing HbA1c. 4.1 Exclude billing statements. 4.2 Exclude records outside the DOS range."}],
  "candidates": [
    {"id": "DocumentReference/101", "title": "Lab report - HbA1c", "date": "2026-10-02"},
    {"id": "DocumentReference/102", "title": "Billing statement", "date": "2026-10-02"},
    {"id": "DocumentReference/104", "title": "Lab report - lipid panel", "date": "2025-11-20"}
  ],
  "phi": {"firstname": "Maria", "lastname": "Gonzalez"}
}'
```

| Field | | |
| --- | --- | --- |
| `service_note` | required | The request. Redacted |
| `sops` | required, 1+ | `{title, content}`. Not redacted (keep PHI out of SOPs); cached, so repeat calls cost less |
| `candidates` | optional, up to 500 | `{id, title, date?, description?}`. Without them you get document types only |
| `phi` | optional | Known patient details; makes redaction exact |
| `model` | optional | Deployment; default `INCLUSION_API_MODEL`, else `gpt-4o` |
| `restore_phi` | `false` | Put real names back into the reasons |

With files instead (SOPs as PDF, DOCX or text):

```bash
curl -s http://127.0.0.1:8081/v1/inclusion-exclusion/files -H "X-API-Key: $KEY" \
  -F sops=@cdc_sop.pdf -F sops=@general_sop.docx \
  --form-string "service_note=Get all medical records for Maria Gonzalez, DOS 01/01/2026 - 12/31/2026." \
  --form-string 'candidates=[{"id": "DocumentReference/101", "title": "Lab report - HbA1c", "date": "2026-10-02"}]'
```

`service_note_file` can replace `service_note`.

## Response

```json
{
  "ok": true,
  "inclusion": [{"document_type": "Laboratory results showing HbA1c", "date_from": "2026-01-01",
                 "date_to": "2026-12-31", "reason": "...", "sop_reference": "CDC SOP v3, 2.1",
                 "candidate_ids": ["DocumentReference/101"]}],
  "exclusion": [{"document_type": "Billing statements", "candidate_ids": ["DocumentReference/102"], "...": "..."},
                {"document_type": "Records outside the DOS range", "candidate_ids": ["DocumentReference/104"], "...": "..."}],
  "needs_review": [],
  "unassigned_ids": [],
  "conflicting_ids": [],
  "model": "gpt-4o",
  "usage": {"input_tokens": 1180, "output_tokens": 380, "...": 0},
  "cost": {"usd": 0.0068},
  "redaction": {"name": 1},
  "error": null
}
```

- `needs_review`: questions the SOPs leave open, such as a service note asking for something an SOP
  excludes. Route these to a person.
- `unassigned_ids`: candidates no rule covered. `conflicting_ids`: candidates the model put in both lists;
  they are removed from both. Both need a person.
- `ok: false` with `error.kind` when the model call fails (`not_deployed`, `rate_limited`, `format`, ...);
  the lists are then empty. HTTP status is still 200, as with `router_run`.

## How it works

- Candidates go to the model as `D1`, `D2`, ...; your ids never leave the service and are mapped back
  afterwards. Labels the model invents are dropped.
- The answer is a validated schema (`Decision` in `schemas.py`): strict JSON schema for GPT, a forced tool
  for Claude, one repair attempt on a malformed reply.
- The instructions (`decide.py`) tell the model to apply the SOPs as written, add no rules of its own, and
  raise a `needs_review` question where the SOP and the note disagree.
- Dates of service are not redacted (they are needed); DOB, names, phones and MRNs are.

Tested on gpt-4o and claude-haiku-4-5 with a synthetic CDC SOP: both placed all six sample documents; they
differed on one judgement call (behavioural-health notes the note asked for), which GPT raised as a
`needs_review` question and Claude included under SOP 4.3. Use the bigger models (gpt-4.1, gpt-5,
claude-sonnet-4-5) for long or conflicting SOPs.

## Settings

`INCLUSION_API_KEYS` (required), `INCLUSION_API_MODEL`, `INCLUSION_API_HOST` / `_PORT` (127.0.0.1 / 8081),
`INCLUSION_API_DOCS`, `INCLUSION_API_MAX_FILE_MB`, `INCLUSION_API_MAX_FILES`, `INCLUSION_API_CORS`,
`INCLUSION_API_NO_AUTH` (local development only). Azure settings are shared with `model_router`.

Tests: `pytest -q inclusion_api/tests`. Hosting: see the root [README](../README.md#9-host-it).
