# Deploy on a Windows desktop and a Linux VM

Both run the same two containers from `docker-compose.vm.yml`:

| Service | Port | Swagger |
| --- | --- | --- |
| model-router | 1010 | `http://<host>:1010/docs` |
| inclusion-api | 1011 | `http://<host>:1011/docs` |

The main difference is the Azure sign-in: the resource key on the desktop, Entra ID on the VM.

If the repository is private, `git clone` asks for a GitHub sign-in. On the VM, use a personal access token as
the password.

## Windows desktop

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and
   [Git](https://git-scm.com/download/win), then start Docker Desktop.
2. In PowerShell:

   ```powershell
   git clone https://github.com/abhinavdg-ever/model-router.git
   cd model-router
   copy .env.example .env
   notepad .env
   ```

3. Fill in these lines, without quotes. Add `BIND_ADDRESS`: it keeps the services reachable from this PC only.

   ```ini
   AZURE_AI_ENDPOINT=https://<resource>.services.ai.azure.com/
   AZURE_AI_API_KEY=<Azure key>
   MODEL_ROUTER_API_KEYS=<a long random key>
   INCLUSION_API_KEYS=<a different long random key>
   BIND_ADDRESS=127.0.0.1
   ```

   Service keys need at least 24 characters. Run this once per key:

   ```powershell
   -join ((48..57)+(65..90)+(97..122) | Get-Random -Count 40 | % {[char]$_})
   ```

4. Build and start:

   ```powershell
   docker compose -f docker-compose.vm.yml up -d --build
   ```

5. Open <http://localhost:1010/docs> and <http://localhost:1011/docs>. Log in with any username and that
   service's key as the password, then press **Authorize** and paste the same key.

## Linux VM (Ubuntu on Azure)

Start with 2 vCPU and 4 GB of memory.

1. In the Azure portal, turn on the VM's system-assigned managed identity and give it the **Cognitive Services
   OpenAI User** role on the Foundry resource.
2. On the VM:

   ```bash
   sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
   sudo usermod -aG docker $USER && newgrp docker
   git clone https://github.com/abhinavdg-ever/model-router.git
   cd model-router
   cp .env.example .env && chmod 600 .env && nano .env
   ```

3. Fill in `.env`. Run `openssl rand -hex 32` once per service key.

   ```ini
   AZURE_AI_ENDPOINT=https://<resource>.services.ai.azure.com/
   AZURE_AI_API_KEY=
   MODEL_ROUTER_AUTH=entra_id
   MODEL_ROUTER_API_KEYS=<a long random key>
   INCLUSION_API_KEYS=<a different long random key>
   ```

   | Identity | Also set |
   | --- | --- |
   | System-assigned managed identity | nothing |
   | User-assigned managed identity | `AZURE_CLIENT_ID` |
   | Service principal (a VM outside Azure) | `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` |

4. Build, start and check:

   ```bash
   docker compose -f docker-compose.vm.yml up -d --build
   curl http://127.0.0.1:1010/health
   curl http://127.0.0.1:1011/health
   docker compose -f docker-compose.vm.yml exec model-router python -m model_router check gpt-4o
   ```

   The last command shows whether the Azure sign-in works. On `auth_error`, check the role; a new one can take
   a few minutes to apply.

5. Open ports 1010 and 1011 in the VM's network security group, for your office or VPN addresses only.
   Docker bypasses `ufw`, so a `ufw` rule does not protect them.

### HTTPS, before real patient data

Ports 1010 and 1011 are plain HTTP: passwords and patient text travel unencrypted. With two DNS names pointing
at the VM and ports 80 and 443 open:

1. Add `BIND_ADDRESS=127.0.0.1` to `.env` and run
   `docker compose -f docker-compose.vm.yml up -d --force-recreate`. Close 1010 and 1011 in the security group.
2. Install Caddy (`sudo apt-get install -y caddy` on Ubuntu 24.04) and put this in `/etc/caddy/Caddyfile`:

   ```
   router.example.com {
     reverse_proxy 127.0.0.1:1010
   }
   inclusion.example.com {
     reverse_proxy 127.0.0.1:1011
   }
   ```

3. `sudo systemctl reload caddy`

## Optional settings

- **Passwords for people**, one each, instead of sharing a key. Paste the printed `label=sha256...` entry into
  `MODEL_ROUTER_API_PASSWORDS` or `INCLUSION_API_PASSWORDS`:

  ```bash
  docker compose -f docker-compose.vm.yml exec model-router python -m router_api.passwords new alice
  docker compose -f docker-compose.vm.yml exec model-router python -m router_api.passwords new alice --service inclusion-api
  ```

- **Look-back years** when a service note has no dates: `INCLUSION_API_LOOKBACK_YEARS=fhir=<years>,browser=<years>`

## Everyday commands

| To | Run |
| --- | --- |
| Update | `git pull`, then `docker compose -f docker-compose.vm.yml up -d --build` |
| Apply a `.env` change | `docker compose -f docker-compose.vm.yml up -d --force-recreate` |
| See logs | `docker compose -f docker-compose.vm.yml logs -f` |
| Stop | `docker compose -f docker-compose.vm.yml down` |

A restart clears the answers and usage kept in memory.
