<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/citta-lockup-horizontal-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/citta-lockup-horizontal.svg" />
    <img src="assets/brand/citta-lockup-horizontal-dark.svg" alt="Citta — never forget your mind" width="380" />
  </picture>
</p>

<h3 align="center"><em>never forget your mind</em></h3>

<p align="center">
  <strong>Self-hosted, privacy-first wearable memory system for Omi CV1 hardware.</strong><br />
  Local multilingual speech recognition, quote-grounded action items, hybrid vector memory, modular LLM &amp; storage backends, and a quiet multi-theme Android companion — engineered with zero cloud lock-in.
</p>

<p align="center">
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml/badge.svg" /></a>
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml"><img alt="Security" src="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml/badge.svg" /></a>
  <a href="https://doi.org/10.5281/zenodo.25066925"><img alt="Zenodo Concept DOI" src="https://zenodo.org/badge/DOI/10.5281/zenodo.25066925.svg" /></a>
  <a href="https://archive.softwareheritage.org/browse/origin/?origin_url=https://github.com/TinkeringDao/Citta"><img alt="Software Heritage SWHID" src="https://archive.softwareheritage.org/badge/origin/https://github.com/TinkeringDao/Citta/" /></a>
  <a href="https://orcid.org/0009-0000-9750-8713"><img alt="ORCID" src="https://img.shields.io/badge/ORCID-0009--0000--9750--8713-A6CE39.svg" /></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache_2.0-C92A2A.svg" /></a>
  <a href="https://github.com/BasedHardware/omi"><img alt="Hardware: Based Hardware Omi CV1" src="https://img.shields.io/badge/Hardware-Omi_CV1_BLE_%2B_SD-14181C.svg" /></a>
  <img alt="Stack: Python 3.12 + Kotlin Compose" src="https://img.shields.io/badge/Stack-FastAPI_%7C_Kotlin_Compose_%7C_Docker-34363E.svg" />
</p>

<p align="center">
  <a href="#omi-cv1-hardware">Hardware</a> ·
  <a href="#android-companion--themes">Android App</a> ·
  <a href="#architecture--3-tier-custody">Architecture</a> ·
  <a href="#quick-start-self-hosting">Quick Start</a> ·
  <a href="#curated-model-catalog">Models</a> ·
  <a href="#modular-memory--mcp">Memory &amp; MCP</a> ·
  <a href="#security-architecture">Security</a> ·
  <a href="#open-patent-grant-defensive-prior-art--citation">Prior-Art &amp; Citation</a> ·
  <a href="#attribution--license">License</a>
</p>

---

## Omi CV1 Hardware

<p align="center">
  <img src="assets/readme/citta-omi-anatomy.jpg" alt="Omi CV1 Wearable Pendant, Magnetic Charger, and Self-Hosted Citta Node" width="100%" />
</p>

Citta is built from the ground up for **Omi Consumer Version 1 (CV1)** — the open-source, MIT-licensed 25.5 mm wearable pendant created by **[Based Hardware](https://omi.me)** ([`BasedHardware/omi`](https://github.com/BasedHardware/omi)).

- **Pure-Kotlin Clean-Room BLE & SD Stack:** Implements the Omi CV1 GATT protocol directly in Kotlin (`OmiProtocolCore.kt`) with zero precompiled native `.so` blobs required to build.
- **Zero-Loss Away-From-Phone Capture:** When you leave your phone behind, Omi CV1 records raw audio into its 512 MB onboard SD NAND ring buffer. On reconnect, Citta automatically drains unread segments over GATT `30295781`, deduplicates idempotently in SQLite, and advances the pendant read pointer only after durable server confirmation.
- **Hardware Telemetry & Haptics:** Live battery percentage, charging state, physical button bookmarks, and haptic **Find Pendant** (`CAB1AB96`) directly from the companion app.

| GATT Service | Purpose in Citta |
|---|---|
| `19B10001-E8F2-537E-4F6C-D104768A1214` | Live 16 kHz Opus audio streaming & codec negotiation |
| `30295781-43D1-4834-A463-74E6146E7580` | Firmware-gated Gen-3 SD-card ring catch-up & read-pointer ACK |
| `CAB1AB96-2E92-45C2-9D48-C1B4E8A31B92` | Haptic motor trigger for **Find Pendant** & tactile confirmation |
| `0000180F-0000-1000-8000-00805F9B34FB` | Standard BLE Battery & charging state telemetry |

---

## Why Citta?

| Capability | Citta (Self-Hosted) | Typical Cloud Wearable Apps |
|---|---|---|
| **Audio & Voiceprints** | Stays 100% on your own hardware (`CAM++` speaker gate + local VAD) | Uploaded to vendor cloud servers |
| **Speech Recognition** | Local CPU (`Parakeet v3`, `Whisper`, `IndicConformer 600M`) | Cloud ASR APIs billed per minute |
| **Translation** | 100% offline (`IndicTrans2 200M` INT8, 22 Indian langs → EN) | Third-party cloud translation APIs |
| **Action Items** | Quote-grounded verification (rejects hallucinated tasks; ignores TV/podcasts) | Unverified cloud LLM summaries |
| **Memory Storage** | Embedded `SQLite FTS5 + sqlite-vec` + optional Hindsight / Qdrant / Webhook / MCP | Proprietary walled garden |
| **Remote Access** | Built-in `--profile tailscale` auto-HTTPS (`*.ts.net`), zero port forwarding | Vendor accounts & subscription tiers |
| **Authentication** | Zero-account 256-bit QR Device Pairing → Argon2id scoped Bearer tokens | OAuth cloud accounts & tracking |

---

## Android Companion & Themes

<p align="center">
  <img src="assets/readme/citta-app-themes.png" alt="Citta Android Companion across OLED Matte, Pale Blue, Gruvbox, and Paper Light themes" width="100%" />
</p>

The Android companion (`android_app/`, Jetpack Compose + Kotlin) is designed as a calm, daily-driver instrument with **zero cloud accounts** and **zero visual clutter**:

- **5 Quiet Omarchy-Inspired 1dp Themes:** Switch live between **OLED Matte**, **Pale Blue**, **Pale Green**, **Gruvbox**, and **Paper Light** — hairline 1dp borders, muted matte buttons, and zero neon glare.
- **App-First Configuration:** Complete first-run pairing, pick speech/LLM models, toggle memory backends, and export Markdown/JSON without touching server config files.
- **Interactive Feature Explorer:** Try voice wake commands (`"Hey Citta, remind me to..."`), grounded task extraction, hybrid search, and BLE custody flows inside an isolated zero-pollution sandbox before pairing a node.
- **Keystore-Backed Transport:** Stores Bearer tokens strictly inside Android Keystore (`AES-256-GCM`), enforces HTTPS outside RFC 1918 / RFC 6598 Tailscale CGNAT, and fails over seamlessly between LAN and Tailscale Serve.

---

## Architecture & 3-Tier Custody

<p align="center">
  <img src="assets/readme/citta-architecture.png" alt="Citta 3-Tier Zero-Loss Custody Architecture and Hardened Docker Pipeline" width="100%" />
</p>

Every spoken moment passes through a deterministic, crash-safe custody chain:

1. **Tier 1 — Omi CV1 Pendant:** Streams 16 kHz Opus packets live over BLE when in range, and records continuously to its 512 MB SD NAND ring buffer when disconnected.
2. **Tier 2 — Citta Android Relay:** Reassembles BLE packets in pure Kotlin, buffers batches to an encrypted disk-backed spool (`CustodySpoolStore.kt`) across network drops, and uploads idempotently over LAN or Tailscale HTTPS.
3. **Tier 3 — Hardened Citta Gateway (`uid 10001`, read-only rootfs):** Decodes Opus → applies 18s Silero VAD + quiet-pendant peak gain normalization → verifies speaker identity with `CAM++` (quarantining background TV/podcast audio so it never creates fake personal todos) → transcribes locally → extracts quote-grounded Memories, Action Items, and Waiting-On commitments → indexes into SQLite `FTS5` (with German umlaut folding) + `sqlite-vec` 4-way RRF.

---

## Quick Start (Self-Hosting)

### 1. Start Your Citta Node

```bash
git clone https://github.com/TinkeringDao/Citta.git
cd Citta
./scripts/bootstrap-env.sh
docker compose up -d
docker compose logs citta-gateway | grep -A 35 "PAIRING QR"
```

First boot generates a cryptographically random **256-bit one-time pairing secret** and renders a terminal QR code + `citta://pair?...` URI. Once claimed (or expired), the pairing secret is permanently invalidated.

### 2. Pair the Android Companion

```bash
cd android_app
./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Open **Citta** on your phone, paste or scan the `citta://pair?...` URI from the gateway logs, and complete setup directly inside the app (owner name, speech & language models, optional memory sync, and theme).

### 3. Optional Compose Profiles

Mix and match profiles depending on your hardware and memory stack:

```bash
# Automatic Let's Encrypt HTTPS remote access via Tailscale Serve (zero port forwarding)
docker compose --profile tailscale up -d

# Optional Hindsight temporal knowledge-graph memory sidecar
docker compose --profile hindsight up -d

# Optional Qdrant external vector database sidecar
docker compose --profile qdrant up -d

# Optional Ollama sidecar instead of the built-in llama.cpp supervisor
docker compose --profile ollama up -d

# NVIDIA GPU acceleration for local LLM inference
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

Already running Hindsight, Qdrant, or Ollama on your LAN or NAS? See [`docs/PERSONAL_OVERLAY.md`](docs/PERSONAL_OVERLAY.md) to attach existing services via gitignored `.env` and `docker-compose.override.yml` without modifying tracked repository files.

---

## Curated Model Catalog

Docker images stay thin — models are downloaded on demand inside the app into `/data/models`. Every directly downloadable catalog artifact pins an **immutable upstream commit URL** and a **64-character SHA-256 checksum** enforced fail-closed before saving.

| Stage | Model ID | Languages / Role | Size | Min RAM | Upstream License |
|---|---|---|---:|---:|---|
| **ASR** | `parakeet-tdt-0.6b-v3-int8` *(recommended)* | 25 European languages (EN, DE, FR, ES, NL, …) | 640 MB | 2 GB | CC-BY-4.0 |
| **ASR** | `faster-whisper-base` | 99 languages + fast spoken LID | 145 MB | 1 GB | MIT |
| **ASR** | `faster-whisper-small` | 99 languages balanced CPU fallback | 480 MB | 2 GB | MIT |
| **Indic ASR** | `indicconformer-600m-rnnt` *(gated HF)* | 22 Indian languages (ML, HI, TA, TE, KN, BN, …) | 2.4 GB | 4 GB | MIT |
| **Translation** | `indictrans2-200m-int8` *(offline ONNX)* | 22 Indian languages → English (zero cloud) | 260 MB | 1 GB | MIT |
| **Embedding** | `multilingual-e5-small-int8` *(recommended)* | 384-dim semantic search across 100+ languages | 118 MB | 1 GB | MIT |
| **Voiceprint** | `campp-voiceprint` *(recommended)* | Owner vs. speaker / background gate | 28 MB | 1 GB | Apache-2.0 |
| **LLM** | `gemma-4-e2b-q4` *(recommended)* | Local CPU extraction & recall (`llama.cpp`) | 3.2 GB | 6 GB | Gemma Terms |
| **LLM** | `gemma-3-1b-q4` | Compact local LLM for 4–8 GB SBCs / Pi 5 | 810 MB | 2 GB | Gemma Terms |
| **LLM** | `qwen3-4b-q4` | High-accuracy Apache-2.0 local LLM | 2.5 GB | 6 GB | Apache-2.0 |
| **LLM (BYOK)** | OpenAI-compatible / Ollama | Any local or remote OpenAI-compatible API | — | — | User-managed |

> **Runtime License Separation:** Third-party model weights are never bundled in this repository or container images; they remain subject to their respective upstream licenses (see [`LEGAL.md`](LEGAL.md)).

---

## Modular Memory & MCP

Out of the box, Citta needs **zero external databases**: embedded **SQLite** runs full-text search (`FTS5` with German umlaut folding `ä/ö/ü/ß ↔ ae/oe/ue/ss`) fused with native `sqlite-vec` cosine similarity via 4-way Reciprocal Rank Fusion (RRF), plus temporal memory invalidation.

Optionally enable any combination of external sinks from the app:

- **Hindsight** (`--profile hindsight` or existing server) — temporal knowledge-graph sync.
- **Qdrant** (`--profile qdrant` or existing server) — external vector collection mirroring.
- **Signed Webhook** — canonical `X-Citta-Signature: sha256=<HMAC>` JSON event delivery.
- **One-Tap Export** — full lossless Markdown (`/v1/export/markdown`) and JSON (`/v1/export/json`) export.
- **Authenticated MCP Server (`/mcp`)** — mint a least-privilege `mcp`-scoped Bearer token (`POST /v1/devices/tokens` with `{"scopes": ["mcp"]}`) so desktop AI assistants can search memories, read todos, or add notes without admin access to settings or device management:

```json
{
  "mcpServers": {
    "citta": {
      "url": "https://<your-node>.<tailnet>.ts.net/mcp",
      "headers": {
        "Authorization": "Bearer citta_<your_mcp_scoped_token>"
      }
    }
  }
}
```

---

## Security Architecture

A wearable memory node holds deeply personal audio and context. Security is engineered into Citta's core and verified by adversarial regression tests ([`tests/test_security.py`](tests/test_security.py)):

- **Zero-Account Pairing & Argon2id Tokens:** 256-bit one-time pairing secret → per-device Bearer tokens stored strictly as Argon2id hashes with constant-time verification and scoped RBAC (`admin`, `device`, `mcp`).
- **Default-Deny Surface:** Every `/v1/*`, `/mcp`, and WebSocket route requires valid Bearer auth. Only `/healthz` (`{"status":"ok"}`) and rate-limited `/v1/pair/claim` are unauthenticated; Swagger/OpenAPI docs are disabled by default.
- **DNS-Pinned, Per-Hop SSRF Egress Guard:** All outbound HTTP calls (`safe_egress_request` / `safe_egress_stream`) resolve DNS once per hop, validate **every** returned IP against cloud metadata (`169.254.0.0/16`, `fd00:ec2::/32`), link-local, loopback, and private ranges, and pin TCP directly to the validated IP while preserving `Host` and TLS SNI certificate validation — eliminating DNS rebinding TOCTOU and redirect bypasses.
- **Fail-Closed Supply-Chain Verification:** Model downloads reject missing/malformed SHA-256 digests before opening any socket and enforce HTTPS-only bounded redirects with cross-origin auth header stripping.
- **Zero `docker.sock` Container Hardening:** Local LLM hot-reloading runs over an isolated Docker bridge network to `citta-llm` via a shared secret. Both containers run non-root (`uid 10001`), `read_only: true`, `cap_drop: [ALL]`, and `no-new-privileges: true`.

Read the full threat model and vulnerability disclosure policy in [`SECURITY.md`](SECURITY.md).

---

## Development & Verification

```bash
# Install Python dev dependencies
uv sync --extra dev

# Run backend & adversarial security test suite
uv run pytest -v

# Lint Python sources
uv run ruff check src tests scripts

# Run repository OPSEC hygiene check
python3 scripts/check_opsec.py

# Run pure-Kotlin Android protocol & policy unit tests
cd android_app && ./gradlew testDebugUnitTest
```

---

## Open Patent Grant, Defensive Prior-Art & Citation

To ensure this self-hosted wearable custody, local verification, and privacy-first memory architecture remains permanently open and free from third-party enclosure or patent lock-in, **Citta** combines an explicit open-source patent license with multi-anchor statutory defensive publication (*Sperrveröffentlichung*):

1. **Royalty-Free Patent License & Defensive Termination ([`Apache-2.0` Section 3](LICENSE))** — Every contributor grants a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable patent license to make, use, sell, import, and distribute Citta. Any entity initiating patent litigation alleging that Citta constitutes direct or contributory patent infringement automatically terminates all patent licenses granted to it under `Apache-2.0`.
2. **Permanent Prior-Art Public Disclosure (`Art. 54(2) EPC`, `§ 3 Abs. 1 PatG`, `35 U.S.C. § 102(a)(1)`)** — Citta's four core mechanisms — (i) clean-room pure-Kotlin BLE GATT and Gen-3 SD NAND ring-buffer custody (`OmiProtocolCore.kt` + `CustodySpoolStore.kt`) with server-confirmed read-pointer advancement, (ii) local `Silero VAD` + `CAM++` speaker-quarantined multilingual ASR/offline `IndicTrans2` translation and quote-grounded action-item verification, (iii) zero-external-database `SQLite FTS5` (German umlaut folding) + `sqlite-vec` 4-way RRF hybrid memory with temporal invalidation and scope-restricted `/mcp`, and (iv) DNS-pinned per-hop TLS-SNI SSRF egress (`safe_egress_request`) + fail-closed SHA-256 commit-pinned model supply-chain verification + zero-`docker.sock` LLM supervision — are anchored in the permanent scholarly and software-preservation record via:
   - **CERN Zenodo Software Archive (`v1.0.0`, `Apache-2.0`)** — Version DOI [`10.5281/zenodo.25066926`](https://doi.org/10.5281/zenodo.25066926) · Concept DOI (all versions) [`10.5281/zenodo.25066925`](https://doi.org/10.5281/zenodo.25066925)
   - **DigiCert `RFC 3161` SHA-512 Cryptographic Timestamp Token (`.tsr`)** — Archived alongside `Citta-v1.0.0.tar.gz` (`SHA-256: 45285bcbab2eb7b8267e7a9c153de4fe14b82312ecd604c5c0c1cd9d0e0d8c0d`) on Zenodo (`Serial: 0x0D45B8ABF706D15236596931122AC25C`, `Dec 10 18:53:22 2026 GMT`, `Policy OID: 2.16.840.1.114412.7.1`)
   - **Software Heritage (`SWHID`) & SSH-Signed Git History** — Revision [`swh:1:rev:868f609fa078367621f9cc74e799b4963a3fb5c2`](https://archive.softwareheritage.org/swh:1:rev:868f609fa078367621f9cc74e799b4963a3fb5c2) · Snapshot [`swh:1:snp:d494e4ac461bad25fcd7780ab94880a1389ea6c7`](https://archive.softwareheritage.org/swh:1:snp:d494e4ac461bad25fcd7780ab94880a1389ea6c7) + [`CITATION.cff`](CITATION.cff) & [`.zenodo.json`](.zenodo.json)
   - **Author ORCID** — [`0009-0000-9750-8713`](https://orcid.org/0009-0000-9750-8713) (`Arackal Sanu, Vaisakhan`, TinkeringDao Labs)

```bibtex
@software{arackalsanu2026citta,
  author       = {Arackal Sanu, Vaisakhan},
  title        = {Citta: Self-Hosted, Privacy-First Wearable Memory System for Omi CV1 Hardware},
  version      = {1.0.0},
  publisher    = {TinkeringDao Labs / CERN Zenodo},
  year         = {2026},
  month        = {12},
  doi          = {10.5281/zenodo.25066926},
  url          = {https://github.com/TinkeringDao/Citta}
}
```

---

## Attribution & License

- **License:** Citta is licensed under the **Apache License, Version 2.0** (see [`LICENSE`](LICENSE)).
- **Hardware Attribution:** Citta provides clean-room BLE GATT and Gen-3 SD-card ring custody interoperability for **Omi CV1** open-source wearable hardware designed by **Based Hardware** ([omi.me](https://omi.me) · [BasedHardware/omi](https://github.com/BasedHardware/omi), MIT License). Citta is an independent open-source project and is not affiliated with or endorsed by Based Hardware.
- **Legal & Consent:** See [`NOTICE`](NOTICE) and [`LEGAL.md`](LEGAL.md) for third-party attributions, model license boundaries, and local audio recording consent responsibilities.
