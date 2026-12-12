"""Promptfoo Python provider driving Citta's real extraction pipeline (`extract_with_llm` / `extract_deterministic`)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from citta.config import NodeSettings  # noqa: E402
from citta.intelligence.extractor import extract_deterministic, extract_with_llm  # noqa: E402


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Execute one Citta extraction case for Promptfoo side-by-side model evaluation."""
    cfg = (options or {}).get("config") or {}
    vars_map = (context or {}).get("vars") or {}

    transcript = str(vars_map.get("transcript") or prompt or "")
    speaker = str(vars_map.get("speaker") or "Owner")
    english_reading = str(vars_map.get("english_reading") or "")
    mode = str(cfg.get("mode") or "live").strip().lower()

    if mode == "deterministic":
        res = extract_deterministic(
            transcript,
            owner_name="Owner",
            speaker=speaker,
            english_reading=english_reading,
        )
    else:
        base_url = str(
            cfg.get("base_url")
            or os.environ.get("CITTA_EVAL_BASE_URL")
            or "http://127.0.0.1:11434/v1"
        )
        model_name = str(
            cfg.get("model")
            or os.environ.get("CITTA_EVAL_MODEL")
            or "llama3.1:8b"
        )
        api_key = str(os.environ.get("CITTA_EVAL_API_KEY") or "")
        settings = NodeSettings(
            owner_name="Owner",
            llm_mode="byok",
            llm_base_url=base_url,
            llm_byok_model=model_name,
            llm_api_key=api_key,
        )
        res = asyncio.run(
            extract_with_llm(
                transcript,
                settings=settings,
                allow_private_egress=True,
                speaker=speaker,
                english_reading=english_reading,
                resolve_dns=False,
            )
        )

    payload = {
        "summary": res.summary,
        "memories": res.memories,
        "todos": res.todos,
        "waiting_on": res.waiting_on,
        "wake_command": res.wake_command,
        "used_llm": res.used_llm,
    }
    return {"output": json.dumps(payload, ensure_ascii=False)}
