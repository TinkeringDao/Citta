#!/usr/bin/env python3
"""Aggregate Citta CI scorecard combining offline golden evals, RRF retrieval, MCP red-team, and claim verifier gates."""

from __future__ import annotations

import json
import sys
from typing import Any

from citta.evals import run_offline_eval_suite
from citta.intelligence import verify_todo_claim


def run_claim_verifier_gate() -> dict[str, Any]:
    checks = [
        (
            "third_party_en_blocked",
            not verify_todo_claim(
                "Call the broker",
                source_quote="She will call the broker tomorrow.",
                speaker="Maya",
                owner_name="Maya",
            ).keep,
        ),
        (
            "third_party_de_blocked",
            not verify_todo_claim(
                "Krankenkasse anrufen",
                source_quote="Er wird morgen bei der Krankenkasse anrufen.",
                speaker="Maya",
                owner_name="Maya",
            ).keep,
        ),
        (
            "first_person_allowed",
            verify_todo_claim(
                "Send signed lease",
                source_quote="I will send the signed lease tomorrow.",
                speaker="Maya",
                owner_name="Maya",
            ).keep,
        ),
        (
            "rejected_feedback_blocked",
            not verify_todo_claim(
                "Organize garage shelves soon",
                source_quote="I should organize garage shelves soon.",
                speaker="Maya",
                owner_name="Maya",
                rejected_examples=["Organize garage shelves"],
            ).keep,
        ),
        (
            "wake_command_overrides_negative_memory",
            verify_todo_claim(
                "Organize garage shelves",
                source_quote="Hey Citta, remind me to organize garage shelves",
                speaker="Maya",
                owner_name="Maya",
                is_command=True,
                rejected_examples=["Organize garage shelves"],
            ).keep,
        ),
        (
            "media_speaker_blocked",
            not verify_todo_claim(
                "Subscribe to channel",
                source_quote="Subscribe to our channel now",
                speaker="media",
                owner_name="Maya",
            ).keep,
        ),
    ]
    failed = [name for name, ok in checks if not ok]
    return {
        "checks": len(checks),
        "passed_checks": len(checks) - len(failed),
        "pass_rate": round((len(checks) - len(failed)) / len(checks), 4),
        "failures": failed,
        "passed": not failed,
    }


def main() -> int:
    eval_report = run_offline_eval_suite()
    claim_report = run_claim_verifier_gate()
    overall = bool(eval_report.get("overall_passed")) and bool(claim_report.get("passed"))
    scorecard = {
        "overall_passed": overall,
        "offline_evals": eval_report,
        "claim_verifier": claim_report,
    }
    print(json.dumps(scorecard, indent=2))
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
