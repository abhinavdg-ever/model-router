# inclusion-api service

Send the patient's name and DOB, the service note and one or more SOPs; get back which documents to retrieve (inclusion) and which not
(exclusion), with date ranges, reasons and SOP sections. Port **8081**, Swagger at `/docs`. It calls the
models through `model_router`, so the service note is redacted before it leaves the machine. Separate
from the model-router service: its own container, keys and passwords.

- [1. Prepare `.env`](#1-prepare-env)
- [2. Give people access](#2-give-people-access)
- [3. Run on Windows (Command Prompt / PowerShell)](#3-run-on-windows)
- [4. Run on macOS or Linux (Terminal)](#4-run-on-macos-or-linux)
- [5. Run with Docker on your computer](#5-run-with-docker-on-your-computer)
- [6. Run on a VM with Docker](#6-run-on-a-vm-with-docker)
- [7. Use it](#7-use-it)
- [8. Problems](#8-problems)

All commands run from the repository root (the folder with `README.md` and `.env.example`).

## 1. Prepare `.env`

Windows: `copy .env.example .env` then `notepad .env`. macOS/Linux: `cp .env.example .env` then edit.

```ini
AZURE_AI_ENDPOINT=https://<resource>.services.ai.azure.com/
AZURE_AI_API_KEY=<Azure portal: your resource > Keys and Endpoint>
INCLUSION_API_KEYS=<an API key for systems, optional>
INCLUSION_API_PASSWORDS=<access password entries for people, optional>
```

Set at least one of `INCLUSION_API_KEYS` or `INCLUSION_API_PASSWORDS`; the service will not start
without one. No quotes around values.

## 2. Give people access

An **access password** works like an API key but is made to hand to a person. Each has a label (who it
is for), so the logs show who called and one person can be cut off without affecting the rest.

```bash
python -m router_api.passwords new alice --service inclusion-api
```

```
Access password for alice (shown once, not stored anywhere):
  Xk3v9QpL2mT7wRz8

Add this entry to INCLUSION_API_PASSWORDS in .env (comma-separate several), then restart the service:
  alice=sha256.p0Q2....kJ8w
```

1. Send `Xk3v9QpL2mT7wRz8` to Alice over a private channel (Teams chat, a password manager), not email.
2. Paste the `alice=sha256...` entry into `.env`. Several people, comma-separated:
   `INCLUSION_API_PASSWORDS=alice=sha256...,coding-team=sha256...`
3. Restart the service.

`.env` holds only the hash; the password itself is not stored anywhere. Lost password: make a new one
and replace the entry. Revoke: delete the entry and restart. If Docker is your only Python, run the
generator inside the image:
`docker run --rm inclusion-api python -m router_api.passwords new alice --service inclusion-api`.

Where people type the password:
- **Swagger** (`http://<host>:8081/docs`): the browser asks for a login. Username: anything (their name).
  Password: the access password. To try routes, press **Authorize** and paste it into `X-API-Key` too.
- **Code, curl, Postman**: the `X-API-Key` header, exactly like an API key.

## 3. Run on Windows

Needs Python 3.11 or newer from python.org ("Add python.exe to PATH" ticked).

**Command Prompt**

```bat
cd C:\path\to\model-router
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
pip install -r inclusion_api\requirements.txt
python -m spacy download en_core_web_sm
python -m inclusion_api
```

**PowerShell**

```powershell
cd C:\path\to\model-router
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1      # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r inclusion_api\requirements.txt
python -m spacy download en_core_web_sm
python -m inclusion_api
```

Open http://127.0.0.1:8081/docs. Stop with Ctrl+C. Next time: activate the venv and run
`python -m inclusion_api` again.

Setting a value for one session instead of `.env`: `set INCLUSION_API_PORT=9090` (Command Prompt)
or `$env:INCLUSION_API_PORT="9090"` (PowerShell).

## 4. Run on macOS or Linux

```bash
cd /path/to/model-router
python3 -m venv .venv
source .venv/bin/activate
pip install -r inclusion_api/requirements.txt
python -m spacy download en_core_web_sm
python -m inclusion_api
```

Open http://127.0.0.1:8081/docs. Stop with Ctrl+C.

## 5. Run with Docker on your computer

Install Docker Desktop (Windows, macOS) or Docker Engine (Linux). The same commands work in Command
Prompt, PowerShell and Terminal.

```bash
docker build -f docker/inclusion-api/Dockerfile -t inclusion-api .
docker run -d --name inclusion-api --env-file .env -e INCLUSION_API_HOST=0.0.0.0 -p 127.0.0.1:8081:8081 --restart unless-stopped inclusion-api
```

Open http://127.0.0.1:8081/docs.

```bash
docker logs -f inclusion-api          # logs; Ctrl+C stops following, not the service
docker restart inclusion-api          # restart (keeps the old .env values)
docker rm -f inclusion-api            # stop and remove
```

`.env` is read when the container starts, so after changing it remove the container and run it again.
Both services together: `docker compose up -d --build` (see `docker-compose.yml` in the root).

## 6. Run on a VM with Docker

For an Ubuntu 22.04/24.04 VM (Azure, AWS or on-premises). Give it 2 vCPU and 4 GB of memory to start
with.

**Install Docker and get the code**

```bash
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker $USER && newgrp docker
git clone https://github.com/abhinavdg-ever/model-router.git && cd model-router
cp .env.example .env && nano .env              # endpoint, Azure key, keys and passwords
chmod 600 .env
```

**Build and start**

```bash
docker build -f docker/inclusion-api/Dockerfile -t inclusion-api .
docker run -d --name inclusion-api --env-file .env -e INCLUSION_API_HOST=0.0.0.0 -p 127.0.0.1:8081:8081 --restart unless-stopped inclusion-api
curl http://127.0.0.1:8081/health
```

`--restart unless-stopped` brings it back after a crash or reboot. The port is bound to 127.0.0.1, so
it is not reachable from outside until you put HTTPS in front.

**HTTPS with Caddy** (free certificates, renewed automatically). Point a DNS name such as
`inclusion.example.com` at the VM's public IP, open ports 80 and 443 in the VM's firewall or network
security group, then:

```bash
sudo apt-get install -y caddy      # Ubuntu 24.04; on 22.04 add Caddy's repository first (caddyserver.com/docs/install)
echo 'inclusion.example.com {
  reverse_proxy 127.0.0.1:8081
  request_body {
    max_size 250MB
  }
}' | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Users now open `https://inclusion.example.com/docs`. Keep port 8081 closed to the internet. Inside a
private network without a public name, use your company certificate in Caddy or nginx, or reach the
VM over VPN only.

**Update to a new version**

```bash
cd model-router && git pull
docker build -f docker/inclusion-api/Dockerfile -t inclusion-api .
docker rm -f inclusion-api
docker run -d --name inclusion-api --env-file .env -e INCLUSION_API_HOST=0.0.0.0 -p 127.0.0.1:8081:8081 --restart unless-stopped inclusion-api
```

**Windows Server VM**: install Docker Desktop or use the Python steps from section 3 with IIS or
nginx for HTTPS. A Linux VM is simpler and cheaper for this image.

**Building elsewhere**: build once, push to Azure Container Registry, pull on the VM:

```bash
az acr build --registry <registry> --image inclusion-api:1.0 --file docker/inclusion-api/Dockerfile .
# on the VM
az acr login --name <registry> && docker pull <registry>.azurecr.io/inclusion-api:1.0
```

## 7. Use it

Write the request to a file, `request.json` (avoids quoting differences between shells):

```json
{
  "request_type": "fhir",
  "request_id": "REQ-2026-000123",
  "patient_name": "Maria J. Gonzalez",
  "dob": "1980-03-14",
  "service_note": "Get all medical records for Maria Gonzalez, DOS 01/01/2026 - 12/31/2026. Measure: CDC.",
  "sops": [
    {"title": "CDC SOP v3", "content": "2.1 Include lab results showing HbA1c. 4.1 Exclude billing statements. 4.2 Exclude records outside the DOS range."},
    {"title": "General retrieval SOP", "content": "1.1 Exclude fax cover sheets and duplicates."}
  ],
  "candidates": [
    {"id": "DocumentReference/101", "title": "Lab report - HbA1c", "date": "2026-10-02"},
    {"id": "DocumentReference/102", "title": "Billing statement", "date": "2026-10-02"}
  ]
}
```

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion -H "X-API-Key: <key or access password>" -H "Content-Type: application/json" --data @request.json
```

PowerShell:

```powershell
$h = @{ "X-API-Key" = "<key or access password>" }
Invoke-RestMethod http://127.0.0.1:8081/v1/inclusion-exclusion -Method Post -Headers $h -ContentType "application/json" -InFile request.json
```

SOPs as files (PDF, DOCX or text), candidates as JSON text:

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion/files -H "X-API-Key: <key or access password>" -F request_type=fhir -F "patient_name=Maria J. Gonzalez" -F dob=1980-03-14 -F request_id=REQ-2026-000123 -F sops=@cdc_sop.pdf -F sops=@general_sop.docx -F "service_note=Get all medical records for Maria Gonzalez, DOS 01/01/2026 - 12/31/2026." -F candidates=@candidates.json
```

The answer gives `inclusion` and `exclusion` rows: document type, dates of service, and LOINC code and files
(`fhir`) or tab name (`browser`). It also has the redacted text that was sent, plus `needs_review`,
`unassigned_ids` and `conflicting_ids` for a person to look at. The patient name and DOB are removed
before sending; the model gets the age instead of the DOB.

**Get the answer again, with its tokens and cost:**

```bash
curl http://127.0.0.1:8081/v1/inclusion-exclusion/REQ-2026-000123 -H "X-API-Key: <key or access password>"
```

Same body as the POST returned: the lists, `usage` (input, output, total tokens) and `cost`. Several
POSTs under one `request_id` add up in `calls`, `total_usage` and `total_cost`. Answers are kept in
memory until the service restarts; an access password sees only its own.

**Is Azure reachable?**

```bash
curl http://127.0.0.1:8081/v1/connection -H "X-API-Key: <key or access password>"
```

(Whether a model is deployed is checked on the model-router service: `/v1/deployments/{model}`.)

For a permanent token and cost record, write one line per call to a file on a volume:

```bash
docker run -d --name inclusion-api --env-file .env -e INCLUSION_API_HOST=0.0.0.0 -e INCLUSION_API_USAGE_LOG=/data/usage.jsonl -v inclusion-usage:/data -p 127.0.0.1:8081:8081 --restart unless-stopped inclusion-api
```

Without Docker, set `INCLUSION_API_USAGE_LOG=usage.jsonl` in `.env`. Fields and behaviour:
[inclusion_api/README.md](../../inclusion_api/README.md). The default model is `gpt-4o`; set
`INCLUSION_API_MODEL` in `.env` to change it.

| Method | Route | |
| --- | --- | --- |
| POST | `/v1/inclusion-exclusion` | JSON request |
| POST | `/v1/inclusion-exclusion/files` | Form with SOP files |
| GET | `/v1/inclusion-exclusion/{request_id}` | The answer for a request ID, with tokens and cost |
| GET | `/v1/connection` | Azure endpoint reachable |

## 8. Problems

| You see | Fix |
| --- | --- |
| `Set INCLUSION_API_KEYS or INCLUSION_API_PASSWORDS` at start | Add a key or password entry to `.env` |
| `INCLUSION_API_PASSWORDS entry 2 (bob): not a password hash` | Paste the `label=sha256...` line the generator printed, not the password |
| 401 | Wrong or missing `X-API-Key`; in Swagger the password goes in the login prompt and in Authorize |
| Container exits at once | `docker logs inclusion-api` |
| Works on the VM, not from outside | Expected without HTTPS: set up Caddy (section 6) and open 443 |
| `auth_error` / `not_deployed` in a result | Azure key or deployment name; `docker exec inclusion-api python -m model_router check gpt-4o` |
| `python` not found on Windows | Use `py`, or reinstall Python with "Add to PATH" |
