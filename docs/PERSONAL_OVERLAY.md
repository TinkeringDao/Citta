# Private Personal Overlays (Zero-Leak Local Development)

Citta keeps all source code, Dockerfiles, and Compose templates 100% generic. If you develop on this repository while daily-driving Citta against your own homelab (such as an existing Hindsight server, external Ollama instance, or custom LAN bindings), keep all personal configuration strictly outside Git:

1. **Runtime Settings (Preferred — Inside the App):**
   Owner name, spoken languages, active speech/LLM models, Hindsight endpoint/namespace, Qdrant URL, and signed webhook URL are stored in `/data/citta.db` (configured from the Android app) — never in source code.

2. **Gitignored `.env` and `docker-compose.override.yml`:**
   Both `.env` and `docker-compose.override.yml` are permanently ignored in `.gitignore`. Docker Compose automatically merges `docker-compose.override.yml` on `docker compose up -d`.

   Example local `docker-compose.override.yml` (never committed):

   ```yaml
   services:
     citta-gateway:
       environment:
         CITTA_ALLOW_PRIVATE_EGRESS: "true"
         CITTA_LAN_URL: "http://my-server.local:8000"
         CITTA_TAILSCALE_URL: "https://citta.my-tailnet.ts.net"
       extra_hosts:
         - "host.docker.internal:host-gateway"
   ```

3. **Pre-Commit Verification:**
   Run `python3 scripts/check_opsec.py` before opening any pull request to confirm no private IP addresses, Tailscale addresses, tokens, or personal data entered tracked files.
