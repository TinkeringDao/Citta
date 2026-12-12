#!/usr/bin/env bash
# Telemetry-locked Citta evaluation runner:
# 1. Always executes the fast offline Python golden + RRF retrieval + MCP red-team suite.
# 2. When --live is passed (or CITTA_EVAL_LIVE=1), also runs the pinned Promptfoo matrix
#    against a local OpenAI-compatible LLM endpoint (Ollama :11434 or llama.cpp :8080).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# Hard-disable all Promptfoo phone-home telemetry, update checks, and remote cloud generation
export PROMPTFOO_DISABLE_TELEMETRY=1
export PROMPTFOO_DISABLE_UPDATE=1
export PROMPTFOO_REMOTE_GENERATION_DISABLED=true
export PROMPTFOO_NO_PROGRESS_BAR=1
export DO_NOT_TRACK=1

PYTHON_BIN="python3"
if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
  PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
fi

echo "==> [1/2] Running Citta deterministic golden, RRF retrieval, and MCP red-team gates..."
"$PYTHON_BIN" -c '
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path("src").resolve()))
from citta.evals import run_offline_eval_suite
report = run_offline_eval_suite()
print(json.dumps(report, indent=2))
if not report["overall_passed"]:
    raise SystemExit(1)
'

RUN_LIVE="${CITTA_EVAL_LIVE:-0}"
if [[ "${1:-}" == "--live" ]]; then
  RUN_LIVE="1"
  shift
fi

if [[ "$RUN_LIVE" == "1" ]]; then
  export CITTA_EVAL_BASE_URL="${CITTA_EVAL_BASE_URL:-http://127.0.0.1:11434/v1}"
  export CITTA_EVAL_MODEL="${CITTA_EVAL_MODEL:-llama3.1:8b}"
  export PATH="$(dirname "$PYTHON_BIN"):$PATH"
  OUT_JSON="$ROOT_DIR/evals/.results-latest.json"
  echo "==> [2/2] Running telemetry-disabled Promptfoo live weight matrix against ${CITTA_EVAL_MODEL} (${CITTA_EVAL_BASE_URL})..."
  npx --yes promptfoo@0.127.0 eval \
    -c "$ROOT_DIR/evals/promptfooconfig.yaml" \
    --no-cache \
    -o "$OUT_JSON" \
    "$@"
else
  echo "==> [2/2] Offline CI gate passed (pass --live to benchmark against local Ollama / llama.cpp weights)."
fi
