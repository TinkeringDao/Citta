"""TDD tests for deterministic claim verifier, rejected-feedback negative memory, and Hypothesis stateful invariants."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from citta.api.exporter import build_export_filename
from citta.config import NodeSettings
from citta.intelligence import (
    ClaimVerdict,
    condense_action_item_title,
    extract_with_llm,
    filter_verified_todos,
    is_valid_person_name,
    matches_rejected_feedback,
    verify_todo_claim,
)
from citta.memory import CittaStore


def _static_public_resolver(host: str, port: int) -> list:
    return [(2, 1, 6, "", ("93.184.216.50", port))]


def test_claim_verifier_blocks_third_party_commitments_and_rejected_feedback() -> None:
    # 1. Third-party commitments (EN + DE) without owner commitment are rejected
    v_en = verify_todo_claim(
        "Call the insurance broker",
        source_quote="She will call the insurance broker tomorrow morning.",
        speaker="Maya",
        owner_name="Maya",
    )
    assert v_en == ClaimVerdict(keep=False, reason="third_party_commitment")

    v_de = verify_todo_claim(
        "Krankenkasse anrufen",
        source_quote="Er wird morgen bei der Krankenkasse anrufen.",
        speaker="Maya",
        owner_name="Maya",
    )
    assert v_de.keep is False
    assert v_de.reason == "third_party_commitment"

    # 2. First-person owner commitment passes cleanly
    v_ok = verify_todo_claim(
        "Call the insurance broker",
        source_quote="She mentioned the claim, and I will call the insurance broker tomorrow.",
        speaker="Maya",
        owner_name="Maya",
    )
    assert v_ok.keep is True

    # 3. Rejected-feedback negative memory blocks near-duplicate dismissed tasks (unless explicit wake command)
    assert matches_rejected_feedback("Organize garage shelves soon", ["Organize garage shelves"]) is True
    assert matches_rejected_feedback("Send quarterly tax invoice", ["Organize garage shelves"]) is False

    v_rej = verify_todo_claim(
        "Organize garage shelves soon",
        source_quote="I should organize garage shelves soon",
        speaker="Maya",
        owner_name="Maya",
        rejected_examples=["Organize garage shelves"],
    )
    assert v_rej == ClaimVerdict(keep=False, reason="matches_rejected_feedback")

    # Explicit wake command overrides negative memory
    v_cmd = verify_todo_claim(
        "Organize garage shelves",
        source_quote="Hey Citta, remind me to organize garage shelves",
        speaker="Maya",
        owner_name="Maya",
        is_command=True,
        rejected_examples=["Organize garage shelves"],
    )
    assert v_cmd.keep is True

    # First-person contraction ("I'll") passes even alongside a third-party mention
    v_contr = verify_todo_claim(
        "Review the draft",
        source_quote="She'll send the draft and I'll review it tomorrow.",
        speaker="Maya",
        owner_name="Maya",
    )
    assert v_contr.keep is True

    # Third-party contraction without owner commitment is blocked
    v_3p_contr = verify_todo_claim(
        "Send the draft",
        source_quote="She'll send the draft tomorrow.",
        speaker="Maya",
        owner_name="Maya",
    )
    assert v_3p_contr == ClaimVerdict(keep=False, reason="third_party_commitment")

    # Media / Listening / non-owner speaker rejected for personal todos
    v_media = verify_todo_claim("Subscribe to newsletter", source_quote="subscribe now", speaker="media", owner_name="Maya")
    assert v_media.keep is False
    assert v_media.reason == "media_speaker"

    v_listen = verify_todo_claim("Buy tickets", source_quote="I will buy tickets", speaker="Listening", owner_name="Maya")
    assert v_listen == ClaimVerdict(keep=False, reason="listening_speaker")

    v_other = verify_todo_claim("Buy tickets", source_quote="I will buy tickets", speaker="Sam", owner_name="Maya")
    assert v_other == ClaimVerdict(keep=False, reason="non_owner_speaker:Sam")

    filtered = filter_verified_todos(
        [
            {"title": "Send tax invoice", "source_quote": "I will send the tax invoice tomorrow"},
            {"title": "Organize garage shelves", "source_quote": "I should organize garage shelves"},
        ],
        speaker="Maya",
        owner_name="Maya",
        rejected_examples=["Organize garage shelves"],
    )
    assert [t["title"] for t in filtered] == ["Send tax invoice"]


@pytest.mark.asyncio
async def test_extract_with_llm_runs_claim_verifier_on_third_party_and_rejected_todos() -> None:
    transcript = (
        "She will call the landlord tomorrow. "
        "I should organize garage shelves this weekend. "
        "I will send the signed lease PDF to Sam tomorrow."
    )
    llm_payload = {
        "summary": "Lease and weekend chores.",
        "memories": [],
        "todos": [
            {"title": "Call the landlord tomorrow", "due_hint": "tomorrow", "source_quote": "She will call the landlord tomorrow"},
            {"title": "Organize garage shelves", "due_hint": "weekend", "source_quote": "I should organize garage shelves this weekend"},
            {"title": "Send the signed lease PDF to Sam", "due_hint": "tomorrow", "source_quote": "I will send the signed lease PDF to Sam tomorrow"},
        ],
        "waiting_on": [],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(llm_payload)}}]})

    cfg = NodeSettings(owner_name="Maya", llm_mode="byok", llm_base_url="https://llm.example.com", llm_api_key="sk-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ext = await extract_with_llm(
            transcript,
            settings=cfg,
            speaker="Maya",
            rejected_tasks=["Organize garage shelves"],
            allow_private_egress=False,
            client=client,
            resolve_dns=True,
            resolver=_static_public_resolver,
        )
    assert [t["title"] for t in ext.todos] == ["Send the signed lease PDF to Sam"]

    # Deterministic fallback must NOT resurrect a rejected task when LLM is disabled
    ext_disabled = await extract_with_llm(
        "Remind me to organize garage shelves.",
        settings=NodeSettings(owner_name="Maya", llm_mode="disabled"),
        speaker="Maya",
        rejected_tasks=["Organize garage shelves"],
    )
    assert ext_disabled.todos == []


@settings(max_examples=40, deadline=None)
@given(text=st.text(min_size=0, max_size=120))
def test_hypothesis_text_hygiene_and_export_filename_never_crash(text: str) -> None:
    assert isinstance(is_valid_person_name(text, owner_name="Maya"), bool)
    assert isinstance(condense_action_item_title(text), str)
    assert isinstance(matches_rejected_feedback(text, ["Organize garage shelves"]), bool)
    fname = build_export_filename(text, 1765792800, "pdf")
    assert fname.endswith(".pdf")
    assert "/" not in fname and "\\" not in fname and ".." not in fname


@settings(max_examples=15, deadline=None)
@given(
    contents=st.lists(
        st.text(alphabet=st.characters(whitelist_categories=("L", "N", "Zs")), min_size=4, max_size=40).filter(lambda s: s.strip() != ""),
        min_size=1,
        max_size=12,
    ),
    page_size=st.integers(min_value=1, max_value=5),
)
def test_hypothesis_pagination_and_invalidation_invariants(contents: list[str], page_size: int) -> None:
    with tempfile.TemporaryDirectory() as td:
        store = CittaStore(Path(td) / "prop.db")
        created_ids = [store.add_memory(content=c)["id"] for c in contents]
        # Invalidate the first memory and ensure it never appears in paginated browse
        invalid_id = created_ids[0]
        assert store.invalidate_memory(invalid_id) is True

        seen: list[str] = []
        cursor: str | None = None
        while True:
            page, cursor = store.browse_memories(limit=page_size, order="asc", cursor=cursor)
            seen.extend(m["id"] for m in page)
            if cursor is None:
                break

        assert invalid_id not in seen
        assert len(seen) == len(set(seen))
        assert set(seen) == set(created_ids[1:])
