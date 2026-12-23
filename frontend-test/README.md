# frontend-test

A test UI for the two services, in the same look as the FHIR retrieval UI:

- **Inclusion / Exclusion**: paste a record retrieval request as JSON (or fill in a form, or load one of `inclusion_api/samples`),
  then see per patient the documents to retrieve (LOINC codes or tabs, subtypes, special instructions, dates),
  the date rule, the SOP files applied by level (general, EHR, facility, client) and what was left out.
- **Model Router**: a prompt, SOP documents and patient details in; the answer (a table when a response schema
  is given), tokens, cost, redaction counts and exactly what was sent out. *Preview redaction* runs locally.

Every answer can be switched between **Table** and **Raw JSON** (copy or download).

## Sign in

The UI asks for the shared test password. It is sent to the services in `X-API-Key` and checked there against
a salted hash (`router_api/settings.py`); the browser keeps it for the tab only. Keys in `.env` keep working.
To turn the shared password off, set `MODEL_ROUTER_API_UI_LOGIN=false` and `INCLUSION_API_UI_LOGIN=false`.

## Run locally

Start both services, then the UI:

```
.venv/bin/python -m router_api        # port 8080
.venv/bin/python -m inclusion_api     # port 8081
cd frontend-test && npm install && npm run dev    # http://127.0.0.1:5174
```

`/router` and `/inclusion` are forwarded to ports 8080 and 8081 (`ROUTER_TARGET`, `INCLUSION_TARGET` to change).

## Docker

The `frontend-test` service in `docker-compose.yml` (http://127.0.0.1:8090) and `docker-compose.vm.yml`
(port 1012) builds the UI and serves it with nginx, which forwards `/router` and `/inclusion` to the
containers (`ROUTER_URL`, `INCLUSION_URL`). No keys are stored in the image.
