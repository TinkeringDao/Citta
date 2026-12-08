"""Core pipeline, hybrid memory, pluggable backends, MCP, and sandbox isolation tests."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from citta.api.server import create_app
from citta.config import RuntimePaths
from citta.intelligence import extract_deterministic, is_quote_grounded
from citta.memory import CittaStore, sign_webhook_payload


def _setup_client(tmp_path: Path):
    paths = RuntimePaths(
        data_dir=tmp_path,
        db_path=tmp_path / "citta.db",
        models_dir=tmp_path / "models",
    )
    app = create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)
    return app


def test_multilingual_hybrid_search_and_temporal_invalidation(tmp_path: Path) -> None:
    store = CittaStore(tmp_path / "citta.db")
    m1 = store.add_memory(content="Kaffeebohnen für die Espressomaschine kaufen", category="family")
    m2 = store.add_memory(content="Old office Wi-Fi code was alpha-1", category="work")
    m3 = store.add_memory(content="New office Wi-Fi code is beta-2", category="work")

    # German umlaut folding matches 'fuer' -> 'für'
    hits_de = store.search_memories("Kaffeebohnen fuer Espressomaschine")
    assert any(h["id"] == m1["id"] for h in hits_de)

    # Temporal invalidation hides superseded memory
    assert store.invalidate_memory(m2["id"]) is True
    hits_wifi = store.search_memories("office Wi-Fi code")
    ids = [h["id"] for h in hits_wifi]
    assert m3["id"] in ids
    assert m2["id"] not in ids


def test_grounded_multilingual_wake_command_and_todo_extraction() -> None:
    # English wake command
    r_en = extract_deterministic("Hey Citta, remind me to call the pediatric clinic at 9 AM", owner_name="Alex")
    assert r_en.wake_command is not None
    assert len(r_en.todos) == 1
    assert "call the pediatric clinic" in r_en.todos[0]["title"].lower()

    # German reminder
    r_de = extract_deterministic("Erinnere mich daran, die Steuerunterlagen am Montag abzuschicken.", owner_name="Alex")
    assert len(r_de.todos) == 1

    # Malayalam explicit reminder
    r_ml = extract_deterministic("നാളെ രാവിലെ പാൽ വാങ്ങാൻ ഓർമ്മിപ്പിക്കണേ: പാൽ വാങ്ങുക", owner_name="Alex")
    assert len(r_ml.todos) == 1

    # Background 'Listening' speaker must NEVER create personal todos
    r_bg = extract_deterministic("Remind me to subscribe to this podcast", owner_name="Alex", speaker="Listening")
    assert r_bg.todos == []

    # Number-word quote grounding ('9' matches 'nine')
    assert is_quote_grounded("call clinic at 9", "please call the clinic at nine tomorrow")
    assert not is_quote_grounded("book flight to Tokyo", "buy milk and bread today")


def test_end_to_end_episode_mcp_export_and_sandbox_zero_pollution(tmp_path: Path) -> None:
    app = _setup_client(tmp_path)
    with TestClient(app) as client:
        code = app.state.bootstrap_challenge["challenge"].code
        token = client.post("/v1/pair/claim", json={"code": code, "device_name": "Test Phone"}).json()["token"]
        hdr = {"Authorization": f"Bearer {token}"}

        # Configure owner name & preset from app
        client.patch("/v1/settings", headers=hdr, json={"owner_name": "Maya", "setup_completed": True})
        preset_r = client.post(
            "/v1/models/preset",
            headers=hdr,
            json={"preset_id": "multilingual-cpu", "indic_language": "ml", "start_downloads": False},
        )
        assert preset_r.status_code == 200
        assert preset_r.json()["settings"]["indic_language"] == "ml"

        # Create episode with wake command + waiting-on
        ep_r = client.post(
            "/v1/episodes",
            headers=hdr,
            json={
                "transcript": "Hey Citta, remind me to review the Apache NOTICE file. Sam promised to send the test vector.",
                "speaker": "Maya",
                "source": "phone_mic",
            },
        )
        assert ep_r.status_code == 200
        ep_data = ep_r.json()
        assert len(ep_data["todos"]) == 1
        assert ep_data["todos"][0]["owner_name"] == "Maya"
        assert len(ep_data["waiting_on"]) == 1
        assert ep_data["waiting_on"][0]["person"] == "Sam"

        # MCP tools/call works end-to-end
        mcp_add = client.post(
            "/mcp",
            headers=hdr,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "citta_add_memory", "arguments": {"content": "Passport expires in October 2029"}},
            },
        )
        assert mcp_add.status_code == 200
        mcp_recall = client.post(
            "/mcp",
            headers=hdr,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "citta_recall", "arguments": {"query": "passport expiration"}},
            },
        )
        recalled = json.loads(mcp_recall.json()["result"]["content"][0]["text"])
        assert len(recalled["memories"]) >= 1

        # One-tap Markdown & JSON exports
        md = client.get("/v1/export/markdown", headers=hdr)
        assert md.status_code == 200
        assert "# Citta Memory Export" in md.text
        assert "review the Apache NOTICE file" in md.text

        # Interactive Feature Explorer sandbox MUST NOT write to live DB!
        before_stats = client.get("/v1/status", headers=hdr).json()["store"]
        for feat in ("wake_command", "action_items", "ask_recall", "ble_custody", "models_memory"):
            sb = client.post(
                "/v1/sandbox/run",
                headers=hdr,
                json={"feature": feat, "sample_text": "Hey Citta, remind me to test sandbox isolation"},
            )
            assert sb.status_code == 200
            assert sb.json()["persisted"] is False
        after_stats = client.get("/v1/status", headers=hdr).json()["store"]
        assert after_stats == before_stats


def test_webhook_hmac_signature_format() -> None:
    sig1 = sign_webhook_payload("secret-key", "1700000000", b'{"event":"memory.created"}')
    sig2 = sign_webhook_payload("secret-key", "1700000000", b'{"event":"memory.created"}')
    sig_bad = sign_webhook_payload("wrong-key", "1700000000", b'{"event":"memory.created"}')
    assert sig1.startswith("sha256=")
    assert len(sig1) == len("sha256=") + 64
    assert sig1 == sig2
    assert sig1 != sig_bad
