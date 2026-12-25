<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/citta-lockup-horizontal-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/citta-lockup-horizontal.svg" />
    <img src="assets/brand/citta-lockup-horizontal-dark.svg" alt="Citta — never forget your mind" width="360" />
  </picture>
</p>

<p align="center">
  <strong>Self-hosted wearable memory system for Omi CV1 (<code>BLE</code> + <code>SD</code>) hardware.</strong><br />
  Zero-cloud audio custody, local multilingual ASR &amp; speaker gating, quote-grounded tasks, embedded <code>SQLite FTS5 + sqlite-vec</code> search, 24h hardware telemetry, optional custom CV1 firmware, and an Android companion.
</p>

<p align="center">
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml/badge.svg" /></a>
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml"><img alt="Security" src="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml/badge.svg" /></a>
  <a href="https://doi.org/10.5281/zenodo.25066925"><img alt="Zenodo DOI" src="https://zenodo.org/badge/DOI/10.5281/zenodo.25066925.svg" /></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache_2.0-C92A2A.svg" /></a>
  <a href="https://github.com/BasedHardware/omi"><img alt="Hardware: Omi CV1" src="https://img.shields.io/badge/Hardware-Omi_CV1_BLE_%2B_SD-14181C.svg" /></a>
</p>

---

## Citta vs. Official Omi App & Cloud

Citta is an independent, Apache-2.0 self-hosted alternative to the official Based Hardware app and cloud for **Omi Consumer Version 1 (CV1)** pendants. It trades Omi's managed cloud ecosystem for full local ownership, zero subscription limits, and direct hardware access.

| Capability | Citta (Self-Hosted) | Official Omi App & Cloud |
| :--- | :--- | :--- |
| **Pricing & Quotas** | **$0/month**, Apache-2.0, no accounts, no transcription minute cap, no query cap, no fair-use throttling. | **Free:** 300 cloud min/mo, 30 Ask Omi queries/mo (unlimited live phone on-device STT only). **Omi Pro:** \$29.99/mo (\$269.91/yr), 1,000 queries/mo, rolling Fair Use triggers (4h/24h, 16h/3d, 20h/7d). |
| **Self-Hosting & Client Lock-In** | Single `docker compose up -d` (`citta-gateway` + `citta-llm`, no external SaaS). Android app pairs directly to your LAN or Tailscale HTTPS node. | MIT codebase, but production self-hosting is officially unsupported (requires wiring 10+ cloud services: Firebase/Firestore/GCS, Pinecone, Typesense, Redis, STT/LLM APIs). Release mobile binaries compile out custom backend URLs and pin `api.omi.me`. |
| **Data Custody & Audio Storage** | Single local SQLite WAL database on your node. Raw audio is decoded ephemerally in memory and never archived to disk. Optional BYOK LLM stays under your node's egress policy. | Stored on Google Cloud (Firestore, GCS), Pinecone, Typesense, and processed via third-party STT/LLM APIs. Default *Standard Protection* stores transcripts and memories in plaintext in Firestore; opt-in *Enhanced Protection* uses a server-held key (not E2EE). Neither macOS BYOK nor mobile Custom STT makes Omi fully local — summaries, memories, and offline pendant recordings still route through Omi servers. |
| **Speech Recognition (ASR)** | **100% local CPU ASR** for both live BLE and offline SD sync: `Parakeet-TDT-0.6B-v3` (25 European langs), `faster-whisper` (99 langs), `IndicConformer-600M` (22 Indian langs) with per-utterance code-switching, plus offline `IndicTrans2-200M` translation. | Cloud streaming (Modulate Velma-2 / Soniox) and cloud batch Parakeet. Mobile on-device Apple Speech / Whisper applies to live audio only; offline pendant syncs always upload to Omi Cloud. |
| **Speaker Gate & Extraction Hygiene** | Local `CAM++` voiceprint gate quarantines background TV/podcast audio (`Listening`) from personal tasks; verbatim quote-grounding (`>= 70%` overlap), task feedback learning from dismissed items, deterministic claim verifier, and spoken indirect prompt-injection quarantine. | Biometric own-voice profile, cloud diarization (`pyannote`/`nemotron`), and People voice teaching (requires cloud audio retention); general LLM summaries and action items. |
| **BLE & Offline SD Custody** | Pure-Kotlin BLE/SD client (zero `.so` blobs) with **3-tier crash-safe custody**: pendant SD NAND -> Android SQLite WAL spool -> gateway idempotent dedup. Advances pendant `read_seq` only after durable gateway ACK (`FW >= 3.0.20` safety gate, corrupt-sector step-over, 12s/30s BLE watchdogs, Tailscale MagicDNS). | Live BLE streaming + CV1 SD NAND ring catch-up (`FW 3.0.20+`), uploading offline recordings directly to Omi Cloud. |
| **CV1 Diagnostics & Dormant Silicon** | 24h hardware telemetry ledger (Tier-2 diagnostics `19B10041/42`, bootloader SHA-256 `19B10043`, RTC drift, overnight acoustic-sleep overlap). Includes optional `3.0.27-citta` firmware overlay + `Mode.TEST_ONLY` BLE MCUmgr OTA controller unlocking the dormant **ST LSM6DS3TR-C** 6-axis IMU and power-gated **Nordic nRF7002** Wi-Fi 6 scan (`0 uA` idle) with 1-tap rollback to stock `3.0.26`. | Stock CV1 firmware leaves the onboard `LSM6DS3TR-C` IMU dormant (used only for System OFF RTC) and `nRF7002` Wi-Fi 6 disabled. App exposes LED dimming, mic gain, button config, Find Device, and stock OTA. |
| **Search, Memory & Recall** | Embedded SQLite `FTS5` (with German umlaut folding) + `sqlite-vec` (`multilingual-e5-small` 384-dim ONNX) 4-way RRF, chronological timeline with quiet-gap buckets, grounded single-turn `/v1/ask` recall, and optional `Hindsight` / `Qdrant` sinks. | Pinecone + Typesense search, visual Brain Map knowledge graph, and multi-turn LangGraph Ask Omi chat (22+ tools, Telegram/iMessage channels). |
| **Integrations, MCP & Export** | Self-hosted authenticated `/mcp` server (5 tools, `mcp`-scoped tokens, `untrusted_spoken_data` envelope), HMAC-SHA256 webhooks, REST API, episode `PDF` / `Markdown` / `TXT` export with Android Share Sheet, archive JSON/Markdown export, and direct SQLite file ownership. | Hosted `api.omi.me/v1/mcp` (27 tools), 580+ App Store plugins, native Apple Health / Reminders, Google Calendar, Todoist / Asana / ClickUp, Twilio phone call recording, JSON export, and `omi-cli`. |
| **Clients & Hardware Scope** | Android 12+ companion + self-hosted Linux/Docker node (REST & `/mcp` APIs are platform-agnostic). Targets **Omi CV1 (`FW >= 3.0.20`)** + HTTP audio ingest. | iOS, Android, Apple Watch, macOS desktop (auto meeting capture + screen Rewind/OCR), Web (`app.omi.me`), pre-release Windows/Linux. Supports CV1, Omi Glass, Apple Watch, Limitless, Bee, PLAUD, Fieldy, Friend, and Ray-Ban Meta. |

**When Official Omi is a better fit:**
- You need an **iOS app**, **Apple Watch** capture, **macOS desktop** meeting/screen Rewind, or a hosted web dashboard.
- You use **third-party wearables** (Limitless, Bee, PLAUD, Ray-Ban Meta, Omi Glass) rather than an Omi CV1 pendant.
- You want a **managed app marketplace**, **Twilio phone-call recording**, **cloud audio playback**, or native Calendar/Reminders integrations without connecting `/mcp` or webhooks yourself.

<sub>Official Omi details reflect [`BasedHardware/omi`](https://github.com/BasedHardware/omi) source, documentation, and plan catalog as of December 2026; upstream pricing and limits may change.</sub>

---

## Omi CV1 Hardware, Telemetry & Custom Firmware

<p align="center">
  <img src="assets/readme/citta-omi-anatomy.jpg" alt="Omi CV1 Wearable Pendant, Magnetic Charger, and Self-Hosted Citta Node" width="100%" />
</p>

Citta targets **Omi Consumer Version 1 (CV1, nRF5340-CLAA)** — the MIT-licensed 25.5 mm wearable pendant by **[Based Hardware](https://omi.me)** ([`BasedHardware/omi`](https://github.com/BasedHardware/omi)):

- **Pure-Kotlin GATT & Gen-3 SD Ring Custody (`OmiProtocolCore.kt`, `ring_custody.py`):** Clean-room BLE client with zero precompiled `.so` blobs. While disconnected, CV1 spools audio into its 512 MB SD NAND ring buffer; on reconnect, Citta drains 200-record batches over `30295781`, commits raw batches into an app-private Android SQLite WAL spool (`CustodySpoolStore.kt`), deduplicates idempotently on the gateway by `(ring_id, start_seq, end_seq)`, and advances the pendant `read_seq` only after durable commit (guarded by a `FW >= 3.0.20` semver check and corrupt-sector step-over).
- **24-Hour Hardware Telemetry Ledger (`src/citta/telemetry.py`, `GET/POST /v1/ble/telemetry`):** Decodes 38-byte Tier-2 diagnostics (`19B10041`: reset cause, uptime, battery mV, mic overruns, BLE TX drops, storage errors, connection interval & PHY), 96-byte recovery/boot records (`19B10042`), 44-byte bootloader SHA-256 identity (`19B10043`), RTC drift, feature bitmask (`19B10021`), and overnight acoustic-sleep (`T5838` AAD) overlap reconstruction.
- **Optional `3.0.27-citta` Firmware Overlay & Safe BLE OTA (`firmware/citta_cv1_v3_0_27/`, `OmiFirmwareDfuController.kt`):** Idempotent Zephyr overlay on Based Hardware `v3.0.26` that activates two dormant chips already on the CV1 PCB inside the fixed `941,568 B` (`0xE5E00`) app partition without modifying `main.c`, `pm_static.yml`, or MCUboot:
  - **ST LSM6DS3TR-C 6-axis IMU (`32403790`/`32403791`):** 26 Hz low-power accelerometer (~24 uA), hardware pedometer, tap counter, die temperature, and `on_desk` / `worn` / `walking` / `charging` state while preserving System OFF RTC timestamping.
  - **Nordic nRF7002 Wi-Fi 6 (`19B10050–52`):** Power-gated (`0 uA` idle) on-demand 2.4/5 GHz scan service (`CONFIG_NRF70_SCAN_ONLY=y`), deferred out of Safe Mode.
  - **Safe App-Only BLE MCUmgr DFU (`OmiFirmwareDfuController.kt`):** Enforces ZIP SHA-256, `manifest.json` (`image_index == 0`), MCUboot magic (`0x96F3B83D`), partition bounds, and `Mode.TEST_ONLY` (CV1's 60s safe-mode boot confirmation governs commit/rollback). Retains MCUboot sign version `3.0.26` for 1-tap rollback to stock firmware. *(Firmware overlay, DFU controller, and gateway telemetry API are implemented; dedicated Android telemetry/OTA UI screens are in progress.)*

| GATT UUID | Role in Citta |
| :--- | :--- |
| `19B10001-E8F2-537E-4F6C-D104768A1214` | Live 16 kHz Opus audio streaming & codec negotiation (`19B10002`) |
| `30295781-4301-EABD-2904-2849ADFEAE43` | Gen-3 SD NAND ring catch-up & server-confirmed read-pointer ACK |
| `23BA7925-0000-1000-7450-346EAC492E92` | Physical button gestures (bookmark segment & immediate flush) |
| `CAB1AB96-2EA5-4F4D-BB56-874B72CFC984` | Haptic motor trigger (**Find Pendant** & tap confirmation) |
| `19B10041` / `19B10042` / `19B10043` | Tier-2 diagnostics, recovery/boot state & bootloader SHA-256 identity |
| `32403791-0000-1000-7450-BF445E5829A2` | `3.0.27-citta` overlay: LSM6DS3TR-C 6-axis IMU, pedometer, tap & temp |
| `19B10051` / `19B10052` | `3.0.27-citta` overlay: power-gated nRF7002 Wi-Fi 6 control & status |
| `00002A19` / `19B10013` / `19B10031–32` | Battery level, charging state & RTC time sync / drift read |

---

## 3-Tier Custody & Local Memory Pipeline

<p align="center">
  <img src="assets/readme/citta-architecture.png" alt="Citta 3-Tier Custody Architecture and Hardened Docker Pipeline" width="100%" />
</p>

1. **Tier 1 — Omi CV1 Pendant:** Streams 16 kHz Opus frames over BLE when in range and spools 444-byte records to onboard SD NAND while disconnected.
2. **Tier 2 — Android Companion Relay (`android_app/`):** Buffers SD batches in an app-private SQLite WAL spool (`CustodySpoolStore.kt`) across network drops, stores Bearer tokens in hardware-backed Android Keystore (`AES-256-GCM`), maintains background BLE via `CompanionDeviceService` + boot auto-resume + 12s/30s reconnect watchdogs, and fails over between LAN and Tailscale HTTPS (`*.ts.net` via direct Tailscale MagicDNS).
3. **Tier 3 — Hardened Gateway (`src/citta/`, `uid 10001`, `read_only: true`):**
   - **Audio & ASR:** Ephemeral in-memory Opus/WAV/PCM decode (zero raw audio saved to disk) -> `<= 18s` `Silero VAD` + quiet-pendant peak gain normalization -> local CPU ASR (`Parakeet-TDT-0.6B-v3`, `faster-whisper`, `IndicConformer-600M` RNNT with per-utterance code-switching) + offline `IndicTrans2-200M` INT8 translation.
   - **Speaker Gate & Grounded Extraction:** `CAM++` 192-dim voiceprint matching & online clustering quarantines background TV/podcast audio (`Listening`) from personal tasks; dual deterministic + local/BYOK LLM extraction enforces verbatim quote grounding (`>= 70%` token overlap), separates `Todos` from `Waiting-On` deliverables, filters casual chatter/broadcasts, learns from dismissed tasks via the deterministic claim verifier, and quarantines spoken prompt-injection payloads.
   - **Search, Export & Interoperability:** Embedded SQLite `FTS5` (with German umlaut folding) + `sqlite-vec` (`multilingual-e5-small` 384-dim ONNX) **4-way RRF** hybrid search with temporal validity, chronological timeline & quiet-gap buckets, grounded `/v1/ask` synthesis, speaker dossiers & atomic rename/merge API (`/v1/speakers*`), episode `PDF` / `Markdown` / `TXT` export (with Noto Unicode/Indic fonts), JSON/Markdown archive export, optional `Hindsight` / `Qdrant` / HMAC-SHA256 webhook sinks, and scope-restricted `/mcp` (5 tools).

---

## Android Companion

<p align="center">
  <img src="assets/readme/citta-app-themes.png" alt="Citta Android Companion across OLED Matte, Pale Blue, Gruvbox, and Paper Light themes" width="100%" />
</p>

Native Jetpack Compose companion (`dev.tinkeringdao.citta`, Android 12+):

- **5 Quiet 1dp Themes:** *OLED Matte*, *Pale Blue*, *Pale Green*, *Gruvbox*, and *Paper Light* with reduced-motion-aware vector mark.
- **5 Workspace Tabs:** `Mind` (BLE status, Find Pendant, Ask Citta, timeline + quiet-gap activity chart, recent episodes with `PDF`/`MD`/`TXT` Android Share Sheet), `Tasks` (Todos & Waiting-On with quote attribution), `Explore` (zero-persistence Feature Sandbox runnable offline before pairing), `Models` (on-demand SHA-256-verified model downloads, BYOK OpenAI-compatible/Ollama LLM config, external memory backend toggles), and `Settings` (themes, setup wizard, `citta://pair` deep-link/URI pairing, Markdown export preview, and in-app GitHub Releases APK update checks).
- **Gateway API-Only Capabilities (not yet in Android UI):** Voiceprint enrollment (`POST /v1/voiceprint/enroll`), speaker dossiers & rename (`/v1/speakers*`), 24h telemetry ledger (`GET/POST /v1/ble/telemetry`), and BLE MCUmgr OTA flashing (`OmiFirmwareDfuController`).

---

## Quick Start & Verification

```bash
# 1. Start the self-hosted gateway and print the one-time 256-bit pairing secret / QR
./scripts/bootstrap-env.sh
docker compose up -d
docker compose logs citta-gateway | grep -A 35 "PAIRING QR"

# 2. Build and install the Android companion APK (or grab a signed release APK from GitHub Releases)
cd android_app && ./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

```bash
# Run Python backend + security tests, golden evals, CI scorecard, linter, OPSEC, and Kotlin tests
uv sync --extra dev
uv run pytest -v && ./scripts/run_evals.sh && uv run python scripts/run_ci_scorecard.py && uv run ruff check src tests scripts evals && python3 scripts/check_opsec.py
./scripts/run_evals.sh --live   # Optional: benchmark local Ollama / llama.cpp weights via telemetry-disabled Promptfoo
cd android_app && ./gradlew testDebugUnitTest
```

---

## Security & Hardware Boundaries

- **Auth, Egress & Prompt-Injection Hardening ([`tests/test_security.py`](tests/test_security.py), [`evals/`](evals/)):** One-time 256-bit pairing secret exchanges for Argon2id-hashed scoped Bearer tokens (`admin`, `device`, `mcp`); Swagger/OpenAPI is disabled by default; outbound HTTP uses DNS-pinned per-hop IP validation (`safe_egress_request`) blocking RFC 1918, loopback, link-local, and cloud metadata (`169.254.0.0/16`) rebinding; model downloads enforce 64-char `SHA-256` digests fail-closed; spoken indirect prompt-injection directives are quarantined across extraction and `/mcp` (`untrusted_spoken_data` boundary); and `citta-gateway` / `citta-llm` run without `docker.sock` (`cap_drop: [ALL]`, `no-new-privileges: true`).
- **Operational Constraints:** CPU-only local LLM extraction (`gemma-4-e2b-q4` / `qwen3-4b-q4`) requires `>= 6 GB` RAM (`>= 2 GB` with `gemma-3-1b-q4` or BYOK OpenAI-compatible endpoint), and Gen-3 SD catch-up throughput is bounded by BLE GATT MTU (`~18–25 KB/s`).

---

## Documentation & Attribution

- [`docs/MODELS_AND_PROFILES.md`](docs/MODELS_AND_PROFILES.md) — Curated SHA-256 model catalog, Compose profiles (`tailscale`, `hindsight`, `qdrant`, `ollama`, GPU), and `/mcp` client config.
- [`docs/PERSONAL_OVERLAY.md`](docs/PERSONAL_OVERLAY.md) — Attaching existing LAN/NAS services via gitignored `.env` and `docker-compose.override.yml`.
- [`CITATION.cff`](CITATION.cff) · [`NOTICE`](NOTICE) · [`LICENSE`](LICENSE) (`Apache-2.0`) · [`LEGAL.md`](LEGAL.md) · [`SECURITY.md`](https://github.com/TinkeringDao/.github/blob/main/SECURITY.md)
- Clean-room BLE GATT, SD ring custody, and optional firmware overlay for **Omi CV1** open-source hardware by **[Based Hardware](https://omi.me)** ([`BasedHardware/omi`](https://github.com/BasedHardware/omi), MIT). Independent non-commercial open-source project by **[TinkeringDao Labs](https://tinkeringdao.dev)**; not affiliated with Based Hardware.
