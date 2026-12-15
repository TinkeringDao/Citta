"""TDD tests for Issue #20 memory timeline/gap browsing and speaker dossiers/rename-merge."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from citta.api.server import create_app
from citta.config import RuntimePaths
from citta.memory import CittaStore


def _set_memory_timestamp(store: CittaStore, memory_id: str, dt: datetime) -> None:
    with store._connect() as conn:
        conn.execute(
            "UPDATE memories SET created_at_utc = ? WHERE id = ?",
            (dt.astimezone(UTC).isoformat(), memory_id),
        )


def test_memories_timeline_filtering_cursor_pagination_and_summary_gaps(tmp_path: Path) -> None:
    paths = RuntimePaths(data_dir=tmp_path, db_path=tmp_path / "citta.db", models_dir=tmp_path / "models")
    app = create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)
    with TestClient(app) as client:
        code = app.state.bootstrap_challenge["challenge"].code
        token = client.post("/v1/pair/claim", json={"code": code, "device_name": "Timeline Test"}).json()["token"]
        hdr = {"Authorization": f"Bearer {token}"}

        # Mint a device-only (non-admin) token to verify Issue #20 Auth spec (device scope sufficient)
        dev_r = client.post("/v1/devices/tokens", headers=hdr, json={"device_name": "Reader Phone", "scopes": ["device"]})
        assert dev_r.status_code == 200
        dev_hdr = {"Authorization": f"Bearer {dev_r.json()['token']}"}

        store: CittaStore = app.state.store
        base = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
        ep_ble = store.add_episode(transcript="Pendant capture", source="omi_ble", speakers=["Maya", "Sam"])
        ep_mic = store.add_episode(transcript="Phone capture", source="phone_mic", speakers=["Maya"])

        m1 = store.add_memory(content="First oat milk note", speaker="Maya", episode_id=ep_ble["id"])
        m2 = store.add_memory(content="Second espresso note", speaker="Sam", episode_id=ep_ble["id"])
        m3 = store.add_memory(content="Third late afternoon note", speaker="Maya", episode_id=ep_mic["id"])
        _set_memory_timestamp(store, m1["id"], base + timedelta(minutes=5))
        _set_memory_timestamp(store, m2["id"], base + timedelta(minutes=10))
        _set_memory_timestamp(store, m3["id"], base + timedelta(minutes=95))

        # 1. Chronological ascending browse with ISO-8601 since/until + cursor pagination (limit=2)
        r1 = client.get(
            "/v1/memories",
            headers=dev_hdr,
            params={
                "since": base.isoformat(),
                "until": (base + timedelta(hours=2)).isoformat(),
                "order": "asc",
                "limit": 2,
            },
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert [m["id"] for m in body1["memories"]] == [m1["id"], m2["id"]]
        assert body1["memories"][0]["source_device"] == "omi_ble"
        assert body1["next_cursor"] is not None

        r2 = client.get(
            "/v1/memories",
            headers=dev_hdr,
            params={
                "since": base.isoformat(),
                "until": (base + timedelta(hours=2)).isoformat(),
                "order": "asc",
                "limit": 2,
                "cursor": body1["next_cursor"],
            },
        )
        assert r2.status_code == 200
        body2 = r2.json()
        assert [m["id"] for m in body2["memories"]] == [m3["id"]]
        assert body2["memories"][0]["source_device"] == "phone_mic"
        assert body2["next_cursor"] is None

        # 2. Unix timestamp since/until + speaker & source_device filters
        r_spk = client.get(
            "/v1/memories",
            headers=dev_hdr,
            params={
                "since": str(int(base.timestamp())),
                "until": str(int((base + timedelta(hours=2)).timestamp())),
                "speaker": "Sam",
                "source_device": "omi_ble",
            },
        )
        assert r_spk.status_code == 200
        assert [m["id"] for m in r_spk.json()["memories"]] == [m2["id"]]

        # 3. GET /v1/memories/summary returns 15m buckets including empty buckets + detected gaps >= 45m
        r_sum = client.get(
            "/v1/memories/summary",
            headers=dev_hdr,
            params={
                "since": base.isoformat(),
                "until": (base + timedelta(hours=2)).isoformat(),
                "bucket": "15m",
                "gap_minutes": 45,
            },
        )
        assert r_sum.status_code == 200
        summary = r_sum.json()
        assert summary["total_memories"] == 3
        assert len(summary["buckets"]) == 8  # 2h / 15m = 8 buckets
        assert summary["buckets"][0]["count"] == 2
        assert summary["buckets"][1]["count"] == 0
        assert summary["buckets"][6]["count"] == 1
        assert len(summary["gaps"]) >= 1
        assert any(g["duration_minutes"] >= 45 for g in summary["gaps"])

        # 4. Convenience window=6h and window=7d default summary + negative boundary checks
        r_win = client.get("/v1/memories", headers=dev_hdr, params={"window": "6h"})
        assert r_win.status_code == 200
        assert "memories" in r_win.json()

        r_7d = client.get("/v1/memories/summary", headers=dev_hdr, params={"window": "7d"})
        assert r_7d.status_code == 200
        assert len(r_7d.json()["buckets"]) == 28  # 7d / 6h = 28 buckets

        # Malformed cursor, overflow/non-finite timestamps, and >1000-bucket DoS all return HTTP 400
        assert client.get("/v1/memories", headers=dev_hdr, params={"cursor": "not-valid-base64!!!"}).status_code == 400
        assert client.get("/v1/memories", headers=dev_hdr, params={"since": "inf"}).status_code == 400
        assert client.get("/v1/memories", headers=dev_hdr, params={"since": "1e20"}).status_code == 400
        assert (
            client.get(
                "/v1/memories/summary",
                headers=dev_hdr,
                params={"since": "2026-01-01T00:00:00Z", "until": "2026-12-01T00:00:00Z", "bucket": "5m"},
            ).status_code
            == 400
        )


def test_speaker_dossier_and_atomic_rename_merge(tmp_path: Path) -> None:
    paths = RuntimePaths(data_dir=tmp_path, db_path=tmp_path / "citta.db", models_dir=tmp_path / "models")
    app = create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)
    with TestClient(app) as client:
        code = app.state.bootstrap_challenge["challenge"].code
        admin_token = client.post("/v1/pair/claim", json={"code": code, "device_name": "Admin Phone"}).json()["token"]
        admin_hdr = {"Authorization": f"Bearer {admin_token}"}

        dev_r = client.post("/v1/devices/tokens", headers=admin_hdr, json={"device_name": "ReadOnly", "scopes": ["device"]})
        dev_hdr = {"Authorization": f"Bearer {dev_r.json()['token']}"}

        store: CittaStore = app.state.store
        ep1 = store.add_episode(
            transcript="Speaker 2 said the gate code is 4829.",
            summary="Gate code update",
            speakers=["Maya", "Speaker 2"],
        )
        store.add_memory(content="Gate code is 4829", speaker="Speaker 2", episode_id=ep1["id"])
        store.add_todo(title="Follow up on lease", owner_name="Speaker 2", episode_id=ep1["id"])
        store.add_waiting_on(person="Speaker 2", item="Send lease PDF", episode_id=ep1["id"])
        store.save_voiceprint("Speaker 2", np.ones(192, dtype=np.float32), 4.0)

        # List speakers (device scope allowed)
        r_list = client.get("/v1/speakers", headers=dev_hdr)
        assert r_list.status_code == 200
        speakers = {s["name"]: s for s in r_list.json()["speakers"]}
        assert "Speaker 2" in speakers
        assert speakers["Speaker 2"]["episode_count"] == 1
        assert speakers["Speaker 2"]["memory_count"] == 1
        assert speakers["Speaker 2"]["has_voiceprint"] is True

        # Speaker dossier (summaries + full transcripts + memories)
        r_dos = client.get("/v1/speakers/Speaker%202/episodes", headers=dev_hdr)
        assert r_dos.status_code == 200
        dos = r_dos.json()
        assert dos["speaker"] == "Speaker 2"
        assert len(dos["episodes"]) == 1
        assert "gate code is 4829" in dos["episodes"][0]["transcript"]
        assert len(dos["memories"]) == 1

        # Rename requires admin scope
        r_forbid = client.post("/v1/speakers/rename", headers=dev_hdr, json={"old_name": "Speaker 2", "new_name": "Sam"})
        assert r_forbid.status_code == 403

        # Admin renames/merges "Speaker 2" -> "Sam" across episodes, memories, waiting_on, voiceprints
        r_ren = client.post("/v1/speakers/rename", headers=admin_hdr, json={"old_name": "Speaker 2", "new_name": "Sam"})
        assert r_ren.status_code == 200
        counts = r_ren.json()
        assert counts["episodes_updated"] == 1
        assert counts["memories_updated"] == 1
        assert counts["todos_updated"] == 1
        assert counts["waiting_on_updated"] == 1
        assert counts["voiceprint_migrated"] is True

        # Case-only rename ("Sam" -> "sam" -> "Sam") must preserve the enrolled voiceprint (no data loss)
        r_case = client.post("/v1/speakers/rename", headers=admin_hdr, json={"old_name": "Sam", "new_name": "sam"})
        assert r_case.status_code == 200
        assert any(vp["speaker_name"] == "sam" for vp in store.get_voiceprint_status())
        r_case2 = client.post("/v1/speakers/rename", headers=admin_hdr, json={"old_name": "sam", "new_name": "Sam"})
        assert r_case2.status_code == 200
        assert any(vp["speaker_name"] == "Sam" for vp in store.get_voiceprint_status())

        # Verify Sam now owns the dossier and Speaker 2 is gone
        r_sam = client.get("/v1/speakers/Sam/episodes", headers=dev_hdr)
        assert r_sam.status_code == 200
        assert len(r_sam.json()["episodes"]) == 1
        assert len(r_sam.json()["memories"]) == 1
        assert any(vp["speaker_name"] == "Sam" for vp in store.get_voiceprint_status())
        assert all(vp["speaker_name"] != "Speaker 2" for vp in store.get_voiceprint_status())
