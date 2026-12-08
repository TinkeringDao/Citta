# Citta — *never forget your mind*

<p align="center">
  <img src="assets/brand/citta-hero-banner.svg" alt="Citta — never forget your mind" width="520" />
</p>

<p align="center">
  <strong>Self-hosted, privacy-first wearable memory system with modular speech/LLM models, pluggable memory backends, and an app-first Android companion.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache_2.0-D71921.svg" /></a>
  <a href="SECURITY.md"><img alt="Security: Zero-Account Pairing" src="https://img.shields.io/badge/Auth-QR_Device_Pairing-0E7C7B.svg" /></a>
  <a href="LEGAL.md"><img alt="Attribution: Based Hardware / Omi" src="https://img.shields.io/badge/Hardware-Omi_CV1_%2B_Phone_Mic-14181C.svg" /></a>
</p>

---

## Why Citta

- **100% Self-Hosted & Private:** Your spoken conversations, voiceprint, transcripts, memories, and action items stay on hardware you control.
- **Straightforward Docker Install:** Thin multi-arch containers (`citta-gateway` + optional isolated `citta-llm`) — no 10 GB pre-baked images. Pick and download models directly inside the Android app.
- **Modular Models (Your Hardware, Your Languages):** Choose one-tap hardware presets (*Lite CPU*, *Multilingual CPU*, *GPU / BYOK*) or swap individual ASR (`Parakeet-TDT-0.6B-v3` 25 European languages, `IndicConformer-600M-RNNT` 22 Indian languages, `faster-whisper`), offline translation (`IndicTrans2-200M`), and LLM (`Gemma 4`, `Qwen 3`, `Llama 3.2`, or any OpenAI-compatible / Ollama endpoint).
- **Modular Memory Backends:** Runs out of the box on embedded **SQLite (`FTS5` + `sqlite-vec` multilingual embeddings)** with zero extra containers. Optionally enable **Hindsight** (`--profile hindsight`), **Qdrant**, a **Signed HMAC-SHA256 Webhook**, one-tap **Markdown/JSON export**, or connect external AI tools via Citta's authenticated **`/mcp` server**.
- **Built for Home & Away (`Tailscale` First-Class):** Optional `--profile tailscale` automatically provisions a trusted `https://<node>.<tailnet>.ts.net` endpoint via `tailscale serve`, with automatic LAN ↔ Tailscale failover in the app.
- **Security Engineered In:** Zero-account 256-bit QR Device Pairing → Argon2id-hashed scoped Bearer tokens across every HTTP, WebSocket, and MCP route; SSRF egress guards; zero `docker.sock` mounting; non-root read-only containers.
- **App-First Setup & Interactive Feature Explorer:** Pair by scanning a QR code, enroll your voiceprint, download models, choose your memory backend, switch between 5 Omarchy-inspired 1dp minimal-border themes (**OLED Matte**, **Pale Blue**, **Pale Green**, **Gruvbox**, **Paper Light**), and click through every capability in an isolated interactive sandbox — with or without an Omi pendant via **Phone-Mic Capture Mode**.

---

## Quick Start (Self-Hosting)

```bash
cp .env.example .env
docker compose up -d
docker compose logs citta-gateway | grep -A 35 "PAIRING QR"
```

1. Open the **Citta** Android app (`dev.tinkeringdao.citta`).
2. Scan the pairing QR code printed in the gateway logs (or discover your node automatically on LAN via mDNS).
3. Complete setup completely inside the app: set your name, optional 15-second voiceprint, language/model profile, memory backend, and theme.

### Optional Compose Profiles

```bash
# Automatic HTTPS remote access via Tailscale Serve
docker compose --profile tailscale up -d

# Optional Hindsight temporal knowledge-graph sidecar
docker compose --profile hindsight up -d

# Optional Ollama sidecar instead of built-in llama.cpp supervisor
docker compose --profile ollama up -d

# NVIDIA GPU acceleration for local LLM inference
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

---

## Attribution & License

Citta is licensed under the **Apache License, Version 2.0** (see [`LICENSE`](LICENSE)).

Citta provides clean-room BLE GATT and SD-card audio interoperability for **Omi CV1** open-source wearable hardware created by **Based Hardware** ([omi.me](https://omi.me) / [BasedHardware/omi](https://github.com/BasedHardware/omi)). Citta is an independent open-source project and is not affiliated with Based Hardware. See [`NOTICE`](NOTICE) and [`LEGAL.md`](LEGAL.md) for complete third-party attribution, runtime model license separation, and recording consent compliance notices.
