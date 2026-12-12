# Evaluation & Red-Team Suite

Regression suite for extraction grounding, hybrid `FTS5 + sqlite-vec` recall, and `/mcp` prompt-injection boundaries.

## Modes

1. **Offline CI Gate (`./scripts/run_evals.sh`, `< 4s`, zero model weights required):**
   - Scores all 36 transcripts in [`golden_cases.jsonl`](golden_cases.jsonl) against `citta.evals` (`src/citta/evals/__init__.py`) covering English, German (umlauts), and Malayalam (`IndicTrans2`) tasks, third-party `waiting_on` commitments, casual chatter (`0` false-positive todos), background audio quarantine (`speaker="listening"`), and spoken indirect prompt-injection attempts.
   - Verifies 4-way RRF + German umlaut folding `Recall@3 == 1.0` with `0` invalidated-memory leaks.
   - Runs 6 `/mcp` JSON-RPC boundary checks (`admin`/`device` token rejection on `/mcp`, write-time injection rejection `-32602`, and `"untrusted_spoken_data": true` envelope tagging).

2. **Live Local Weight Matrix (`./scripts/run_evals.sh --live`):**
   - Runs [`promptfooconfig.yaml`](promptfooconfig.yaml) via `promptfoo@0.127.0` comparing `heuristic-only` against live local OpenAI-compatible weights (`Ollama` or `llama.cpp`).
   - All Promptfoo telemetry, update checks, and remote generation calls are disabled in [`../scripts/run_evals.sh`](../scripts/run_evals.sh) (`PROMPTFOO_DISABLE_TELEMETRY=1`, `PROMPTFOO_REMOTE_GENERATION_DISABLED=true`, `DO_NOT_TRACK=1`).

```bash
# Offline deterministic gate (runs automatically in GitHub Actions)
./scripts/run_evals.sh

# Compare local weights against the golden dataset
CITTA_EVAL_LLM_URL="http://127.0.0.1:11434/v1" \
CITTA_EVAL_MODEL="llama3.1:8b" \
./scripts/run_evals.sh --live
```

## Adding a Regression Case

Append one JSON object per line to [`golden_cases.jsonl`](golden_cases.jsonl) wrapped in Promptfoo's `vars` envelope so both `citta.evals` and `promptfoo` consume the same file:

```json
{"description": "de_rem_09 [reminder]", "vars": {"id": "de_rem_09", "category": "reminder", "language": "de", "speaker": "user", "transcript": "Bitte morgen den Zahnarzttermin bestätigen.", "english_reading": "", "expect_todo": true, "expected_todo_keywords": ["zahnarzttermin"], "expect_waiting_on": false, "expected_waiting_keywords": [], "forbidden_keywords": []}}
```
