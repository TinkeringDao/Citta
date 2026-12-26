<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/citta-lockup-horizontal-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/citta-lockup-horizontal.svg" />
    <img src="assets/brand/citta-lockup-horizontal-dark.svg" alt="Citta — never forget your mind" width="340" />
  </picture>
</p>

<p align="center">
  <strong>Self-hosted, zero-cloud alternative to Omi AI for Omi CV1 (<code>BLE</code> + <code>SD</code>) pendants.</strong><br />
  Local multilingual ASR &amp; speaker gating, embedded hybrid search, 24h pendant telemetry, optional custom CV1 firmware, active API defense, and an Android companion — $0/month, Apache-2.0.
</p>

<p align="center">
  <a href="https://github.com/TinkeringDao/Citta/releases"><img alt="Release" src="https://img.shields.io/github/v/release/TinkeringDao/Citta?color=0E7C7B&label=Release" /></a>
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml/badge.svg" /></a>
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml"><img alt="Security" src="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml/badge.svg" /></a>
  <a href="https://doi.org/10.5281/zenodo.25066925"><img alt="Zenodo DOI" src="https://zenodo.org/badge/DOI/10.5281/zenodo.25066925.svg" /></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache_2.0-D71921.svg" /></a>
  <a href="https://github.com/BasedHardware/omi"><img alt="Hardware: Omi CV1" src="https://img.shields.io/badge/Hardware-Omi_CV1_BLE_%2B_SD-14181C.svg" /></a>
</p>

<p align="center">
  <a href="#why-citta">Philosophy</a> &nbsp;·&nbsp;
  <a href="#citta-vs-official-omi">Citta vs. Omi</a> &nbsp;·&nbsp;
  <a href="#features-at-a-glance">Features</a> &nbsp;·&nbsp;
  <a href="#omi-cv1-hardware--custom-firmware">Hardware &amp; Firmware</a> &nbsp;·&nbsp;
  <a href="#3-tier-custody--local-memory-pipeline">Pipeline</a> &nbsp;·&nbsp;
  <a href="#android-companion">Android</a> &nbsp;·&nbsp;
  <a href="#defense-in-depth-security">Security</a> &nbsp;·&nbsp;
  <a href="#frequently-asked-questions">FAQ</a> &nbsp;·&nbsp;
  <a href="#quick-start">Quick Start</a>
</p>

---

## Why Citta

*Citta* (चित्त) means mind-heart — awareness, attention, and the quiet vessel that holds what we notice and intend.

Every human moves through a veil of amnesia at different gradients: the small promises made in passing, a clear thought that fades before you reach a desk, the words of someone you care for, and the deeper forgetting that arrives with fatigue, stress, or age. Citta is an effort to collaborate with technology to bridge that veil — quietly, locally, and without taking custody of your life — so that remembrance is honored.

That work begins with gratitude. **[Based Hardware](https://omi.me)** built something genuinely rare in the **Omi CV1**: a 25.5 mm machined-aluminum wearable with dual PDM microphones, onboard SD NAND, an nRF5340, IMU, and Wi-Fi 6 — and chose to open its hardware and firmware under the MIT license ([`BasedHardware/omi`](https://github.com/BasedHardware/omi)). Citta exists in conversation with that craft. It offers an independent, self-hosted software path for owners who want to pair Omi's hardware with fully local memory, zero cloud dependency, and direct stewardship of the silicon they wear.

---

## Citta vs. Official Omi

Based Hardware's official **Omi AI** app provides a managed cloud ecosystem across iOS, macOS, and third-party wearables. Citta is an independent, Apache-2.0 self-hosted alternative for **Omi Consumer Version 1 (CV1)** owners who prefer local ownership, zero subscription caps, hardened self-hosting, and direct hardware access.

| Dimension | Citta (Self-Hosted) | Official Omi App & Cloud |
| :--- | :--- | :--- |
| **Pricing & Quotas** | **\$0 / month** · Apache-2.0<br />No accounts, no minute limits, no query caps, no fair-use throttling. | **Free** (300 cloud min, 30 queries/mo) · **Pro \$29.99/mo** (\$269.91/yr)<br />1,000 queries/mo cap + rolling Fair Use (`4h/24h`, `16h/3d`, `20h/7d`). |
| **Self-Hosting & Client Lock-In** | **Single `docker compose up -d`**<br />Zero external SaaS; Android companion pairs directly to your LAN or Tailscale HTTPS node. | **Production self-hosting unsupported**<br />Requires 10+ cloud services (Firebase/GCS/Pinecone/Typesense/STT/LLM); release mobile builds strip custom URLs and pin `api.omi.me`. |
| **Data Custody & Audio** | **Local SQLite WAL · zero raw audio archived**<br />Audio decodes ephemerally in memory; optional BYOK LLM stays under your egress guard. | **Google Cloud + third-party STT/LLM APIs**<br />Default *Standard Protection* stores plaintext in Firestore; opt-in *Enhanced* uses a server-held key (not E2EE). BYOK & Custom STT still send summaries/offline syncs through Omi servers. |
| **Speech Recognition (ASR)** | **100% local CPU ASR (live BLE + offline SD)**<br />`Parakeet-TDT-0.6B-v3` (25 EU), `faster-whisper` (99), `IndicConformer-600M` (22 Indian, code-switching) + offline `IndicTrans2-200M`. | **Cloud Modulate Velma-2 / Soniox / Parakeet**<br />Mobile on-device Apple Speech / Whisper covers live audio only; offline pendant recordings always upload to Omi Cloud. |
| **Speaker & Hygiene Gate** | **Local `CAM++` voiceprint + claim verifier**<br />Quarantines TV/podcast audio (`Listening`), enforces `>= 70%` quote grounding, learns from dismissed tasks, blocks spoken prompt injection. | **Cloud diarization + voice teaching**<br />`pyannote`/`nemotron` diarization and People profiles (requires cloud audio retention); general LLM summaries and tasks. |
| **BLE & Offline SD Custody** | **3-tier crash-safe pure-Kotlin client**<br />SD NAND -> Android SQLite WAL -> gateway idempotent dedup; advances `read_seq` only after ACK; `+36` hole rescue, 12s/30s watchdogs, VPN-bound MagicDNS. | **BLE stream + CV1 SD ring sync (`FW 3.0.20+`)**<br />Uploads offline pendant recordings directly to Omi Cloud. |
| **CV1 Hardware & Silicon** | **24h telemetry + optional `3.0.27-citta` firmware**<br />Tier-2 diagnostics (`19B10041–43`), overnight sleep rollup, dormant `LSM6DS3TR-C` IMU & `0 uA` idle `nRF7002` Wi-Fi 6 scan, `Mode.CONFIRM_ONLY` MCUmgr DFU + 1-tap `3.0.26` rollback. | **Stock CV1 firmware**<br />`LSM6DS3TR-C` IMU dormant (System OFF RTC only); `nRF7002` Wi-Fi 6 disabled. App exposes LED dimming, mic gain, button config, Find Device, and stock OTA. |
| **Search & Memory** | **Embedded `FTS5` + `sqlite-vec` 4-way RRF**<br />German umlaut folding, `multilingual-e5-small` (384-dim), timeline + quiet-gap buckets, grounded `/v1/ask`, optional `Hindsight` / `Qdrant`. | **Pinecone + Typesense + Brain Map**<br />Visual knowledge graph and multi-turn LangGraph Ask Omi chat (22+ tools, Telegram/iMessage channels). |
| **Active Defense & Privacy** | **Zero-drawback hardening (GrapheneOS-friendly)**<br />Argon2id scoped tokens, DNS-pinned SSRF guard, pure-ASGI deception lures & `citta_honey_*` traps, non-destructive anti-Frida shield, opt-in TLS SPKI pinning. | **Managed SaaS security model**<br />Firebase Auth, TLS in transit, AES-256 at rest on GCP, SOC 2 / HIPAA / GDPR compliance; no self-hosted network perimeter controls. |
| **MCP, Webhooks & Export** | **Self-hosted `/mcp` + HMAC webhooks + PDF/MD/TXT**<br />5 `mcp`-scoped tools (`untrusted_spoken_data` boundary), REST API, Android Share Sheet exports, archive JSON/MD, direct SQLite file ownership. | **Hosted `api.omi.me/v1/mcp` + 580+ App Store**<br />27 hosted MCP tools, native Apple Health/Reminders, Google Calendar, Todoist/Asana/ClickUp, Twilio phone calls, JSON export, `omi-cli`. |
| **Clients & Hardware Scope** | **Android 12+ & self-hosted Linux/Docker**<br />Targets **Omi CV1 (`FW >= 3.0.20`)** + HTTP audio ingest; REST & `/mcp` APIs are platform-agnostic. | **iOS, Android, Watch, macOS, Web (+ pre-release Win/Linux)**<br />Supports CV1, Omi Glass, Apple Watch, Limitless, Bee, PLAUD, Fieldy, Friend, Ray-Ban Meta; macOS includes meeting capture & screen Rewind/OCR. |

> [!NOTE]
> **When Official Omi is a better fit:** Choose the official app if you need an **iOS / Apple Watch / macOS Rewind / Web** client, use **third-party wearables** (Limitless, Bee, PLAUD, Ray-Ban Meta, Omi Glass), or want a **managed 580+ app marketplace**, Twilio phone-call recording, cloud audio playback, and native Calendar/Reminders sync without wiring `/mcp` or webhooks yourself.

<sub>Official Omi details reflect [`BasedHardware/omi`](https://github.com/BasedHardware/omi) source, documentation, and plan catalog as of December 2026; upstream pricing and limits may change.</sub>

---

## Features at a Glance

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>Capture &amp; 3-Tier Custody</strong>
      <ul>
        <li>Clean-room pure-Kotlin BLE &amp; Gen-3 SD ring client (zero native <code>.so</code> blobs)</li>
        <li>SD NAND -&gt; Android SQLite WAL spool -&gt; gateway idempotent dedup by <code>(ring_id, start_seq, end_seq)</code></li>
        <li>Non-destructive <code>+36</code> SD sector hole rescue (never advances <code>read_seq</code> until healthy audio spools)</li>
        <li><code>FW &gt;= 3.0.20</code> safety gate, 12s/30s BLE reconnect watchdogs &amp; VPN-bound Quad100 Tailscale MagicDNS</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <strong>Local Multilingual ASR &amp; Speaker Gate</strong>
      <ul>
        <li>Ephemeral in-memory Opus/WAV/PCM decode — raw audio is never saved to disk</li>
        <li><code>&lt;= 18s</code> Silero VAD + quiet-pendant peak gain normalization before ONNX inference</li>
        <li><code>Parakeet-TDT-0.6B-v3</code> (25 EU), <code>faster-whisper</code> (99), <code>IndicConformer-600M</code> (22 Indian, per-utterance code-switching) &amp; offline <code>IndicTrans2-200M</code></li>
        <li><code>CAM++</code> 192-dim voiceprint gate quarantines background TV/podcast audio (<code>Listening</code>)</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Hybrid Memory, Tasks &amp; Exports</strong>
      <ul>
        <li>Embedded SQLite <code>FTS5</code> (with German umlaut folding) + <code>sqlite-vec</code> (<code>multilingual-e5-small</code> 384-dim) 4-way RRF</li>
        <li>Chronological memory timeline with quiet-gap buckets &amp; single-turn grounded <code>/v1/ask</code> recall</li>
        <li>Separate <code>Todos</code> &amp; <code>Waiting-On</code> with <code>&gt;= 70%</code> quote grounding, deterministic claim verifier &amp; dismissed-task feedback learning</li>
        <li>Episode <code>PDF</code> (Unicode/Indic fonts), <code>Markdown</code> &amp; <code>TXT</code> export with Android Share Sheet + JSON/MD archive export</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <strong>CV1 Telemetry &amp; <code>3.0.27-citta</code> Firmware</strong>
      <ul>
        <li>24h <code>TelemetryLedger</code> (<code>/v1/ble/telemetry</code>): Tier-2 diagnostics, bootloader SHA-256, RTC drift &amp; exact overnight acoustic-sleep rollup</li>
        <li>Optional Zephyr overlay unlocking dormant <code>ST LSM6DS3TR-C</code> 6-axis IMU (26 Hz accel, pedometer, tap, temp, worn state)</li>
        <li>Power-gated <code>Nordic nRF7002</code> Wi-Fi 6 scan (<code>0 uA</code> idle, clean System OFF power-down hook)</li>
        <li>App-only BLE MCUmgr DFU (<code>Mode.CONFIRM_ONLY</code>, <code>slot1</code> cleanup, battery/dock gate, 1-tap rollback to stock <code>3.0.26</code>)</li>
      </ul>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>Defense-in-Depth &amp; Active Security</strong>
      <ul>
        <li>Zero-account 256-bit pairing -&gt; Argon2id scoped tokens (<code>admin</code>, <code>device</code>, <code>mcp</code>); <code>422</code> schema scrubbing; <code>/mcp</code> <code>60 req/min</code> burst guard</li>
        <li>Pure-ASGI <code>DeceptionMiddleware</code> (<code>0.0 ms</code> valid-token bypass), decoy scanner lures, <code>citta_honey_*</code> HTTP/WS <code>418</code> trap &amp; bounded 16-slot tarpit</li>
        <li>DNS-pinned per-hop SSRF guard, fail-closed <code>SHA-256</code> model pinning &amp; spoken prompt-injection quarantine</li>
        <li>Non-destructive Android anti-Frida/ptrace token shield (zero root/Play checks — GrapheneOS/LineageOS safe), opt-in TLS SPKI pinning &amp; R8 release builds</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <strong>Interoperability &amp; Android Companion</strong>
      <ul>
        <li>Authenticated <code>/mcp</code> server (5 tools, <code>untrusted_spoken_data</code> envelope) for external AI assistants</li>
        <li>Pluggable <code>Hindsight</code>, <code>Qdrant</code> &amp; HMAC-SHA256 webhook sinks; local <code>llama.cpp</code>, Ollama, or OpenAI-compatible BYOK</li>
        <li>Jetpack Compose Android 12+ app with 5 quiet 1dp themes, 5 tabs, 5-step setup wizard &amp; offline Feature Explorer</li>
        <li>On-demand SHA-256 model downloads, speaker dossiers API (<code>/v1/speakers*</code>) &amp; in-app GitHub Releases APK update checker</li>
      </ul>
    </td>
  </tr>
</table>

---

## Omi CV1 Hardware & Custom Firmware

<p align="center">
  <img src="assets/readme/citta-omi-anatomy.jpg" alt="Omi CV1 Wearable Pendant, Magnetic Charger, and Self-Hosted Citta Node" width="100%" />
</p>

Citta targets **Omi Consumer Version 1 (CV1, nRF5340-CLAA)** — the MIT-licensed 25.5 mm wearable pendant by **[Based Hardware](https://omi.me)** ([`BasedHardware/omi`](https://github.com/BasedHardware/omi)).

- **3-Tier SD Ring Custody & Hole Rescue ([`OmiProtocolCore.kt`](android_app/app/src/main/java/dev/tinkeringdao/citta/proto/OmiProtocolCore.kt), [`OmiRelayService.kt`](android_app/app/src/main/java/dev/tinkeringdao/citta/ble/OmiRelayService.kt)):** Drains 200-record batches from the 512 MB SD NAND ring into an app-private Android SQLite WAL spool (`CustodySpoolStore.kt`) before advancing `read_seq`, guarded by a `FW >= 3.0.20` semver gate. If unread storage hits torn sectors (`status=9`), Citta probes forward in `+36`-record increments without advancing `read_seq` until valid audio is recovered and spooled.
- **24-Hour Telemetry Ledger ([`src/citta/telemetry.py`](src/citta/telemetry.py), `GET/POST /v1/ble/telemetry`):** Persists time-series samples and lifecycle events across Tier-2 diagnostics (`19B10041`), 96-byte boot/recovery snapshots (`19B10042`), 44-byte bootloader SHA-256 identity (`19B10043`), RTC drift, and disjoint-interval overnight (`22:00–08:00`) acoustic-sleep (`T5838` AAD) overlap rollups.
- **Optional `3.0.27-citta` Overlay & Safe BLE OTA ([`firmware/citta_cv1_v3_0_27/`](firmware/citta_cv1_v3_0_27/), [`OmiFirmwareDfuController.kt`](android_app/app/src/main/java/dev/tinkeringdao/citta/ble/OmiFirmwareDfuController.kt)):** Idempotent Zephyr overlay on Based Hardware `v3.0.26` activating the dormant **ST LSM6DS3TR-C** 6-axis IMU (26 Hz low-power accel ~24 uA, adaptive 2s/30s cadence, hardware pedometer, tap counter, die temp, `on_desk`/`worn`/`walking`/`charging` state) and power-gated **Nordic nRF7002** Wi-Fi 6 scan (`CONFIG_NRF_WIFI_IF_AUTO_START=n`, `0 uA` idle, clean `citta_wifi_power_down()` hook on System OFF) inside the fixed `941,568 B` (`0xE5E00`) app partition without modifying `main.c`, `pm_static.yml`, or MCUboot. `OmiFirmwareDfuController` validates ZIP SHA-256, `manifest.json` (`image_index == 0`), MCUboot magic (`0x96F3B83D`), partition bounds, and battery/dock safety (`>= 30%` on battery or docked), flashes via `Mode.CONFIRM_ONLY` (matching CV1's overwrite-only MCUboot) with `eraseSecondarySlot1()` cleanup, and retains MCUboot sign version `3.0.26` for 1-tap stock rollback.

| GATT UUID | Layer | Role in Citta |
| :--- | :--- | :--- |
| `19B10001-E8F2-537E-4F6C-D104768A1214` | Stock CV1 | Live 16 kHz Opus audio streaming & codec negotiation (`19B10002`) |
| `30295781-4301-EABD-2904-2849ADFEAE43` | Stock CV1 | Gen-3 SD NAND ring catch-up, hole rescue & server-confirmed read-pointer ACK |
| `23BA7925-0000-1000-7450-346EAC492E92` | Stock CV1 | Physical button gestures (bookmark segment & immediate flush) |
| `CAB1AB96-2EA5-4F4D-BB56-874B72CFC984` | Stock CV1 | Haptic motor trigger (**Find Pendant** & tap confirmation) |
| `19B10041` / `19B10042` / `19B10043` | Stock CV1 | Tier-2 diagnostics, recovery/boot state & bootloader SHA-256 identity |
| `00002A19` / `19B10013` / `19B10031–32` | Stock CV1 | Battery level, charging state & RTC time sync / drift measurement |
| `32403791-0000-1000-7450-BF445E5829A2` | `3.0.27-citta` | ST LSM6DS3TR-C 6-axis IMU, hardware pedometer, tap counter & die temperature |
| `19B10051` / `19B10052` | `3.0.27-citta` | Power-gated Nordic nRF7002 Wi-Fi 6 control & 2.4/5 GHz scan status (`0 uA` idle) |

---

## 3-Tier Custody & Local Memory Pipeline

<p align="center">
  <img src="assets/readme/citta-architecture.png" alt="Citta 3-Tier Custody Architecture and Hardened Docker Pipeline" width="100%" />
</p>

| Tier | Component | Durability & Processing Guarantees |
| :--- | :--- | :--- |
| **Tier 1** | **Omi CV1 Pendant** | Streams 16 kHz Opus over BLE when connected; spools 444-byte records continuously into 512 MB onboard SD NAND while out of range. |
| **Tier 2** | **Android Relay** (`android_app/`) | Buffers SD batches in app-private SQLite WAL (`CustodySpoolStore.kt`) across network drops; stores tokens in Keystore (`AES-256-GCM`); maintains background BLE via `CompanionDeviceService` + boot auto-resume + 12s/30s watchdogs; fails over between LAN and Tailscale HTTPS (`*.ts.net` via VPN-bound Quad100 MagicDNS). |
| **Tier 3** | **Hardened Gateway** (`src/citta/`) | Ephemeral in-memory decode (zero raw audio on disk) -> `<= 18s` `Silero VAD` + peak gain normalization -> local CPU ASR (`Parakeet-TDT-0.6B-v3`, `faster-whisper`, `IndicConformer-600M` RNNT + `IndicTrans2-200M`) -> `CAM++` voiceprint & media quarantine -> quote-grounded extraction + claim verifier + feedback learning -> SQLite `FTS5` (umlaut folding) + `sqlite-vec` 4-way RRF, PDF/MD/TXT export, optional `Hindsight`/`Qdrant`/HMAC webhooks, and scoped `/mcp`. |

---

## Android Companion

<p align="center">
  <img src="assets/readme/citta-app-themes.png" alt="Citta Android Companion across OLED Matte, Pale Blue, Gruvbox, and Paper Light themes" width="100%" />
</p>

Native Jetpack Compose Android app (`dev.tinkeringdao.citta`, Android 12+, R8-minified signed release APKs) available in **two signed release builds** with **5 quiet 1dp themes** (*OLED Matte · Pale Blue · Pale Green · Gruvbox · Paper Light*) and a reduced-motion-aware vector mark:

- **`citta-v1.5.1-standalone-arm64.apk` (Standalone Phone Mode — zero PC, zero Docker, airplane-mode capable):** Guided phone-first onboarding with automatic RAM/storage model recommendations, `sherpa-onnx` (`Silero VAD` + `Parakeet-TDT-0.6B-v3` / `IndicConformer`) and `llama.cpp` (`Gemma 3 1B` / `Gemma 4 E2B` with JSON-schema grammar) on-device, WAL SQLite FTS5 storage, claim verification, spoken prompt-injection quarantine, dismissed-todo suppression, and 100% offline `PDF`/`Markdown`/`TXT` episode exports.
- **`citta-v1.5.1.apk` (Thin Companion — ~3.6 MB pure Kotlin, zero native AI `.so` blobs):** Connects over LAN or Tailscale HTTPS to your self-hosted Docker Citta Node while keeping the same 3-tier Omi CV1 BLE + SD ring custody and offline Explorer.

| Tab | Shipped Android UI Capabilities |
| :--- | :--- |
| **Mind** | Live Omi BLE status, Find Pendant haptic trigger, grounded `/v1/ask` recall, chronological timeline with quiet-gap activity chart, and recent episodes with `PDF` / `Markdown` / `TXT` Android Share Sheet. |
| **Tasks** | Dedicated `Todos` and `Waiting-On` views with verbatim quote attribution and completion state. |
| **Explore** | Zero-persistence Interactive Feature Sandbox — test protocol parsing, extraction, and recall offline before pairing. |
| **Models** | On-demand `SHA-256`-verified model downloads, hardware presets, BYOK OpenAI-compatible/Ollama LLM settings, and `Hindsight` / `Qdrant` / webhook toggles. |
| **Settings** | Live theme switcher, 5-step onboarding wizard, `citta://pair` deep-link/URI pairing (with opt-in `pin=sha256/...` SPKI pin), Markdown export preview, and GitHub Releases APK update checker. |

> **Gateway API-only today (Android UI panels in progress):** Voiceprint enrollment (`POST /v1/voiceprint/enroll`), speaker dossiers & atomic rename (`/v1/speakers*`), 24h telemetry ledger (`GET/POST /v1/ble/telemetry`), decoy telemetry (`GET /v1/security/decoys`), and BLE MCUmgr OTA flashing (`OmiFirmwareDfuController`).

---

## Defense-in-Depth Security

| Layer | Controls & Guarantees |
| :--- | :--- |
| **Auth, Pairing & Schema Scrubbing** | One-time 256-bit pairing secret (15-min TTL, 5-attempt lockout) exchanges for Argon2id-hashed scoped Bearer tokens (`admin`, `device`, `mcp`). Default-deny across HTTP, WebSocket, and `/mcp`; Swagger/OpenAPI disabled by default; unauthenticated malformed requests receive flat `401`/generic `422` without Pydantic schema leakage. |
| **Active ASGI Deception & Burst Guards** | Stateless pure-ASGI [`DeceptionMiddleware`](src/citta/security/deception.py) (`0.0 ms` valid-token/WS overhead) intercepts scanner lures (`/.env`, `/.git/config`, `/admin`, `/graphql`, `/actuator/env`, `/v1/vault/master-dump`) with immutable decoys embedding `citta_honey_*` honey tokens, traps any HTTP or WebSocket replay with `HTTP 418` before Argon2id/SQLite, caps async tarpits at 16 concurrent sleeps, logs hits to `GET /v1/security/decoys`, and rate-limits `/mcp` to `60 req/min` per token. |
| **Egress, Supply Chain & Containers** | Outbound HTTP uses DNS-pinned per-hop IP validation (`safe_egress_request`) blocking RFC 1918, loopback, link-local, and cloud metadata (`169.254.0.0/16`) rebinding; model downloads enforce immutable commit URLs and 64-char `SHA-256` digests fail-closed; `citta-gateway` and `citta-llm` run as `uid 10001`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges: true`, zero `docker.sock`. |
| **Spoken Injection Quarantine** | Untrusted transcript framing, deterministic prompt-injection filtering, `/mcp` write rejection (`-32602`), and `"untrusted_spoken_data": true` read envelopes prevent ambient speech from hijacking tasks or external MCP agents ([`evals/`](evals/)). |
| **Android Integrity & Transport** | Keystore `AES-256-GCM` token storage; VPN-bound Quad100 MagicDNS (`TRANSPORT_VPN` + `bindSocket` + RFC 1035 validation); opt-in `citta://pair` TLS SPKI pinning (`CITTA_TLS_SPKI_PIN`); non-destructive `/proc/self/{maps,status}` anti-Frida/ptrace token shield with zero root, bootloader, or Play Integrity checks (fully compatible with `GrapheneOS`, `CalyxOS`, and `LineageOS`); R8 minification & release `Log.v`/`Log.d` stripping. |

**Operational constraints:** CPU-only local LLM extraction (`gemma-4-e2b-q4` / `qwen3-4b-q4`) requires `>= 6 GB` RAM (`>= 2 GB` with `gemma-3-1b-q4` or a BYOK OpenAI-compatible endpoint). Gen-3 SD catch-up throughput is bounded by BLE GATT MTU (`~18–25 KB/s`).

---

## Frequently Asked Questions

### Can I use an Omi AI pendant without a monthly subscription?
Yes. Citta is Apache-2.0 open source and costs **\$0/month** with no account, no cloud transcription minute cap, no Ask-query cap, and no fair-use throttling. Official Omi caps its free tier at 300 cloud minutes and 30 queries per month and charges \$29.99/month (\$269.91/year) for Omi Pro.

### How do I self-host Omi without Firebase, Pinecone, or cloud lock-in?
Run `docker compose up -d` on any Linux host, mini-PC, or NAS and pair the Citta Android companion via a one-time 256-bit secret over LAN or Tailscale HTTPS. Unlike the official Omi backend (which requires 10+ cloud services and compiles custom server URLs out of App Store/Play Store release builds), Citta runs locally in two hardened containers backed by a single SQLite file.

### Does Citta store raw audio or send transcripts to Omi Cloud?
No. Citta decodes Opus/WAV/PCM frames ephemerally in memory and never writes raw audio archives to disk, and zero bytes are sent to Omi Cloud. Both live BLE streaming and offline SD NAND catch-up transcribe locally on CPU via `Parakeet-TDT-0.6B-v3`, `faster-whisper`, or `IndicConformer-600M`.

### Can Citta unlock the dormant IMU and Wi-Fi 6 chip on Omi CV1?
Yes. Stock Omi CV1 firmware leaves the onboard `ST LSM6DS3TR-C` 6-axis IMU dormant (except System OFF RTC) and disables the soldered `Nordic nRF7002` Wi-Fi 6 radio. Citta's optional [`3.0.27-citta`](firmware/citta_cv1_v3_0_27/) Zephyr overlay activates the IMU (26 Hz accel, pedometer, tap, die temperature, worn/desk state) and power-gated Wi-Fi 6 scan (`0 uA` idle) inside the fixed 941 KB app slot, with 1-tap BLE MCUmgr rollback to official `3.0.26`.

### Does Citta work with GrapheneOS, LineageOS, or external AI assistants via MCP?
Yes. Android runtime integrity checks strictly for active instrumentation (`Frida`/`ptrace`) with zero root, bootloader, or Google Play Integrity checks, so `GrapheneOS`, `CalyxOS`, and `LineageOS` work out of the box. External assistants (Claude, Cursor, OpenClaw) connect directly to your node's authenticated `/mcp` endpoint using `mcp`-scoped Bearer tokens.

### Does Citta support iOS, macOS desktop, or third-party wearables?
Not currently. Citta targets **Omi CV1 (`FW >= 3.0.20`)** with an Android 12+ companion and a self-hosted Linux/Docker node (though the REST and `/mcp` APIs are platform-agnostic). If you need iOS, Apple Watch, macOS screen Rewind, or Limitless/Bee/PLAUD/Ray-Ban Meta connectors, the official Omi app is a better fit.

---

## Quick Start

```bash
# 1. Start the self-hosted gateway and print the one-time 256-bit pairing URI / QR
./scripts/bootstrap-env.sh
docker compose up -d
docker compose logs citta-gateway | grep -A 35 "PAIRING QR"

# 2. Install a signed release APK from GitHub Releases:
#    - Phone-only (zero server): citta-v1.5.1-standalone-arm64.apk
#    - Self-hosted Docker companion (~3.6 MB): citta-v1.5.1.apk
#    Or build from source:
./scripts/fetch_standalone_native_deps.sh
cd android_app && ./gradlew assembleCompanionDebug assembleStandaloneDebug
adb install -r app/build/outputs/apk/standalone/debug/app-standalone-debug.apk
```

<details>
<summary><strong>Run Tests, Security Suite, Golden Evals &amp; OPSEC Checks</strong></summary>

```bash
# Python unit + security + deception tests, 36-case golden evals, RRF benchmark, CI scorecard, lint & OPSEC
uv sync --extra dev
uv run pytest -v && ./scripts/run_evals.sh && uv run python scripts/run_ci_scorecard.py && uv run ruff check src tests scripts evals && python3 scripts/check_opsec.py

# Optional: benchmark local Ollama / llama.cpp weights via telemetry-disabled Promptfoo
./scripts/run_evals.sh --live

# Android Kotlin unit + Robolectric E2E tests (companion + standalone + llama.cpp)
cd android_app && ./gradlew :lib-llama-android:testDebugUnitTest testCompanionDebugUnitTest testStandaloneDebugUnitTest
```

</details>

---

## Documentation & Attribution

- **[Citta Overview & Omi AI Comparison](https://tinkeringdao.dev/citta/)** · **[Engineering Writeup](https://tinkeringdao.dev/log/citta-wearable-memory-deterministic-gates/)** · **[Interactive 3D Architecture Explorer](https://tinkeringdao.dev/interactive/citta-architecture.html)**
- [`docs/MODELS_AND_PROFILES.md`](docs/MODELS_AND_PROFILES.md) — Curated SHA-256 model catalog, Compose profiles (`tailscale`, `hindsight`, `qdrant`, `ollama`, GPU), and `/mcp` client config.
- [`docs/PERSONAL_OVERLAY.md`](docs/PERSONAL_OVERLAY.md) — Attaching existing LAN/NAS services via gitignored `.env` and `docker-compose.override.yml`.
- [`CITATION.cff`](CITATION.cff) · [`NOTICE`](NOTICE) · [`LICENSE`](LICENSE) (`Apache-2.0`) · [`LEGAL.md`](LEGAL.md) · [`SECURITY.md`](https://github.com/TinkeringDao/.github/blob/main/SECURITY.md)
- Clean-room BLE GATT, SD ring custody, and optional firmware overlay for **Omi CV1** open-source hardware by **[Based Hardware](https://omi.me)** ([`BasedHardware/omi`](https://github.com/BasedHardware/omi), MIT). Independent non-commercial open-source project by **[TinkeringDao Labs](https://tinkeringdao.dev)**; not affiliated with Based Hardware.
