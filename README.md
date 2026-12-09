# Citta — *never forget your mind*

<p align="center">
  <img src="assets/brand/citta-hero-banner.svg" alt="Citta — never forget your mind" width="520" />
</p>

<p align="center">
  <strong>Self-hosted, privacy-first wearable memory system for Omi CV1 hardware with modular local speech/LLM models, pluggable memory backends, and a quiet multi-theme Android companion.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache_2.0-C92A2A.svg" /></a>
  <a href="SECURITY.md"><img alt="Security: Zero-Account Pairing" src="https://img.shields.io/badge/Auth-QR_Device_Pairing-2A6F6D.svg" /></a>
  <a href="LEGAL.md"><img alt="Hardware: Based Hardware Omi CV1" src="https://img.shields.io/badge/Hardware-Omi_CV1_BLE_%2B_SD-14181C.svg" /></a>
</p>

---

## Highlights

- **100% Self-Hosted & Private:** Spoken conversations, CAM++ voiceprints, transcripts, semantic embeddings, and action items stay on hardware you control.
- **Zero-Loss Omi CV1 BLE & Gen-3 SD Custody:** Pure-Kotlin Android BLE relay with live Opus streaming (`19B10001`), crash-safe phone spooling, firmware-gated Gen-3 SD ring catch-up (`30295781`), battery/charging telemetry, and haptic Find Pendant (`CAB1AB96`) — zero precompiled native `.so` blobs needed to build.
- **Modular Speech, Translation & LLM Models:** Thin Docker images with in-app SHA-256-verified model downloads into `/data/models`:
  - **Speech (ASR):** NVIDIA `Parakeet-TDT-0.6B-v3` (25 European languages), `faster-whisper` (99 languages), and optional AI4Bharat `IndicConformer-600M-RNNT` (22 Indian languages via 0.7 MB language adapters).
  - **Translation:** Optional 100% offline AI4Bharat `IndicTrans2-200M` INT8 (Indic → English, zero cloud translation).
  - **Reasoning (LLM):** Local isolated `llama.cpp` supervisor (`Gemma 4 E2B`, `Gemma 3 1B`, `Qwen 3 4B`, zero `docker.sock`) or any external OpenAI-compatible / Ollama endpoint configured directly in the app.
- **Modular Memory Backends:** Runs out of the box on embedded **SQLite (`FTS5` + German umlaut folding + `sqlite-vec` `multilingual-e5-small` 4-way RRF)**. Optionally enable **Hindsight** (`--profile hindsight` or an existing server), **Qdrant**, a **Signed HMAC-SHA256 Webhook**, one-tap **Markdown/JSON export**, or connect external AI clients via Citta's authenticated **`/mcp` server**.
- **Built for Home & Away (`Tailscale` First-Class):** Optional `--profile tailscale` automatically provisions a trusted `https://<node>.<tailnet>.ts.net` endpoint via `tailscale serve`, with automatic LAN ↔ Tailscale failover in the Android app.
- **Security Engineered In:** Zero-account 256-bit QR Device Pairing → Argon2id-hashed scoped Bearer tokens across every HTTP, WebSocket, and MCP route; SSRF egress guards; Android Keystore AES-256-GCM token storage; zero `docker.sock`; non-root read-only containers.
- **App-First Setup, 5 Omarchy Themes & Interactive Explorer:** Configure identity, models, memory backends, and themes (**OLED Matte**, **Pale Blue**, **Pale Green**, **Gruvbox**, **Paper Light**) completely inside the Android app, and preview every capability in an isolated sandbox with zero database pollution.

---

## Quick Start (Self-Hosting)

```bash
./scripts/bootstrap-env.sh
docker compose up -d
docker compose logs citta-gateway | grep -A 35 "PAIRING QR"
```

1. Build or install the Android companion (`cd android_app && ./gradlew assembleDebug`).
2. Paste or open the `citta://pair?...` URI printed in the gateway logs.
3. Finish setup inside the app: set your name, choose speech and language models, toggle any optional external memory backend, and select your theme.

### Optional Compose Profiles

```bash
# Automatic HTTPS remote access via Tailscale Serve
docker compose --profile tailscale up -d

# Optional Hindsight temporal knowledge-graph sidecar
docker compose --profile hindsight up -d

# Optional Qdrant external vector store sidecar
docker compose --profile qdrant up -d

# Optional Ollama sidecar instead of built-in llama.cpp supervisor
docker compose --profile ollama up -d

# NVIDIA GPU acceleration for local LLM inference
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

For connecting Citta to existing personal homelab services (such as an already-running Hindsight or Ollama host) without modifying tracked Git files, see [`docs/PERSONAL_OVERLAY.md`](docs/PERSONAL_OVERLAY.md).

---

## Attribution & License

Citta is licensed under the **Apache License, Version 2.0** (see [`LICENSE`](LICENSE)).

Citta provides clean-room BLE GATT and Gen-3 SD-card ring custody interoperability for **Omi CV1** open-source wearable hardware created by **Based Hardware** ([omi.me](https://omi.me) / [BasedHardware/omi](https://github.com/BasedHardware/omi)). Citta is an independent open-source project and is not affiliated with Based Hardware. See [`NOTICE`](NOTICE) and [`LEGAL.md`](LEGAL.md) for full attribution, runtime model license separation, and audio recording consent compliance.
