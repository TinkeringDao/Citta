# Security Policy

## Threat Model & Architectural Defenses

A **Citta Node** stores highly sensitive personal spoken memories. Security is engineered into the core rather than bolted on:

1. **Zero-Account Device Pairing & Scoped Bearer Tokens**
   - First container boot generates a cryptographically random 256-bit one-time pairing secret (`secrets.token_urlsafe(32)`), expiring automatically once claimed or after the pairing TTL.
   - Pairing issues a per-device Bearer **Device Token** stored strictly as an **Argon2id** hash (with constant-time verification via `hmac.compare_digest` and prefix lookup).
   - **Default-Deny Routing:** Every `/v1/*`, `/v2/*`, `/mcp`, and WebSocket route requires a valid `Authorization: Bearer <token>` (or WebSocket subprotocol/header token). Only `/healthz` (`{"status":"ok"}` with zero host/version leakage) and `/v1/pair/claim` (strictly rate-limited with lockout) are unauthenticated.
   - Destructive endpoints (such as `/v1/system/clear-all`) require an explicit `admin` token scope **and** a confirmation header (`X-Citta-Confirm: CLEAR_ALL_DATA`).

2. **SSRF & Supply-Chain Egress Hardening**
   - All owner-configured external URLs (BYOK LLM, Hindsight, Qdrant, Webhook) pass through `citta.security.validate_egress_url()`: strict `http`/`https` scheme allowlist, DNS resolution check blocking link-local/cloud metadata (`169.254.169.254`, `fd00::/8`), loopback (`127.0.0.0/8`, `::1`), and RFC 1918 private networks by default unless explicitly opted in via `CITTA_ALLOW_PRIVATE_EGRESS=true` (for LAN/Docker bridge services).
   - In-app model downloads only accept entries from the built-in **SHA-256-pinned Model Catalog** unless the operator explicitly enables `CITTA_ALLOW_CUSTOM_MODEL_URLS=true`.

3. **Zero `docker.sock` Container Isolation**
   - `citta-gateway` never mounts `/var/run/docker.sock`.
   - Local LLM hot-reloading runs over the private Docker bridge network via `citta.llm_supervisor`, authenticated with a container-only shared secret and strictly confined to `/data/models`.
   - Containers run as non-root (`USER 10001:10001`), with `read_only: true`, `cap_drop: [ALL]`, and `no-new-privileges: true`.

4. **Transport, Input & Abuse Controls**
   - Recommended remote access uses the built-in `--profile tailscale` sidecar with automatic `tailscale serve` Let's Encrypt HTTPS (`https://<node>.<tailnet>.ts.net`).
   - Android `network_security_config.xml` restricts cleartext HTTP strictly to RFC 1918 private LAN and Tailscale CGNAT (`100.64.0.0/10`) and enforces HTTPS everywhere else.
   - Sliding-window rate limiting, HTTP upload caps, WebSocket frame/concurrency limits, parameterized SQL queries, strict FTS5 query sanitization, HMAC-SHA256 webhook signatures, and restrictive security headers (`CSP`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, deny-by-default CORS).

## Reporting a Vulnerability

Please **do not** open public issues for security vulnerabilities. Report vulnerabilities privately to the maintainer (`security@tinkeringdao.dev`) with reproduction steps, affected commit/image digest, and impact assessment. Confirmed issues are prioritized and patched before public disclosure.
