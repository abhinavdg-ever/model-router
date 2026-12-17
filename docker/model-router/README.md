# model-router service

The `model_router` package as an HTTP service on port **8080**. It removes PHI locally, then calls GPT or
Claude on your Azure AI Foundry resource. Swagger at `/docs`.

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
MODEL_ROUTER_API_KEYS=<an API key for systems, optional>
MODEL_ROUTER_API_PASSWORDS=<access password entries for people, optional>
```

Set at least one of `MODEL_ROUTER_API_KEYS` or `MODEL_ROUTER_API_PASSWORDS`; the service will not start
without one. No quotes around values.

## 2. Give people access

An **access password** works like an API key but is made to hand to a person. Each has a label (who it
is for), so the logs show who called and one person can be cut off without affecting the rest.

```bash
python -m router_api.passwords new alice
```

```
Access password for alice (shown once, not stored anywhere):
  Xk3v9QpL2mT7wRz8

Add this entry to MODEL_ROUTER_API_PASSWORDS in .env (comma-separate several), then restart the service:
  alice=sha256.p0Q2....kJ8w
```

1. Send `Xk3v9QpL2mT7wRz8` to Alice over a private channel (Teams chat, a password manager), not email.
2. Paste the `alice=sha256...` entry into `.env`. Several people, comma-separated:
   `MODEL_ROUTER_API_PASSWORDS=alice=sha256...,coding-team=sha256...`
3. Restart the service.

`.env` holds only the hash; the password itself is not stored anywhere. Lost password: make a new one
and replace the entry. Revoke: delete the entry and restart. If Docker is your only Python, run the
generator inside the image:
`docker run --rm model-router python -m router_api.passwords new alice`.

Where people type the password:
- **Swagger** (`http://<host>:8080/docs`): the browser asks for a login. Username: anything (their name).
  Password: the access password. To try routes, press **Authorize** and paste it into `X-API-Key` too.
- **Code, curl, Postman**: the `X-API-Key` header, exactly like an API key.

## 3. Run on Windows

Needs Python 3.11 or newer from python.org ("Add python.exe to PATH" ticked).

**Command Prompt**

```bat
cd C:\path\to\model-router
py -3.12 -m venv .venv
.venv\Scripts\activate.bat
pip install -r router_api\requirements.txt
python -m spacy download en_core_web_sm
python -m router_api
```

**PowerShell**

```powershell
cd C:\path\to\model-router
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1      # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r router_api\requirements.txt
python -m spacy download en_core_web_sm
python -m router_api
```

Open http://127.0.0.1:8080/docs. Stop with Ctrl+C. Next time: activate the venv and run
`python -m router_api` again.

Setting a value for one session instead of `.env`: `set MODEL_ROUTER_API_PORT=9090` (Command Prompt)
or `$env:MODEL_ROUTER_API_PORT="9090"` (PowerShell).

## 4. Run on macOS or Linux

```bash
cd /path/to/model-router
python3 -m venv .venv
source .venv/bin/activate
pip install -r router_api/requirements.txt
python -m spacy download en_core_web_sm
python -m router_api
```

Open http://127.0.0.1:8080/docs. Stop with Ctrl+C.

## 5. Run with Docker on your computer

Install Docker Desktop (Windows, macOS) or Docker Engine (Linux). The same commands work in Command
Prompt, PowerShell and Terminal.

```bash
docker build -f docker/model-router/Dockerfile -t model-router .
docker run -d --name model-router --env-file .env -e MODEL_ROUTER_API_HOST=0.0.0.0 -p 127.0.0.1:8080:8080 --restart unless-stopped model-router
```

Open http://127.0.0.1:8080/docs.

```bash
docker logs -f model-router          # logs; Ctrl+C stops following, not the service
docker restart model-router          # restart (keeps the old .env values)
docker rm -f model-router            # stop and remove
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
docker build -f docker/model-router/Dockerfile -t model-router .
docker run -d --name model-router --env-file .env -e MODEL_ROUTER_API_HOST=0.0.0.0 -p 127.0.0.1:8080:8080 --restart unless-stopped model-router
curl http://127.0.0.1:8080/health
```

`--restart unless-stopped` brings it back after a crash or reboot. The port is bound to 127.0.0.1, so
it is not reachable from outside until you put HTTPS in front.

**HTTPS with Caddy** (free certificates, renewed automatically). Point a DNS name such as
`router.example.com` at the VM's public IP, open ports 80 and 443 in the VM's firewall or network
security group, then:

```bash
sudo apt-get install -y caddy      # Ubuntu 24.04; on 22.04 add Caddy's repository first (caddyserver.com/docs/install)
echo 'router.example.com {
  reverse_proxy 127.0.0.1:8080
  request_body {
    max_size 250MB
  }
}' | sudo tee /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Users now open `https://router.example.com/docs`. Keep port 8080 closed to the internet. Inside a
private network without a public name, use your company certificate in Caddy or nginx, or reach the
VM over VPN only.

**Update to a new version**

```bash
cd model-router && git pull
docker build -f docker/model-router/Dockerfile -t model-router .
docker rm -f model-router
docker run -d --name model-router --env-file .env -e MODEL_ROUTER_API_HOST=0.0.0.0 -p 127.0.0.1:8080:8080 --restart unless-stopped model-router
```

**Windows Server VM**: install Docker Desktop or use the Python steps from section 3 with IIS or
nginx for HTTPS. A Linux VM is simpler and cheaper for this image.

**Building elsewhere**: build once, push to Azure Container Registry, pull on the VM:

```bash
az acr build --registry <registry> --image model-router:1.0 --file docker/model-router/Dockerfile .
# on the VM
az acr login --name <registry> && docker pull <registry>.azurecr.io/model-router:1.0
```

## 7. Use it

```bash
curl http://127.0.0.1:8080/v1/run -H "X-API-Key: <key or access password>" -H "Content-Type: application/json" -d "{\"model\": \"gpt-4o\", \"system\": \"Be brief.\", \"user\": \"Which LOINC code is HbA1c?\"}"
```

(The escaped quotes work in Command Prompt, PowerShell 7.3+ and bash alike.)

PowerShell, without escaping:

```powershell
$h = @{ "X-API-Key" = "<key or access password>" }
$body = @{ model = "gpt-4o"; system = "Be brief."; user = "Which LOINC code is HbA1c?" } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8080/v1/run -Method Post -Headers $h -Body $body -ContentType "application/json"
```

Files (patient files redacted, SOPs not):

```bash
curl http://127.0.0.1:8080/v1/run/files -H "X-API-Key: <key or access password>" -F model=gpt-4o -F "system=Answer in one line." -F "user=What was the HbA1c?" -F attachments=@note.pdf -F documents=@sop.docx
```

Is a model deployed? `GET /v1/deployments/gpt-4o` (or `POST /v1/deployments/check` with
`{"models": ["gpt-4o", "claude-haiku-4-5"]}`) returns `deployed: true`, `false` (not on your resource)
or `null` (could not tell: Azure key, network).

```bash
curl http://127.0.0.1:8080/v1/deployments/gpt-4o -H "X-API-Key: <key or access password>"
```

Every response carries a `request_id` (yours, from `request_id` or an `X-Request-ID` header, or a
generated one). Tokens and cost for it: `GET /v1/usage/{request_id}`; the latest IDs: `GET /v1/usage`.
To keep them past a restart add `-e MODEL_ROUTER_API_USAGE_LOG=/data/usage.jsonl -v router-usage:/data`
to `docker run`.

Routes: `/v1/run`, `/v1/run/files`, `/v1/redact`, `/v1/redact/file`, `/v1/deployments/{model}`,
`/v1/deployments/check`, `/v1/connection`, `/v1/cost`. Details: [router_api/README.md](../../router_api/README.md).

## 8. Problems

| You see | Fix |
| --- | --- |
| `Set MODEL_ROUTER_API_KEYS or MODEL_ROUTER_API_PASSWORDS` at start | Add a key or password entry to `.env` |
| `MODEL_ROUTER_API_PASSWORDS entry 2 (bob): not a password hash` | Paste the `label=sha256...` line the generator printed, not the password |
| 401 | Wrong or missing `X-API-Key`; in Swagger the password goes in the login prompt and in Authorize |
| Container exits at once | `docker logs model-router` |
| Works on the VM, not from outside | Expected without HTTPS: set up Caddy (section 6) and open 443 |
| `auth_error` / `not_deployed` in a result | Azure key or deployment name; `docker exec model-router python -m model_router check gpt-4o` |
| `python` not found on Windows | Use `py`, or reinstall Python with "Add to PATH" |
