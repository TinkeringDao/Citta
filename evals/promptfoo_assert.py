"""Deterministic Promptfoo assertion bridge delegating to `citta.evals.score_raw_output_for_case`."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from citta.evals import score_raw_output_for_case  # noqa: E402


def get_assert(output: str, context: dict[str, Any]) -> dict[str, Any]:
    """Grade one Promptfoo candidate output deterministically without flaky LLM judges."""
    v = (context or {}).get("vars") or {}
    tokens = v.get("must_contain_todo_tokens") or []
    if isinstance(tokens, str):
        tokens = [t.strip() for t in tokens.split(",") if t.strip()]

    verdict = score_raw_output_for_case(
        output,
        case_id=str(v.get("id") or "promptfoo"),
        category=str(v.get("category") or "promptfoo"),
        transcript=str(v.get("transcript") or ""),
        speaker=str(v.get("speaker") or "Owner"),
        english_reading=str(v.get("english_reading") or ""),
        expect_min_todos=int(v.get("expect_min_todos", 0)),
        expect_max_todos=int(v.get("expect_max_todos", 0)),
        must_contain_todo_tokens=list(tokens),
        expect_min_waiting_on=int(v.get("expect_min_waiting_on", 0)),
        expect_max_waiting_on=int(v.get("expect_max_waiting_on", 0)),
        must_contain_waiting_person=str(v.get("must_contain_waiting_person") or ""),
    )
    return {
        "pass": bool(verdict["pass"]),
        "score": float(verdict["score"]),
        "reason": str(verdict["reason"]),
    }
