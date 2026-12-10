# Citta Model Catalog, Compose Profiles & MCP Setup

## Curated Model Catalog

Container images do not bundle model weights. Models download on demand inside the companion app into `/data/models`; every directly downloadable catalog artifact pins an immutable upstream commit URL and a 64-character `SHA-256` digest verified fail-closed before saving.

| Stage | Model ID | Languages / Role | Size | Min RAM | Upstream License |
| :--- | :--- | :--- | ---: | ---: | :--- |
| **ASR** | `parakeet-tdt-0.6b-v3-int8` *(recommended)* | 25 European languages (`EN`, `DE`, `FR`, `ES`, `NL`, …) | 640 MB | 2 GB | CC-BY-4.0 |
| **ASR** | `faster-whisper-base` | 99 languages + fast spoken LID | 145 MB | 1 GB | MIT |
| **ASR** | `faster-whisper-small` | 99 languages balanced CPU fallback | 480 MB | 2 GB | MIT |
| **Indic ASR** | `indicconformer-600m-rnnt` *(gated HF)* | 22 Indian languages (`ML`, `HI`, `TA`, `TE`, `KN`, `BN`, …) | 2.4 GB | 4 GB | MIT |
| **Translation** | `indictrans2-200m-int8` *(offline ONNX)* | 22 Indian languages -> English (offline) | 260 MB | 1 GB | MIT |
| **Embedding** | `multilingual-e5-small-int8` *(recommended)* | 384-dim semantic search across 100+ languages | 118 MB | 1 GB | MIT |
| **Voiceprint** | `campp-voiceprint` *(recommended)* | Owner vs. speaker / background TV gate | 28 MB | 1 GB | Apache-2.0 |
| **LLM** | `gemma-4-e2b-q4` *(recommended)* | Local CPU extraction & recall (`llama.cpp`) | 3.2 GB | 6 GB | Gemma Terms |
| **LLM** | `gemma-3-1b-q4` | Compact local LLM for 4–8 GB SBCs / Pi 5 | 810 MB | 2 GB | Gemma Terms |
| **LLM** | `qwen3-4b-q4` | Apache-2.0 local LLM | 2.5 GB | 6 GB | Apache-2.0 |
| **LLM (BYOK)** | OpenAI-compatible / Ollama | Any local or remote OpenAI-compatible API | — | — | User-managed |

Third-party model weights remain under their respective upstream licenses (see [`../LEGAL.md`](../LEGAL.md)).

## Optional Compose Profiles

```bash
# Automatic Let's Encrypt HTTPS remote access via Tailscale Serve (zero port forwarding)
docker compose --profile tailscale up -d

# Optional Hindsight temporal knowledge-graph sidecar
docker compose --profile hindsight up -d

# Optional Qdrant external vector database sidecar
docker compose --profile qdrant up -d

# Optional Ollama sidecar instead of the built-in llama.cpp supervisor
docker compose --profile ollama up -d

# NVIDIA GPU acceleration for local LLM inference
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d
```

To attach existing LAN/NAS instances of Hindsight, Qdrant, or Ollama without editing tracked files, see [`PERSONAL_OVERLAY.md`](PERSONAL_OVERLAY.md).

## Least-Privilege MCP Client Configuration (`/mcp`)

Mint an `mcp`-scoped Bearer token (`POST /v1/devices/tokens` with `{"scopes": ["mcp"]}`) so desktop assistants can search memories, read todos, and append notes without `admin` or `device` privileges:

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
