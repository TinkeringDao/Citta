<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/citta-lockup-horizontal-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="assets/brand/citta-lockup-horizontal.svg" />
    <img src="assets/brand/citta-lockup-horizontal-dark.svg" alt="Citta — never forget your mind" width="360" />
  </picture>
</p>

<p align="center">
  <strong>Self-hosted wearable memory system for Omi CV1 (<code>BLE</code> + <code>SD</code>) hardware.</strong><br />
  Pure-Kotlin BLE/SD custody, local multilingual ASR &amp; speaker gating, quote-grounded action items, embedded <code>SQLite FTS5 + sqlite-vec</code> hybrid search, and a 5-theme Android companion.
</p>

<p align="center">
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/TinkeringDao/Citta/actions/workflows/ci.yml/badge.svg" /></a>
  <a href="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml"><img alt="Security" src="https://github.com/TinkeringDao/Citta/actions/workflows/security.yml/badge.svg" /></a>
  <a href="https://doi.org/10.5281/zenodo.25066925"><img alt="Zenodo DOI" src="https://zenodo.org/badge/DOI/10.5281/zenodo.25066925.svg" /></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache_2.0-C92A2A.svg" /></a>
  <a href="https://github.com/BasedHardware/omi"><img alt="Hardware: Omi CV1" src="https://img.shields.io/badge/Hardware-Omi_CV1_BLE_%2B_SD-14181C.svg" /></a>
</p>

---

## Omi CV1 Hardware Target

<p align="center">
  <img src="assets/readme/citta-omi-anatomy.jpg" alt="Omi CV1 Wearable Pendant, Magnetic Charger, and Self-Hosted Citta Node" width="100%" />
</p>

Citta targets **Omi Consumer Version 1 (CV1)** — the MIT-licensed 25.5 mm wearable pendant by **[Based Hardware](https://omi.me)** ([`BasedHardware/omi`](https://github.com/BasedHardware/omi)):

- **Pure-Kotlin GATT & SD Ring Custody (`OmiProtocolCore.kt`):** Clean-room BLE client with zero precompiled native `.so` blobs. When away from the phone, Omi CV1 records into its 512 MB SD NAND ring buffer; on reconnect, Citta drains unread segments over `30295781`, deduplicates idempotently in SQLite, and advances the pendant read pointer only after durable gateway ACK.

| GATT Service | Role in Citta |
| :--- | :--- |
| `19B10001-E8F2-537E-4F6C-D104768A1214` | Live 16 kHz Opus audio streaming & codec negotiation |
| `30295781-43D1-4834-A463-74E6146E7580` | Gen-3 SD NAND ring catch-up & server-confirmed read-pointer ACK |
| `CAB1AB96-2E92-45C2-9D48-C1B4E8A31B92` | Haptic motor trigger (**Find Pendant** & button feedback) |
| `0000180F-0000-1000-8000-00805F9B34FB` | Standard BLE battery & charging telemetry |

## 3-Tier Custody & Local Memory Pipeline

<p align="center">
  <img src="assets/readme/citta-architecture.png" alt="Citta 3-Tier Custody Architecture and Hardened Docker Pipeline" width="100%" />
</p>

1. **Tier 1 — Omi CV1 Pendant:** Streams 16 kHz Opus frames over BLE in range and spools continuously to onboard SD NAND while disconnected.
2. **Tier 2 — Android Companion Relay (`android_app/`):** Buffers reassembled frames in an encrypted disk-backed spool (`CustodySpoolStore.kt`) across network drops, stores credentials in Android Keystore (`AES-256-GCM`), and fails over between LAN and Tailscale HTTPS (`*.ts.net`).
3. **Tier 3 — Hardened Gateway (`src/citta/`, `uid 10001`, `read_only: true`):** Decodes Opus -> 18s `Silero VAD` + quiet-pendant peak gain normalization -> `CAM++` speaker-identity gate (quarantining background TV/podcast audio from personal action items) -> local CPU ASR (`Parakeet-TDT-0.6B-v3`, `faster-whisper`, `IndicConformer-600M`) + offline `IndicTrans2-200M` INT8 translation -> quote-grounded extraction -> embedded **SQLite `FTS5` (with German umlaut folding) + `sqlite-vec` 4-way RRF** hybrid memory, plus optional `Hindsight`, `Qdrant`, signed webhook, lossless Markdown/JSON export, and scope-restricted `/mcp` access.

## Android Companion

<p align="center">
  <img src="assets/readme/citta-app-themes.png" alt="Citta Android Companion across OLED Matte, Pale Blue, Gruvbox, and Paper Light themes" width="100%" />
</p>

Jetpack Compose companion with **5 quiet 1dp themes** (*OLED Matte, Pale Blue, Pale Green, Gruvbox, Paper Light*), chronological timeline & speaker dossiers, Map-Reduce `/v1/ask` recall, QR pairing, on-demand SHA-256-verified model downloads, and an isolated offline feature sandbox.

## Quick Start & Verification

```bash
# 1. Start the self-hosted gateway and print the one-time 256-bit pairing QR
./scripts/bootstrap-env.sh
docker compose up -d
docker compose logs citta-gateway | grep -A 35 "PAIRING QR"

# 2. Build and install the Android companion APK
cd android_app && ./gradlew assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

```bash
# Run Python backend + security tests, golden evals / Promptfoo weight matrix, linter, OPSEC, and Kotlin tests
uv sync --extra dev
uv run pytest -v && ./scripts/run_evals.sh && uv run ruff check src tests scripts evals && python3 scripts/check_opsec.py
./scripts/run_evals.sh --live   # Optional: benchmark local Ollama / llama.cpp weights via telemetry-disabled Promptfoo
cd android_app && ./gradlew testDebugUnitTest
```

## Security & Hardware Boundaries

- **Auth, Egress & Prompt-Injection Hardening ([`tests/test_security.py`](tests/test_security.py), [`evals/`](evals/)):** One-time 256-bit pairing secret exchanges for Argon2id-hashed scoped Bearer tokens (`admin`, `device`, `mcp`); Swagger/OpenAPI is disabled by default; outbound HTTP uses DNS-pinned per-hop IP validation (`safe_egress_request`) blocking RFC 1918, loopback, link-local, and cloud metadata (`169.254.0.0/16`) rebinding; model downloads enforce 64-char `SHA-256` digests fail-closed; spoken indirect prompt-injection directives are quarantined across extraction and `/mcp` (`untrusted_spoken_data` boundary); and `citta-gateway` / `citta-llm` run without `docker.sock` (`cap_drop: [ALL]`, `no-new-privileges: true`).
- **Operational Constraints:** CPU-only local LLM extraction (`gemma-4-e2b-q4` / `qwen3-4b-q4`) requires `>= 6 GB` RAM (`>= 2 GB` with `gemma-3-1b-q4` or BYOK OpenAI-compatible endpoint), and Gen-3 SD catch-up throughput is bounded by BLE GATT MTU (`~18–25 KB/s`).

## Documentation & Attribution

- [`docs/MODELS_AND_PROFILES.md`](docs/MODELS_AND_PROFILES.md) — Curated SHA-256 model catalog, Compose profiles (`tailscale`, `hindsight`, `qdrant`, `ollama`, GPU), and `/mcp` client config.
- [`docs/PERSONAL_OVERLAY.md`](docs/PERSONAL_OVERLAY.md) — Attaching existing LAN/NAS services via gitignored `.env` and `docker-compose.override.yml`.
- [`CITATION.cff`](CITATION.cff) · [`NOTICE`](NOTICE) · [`LICENSE`](LICENSE) (`Apache-2.0`) · [`LEGAL.md`](LEGAL.md) · [`SECURITY.md`](https://github.com/TinkeringDao/.github/blob/main/SECURITY.md)
- Clean-room BLE GATT and SD ring custody for **Omi CV1** open-source hardware by **[Based Hardware](https://omi.me)** ([`BasedHardware/omi`](https://github.com/BasedHardware/omi), MIT). Independent non-commercial open-source project by **[TinkeringDao Labs](https://tinkeringdao.dev)**; not affiliated with Based Hardware.
