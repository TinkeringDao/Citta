"""Regression tests for Qdrant memory backend embedding propagation (#18) and collection health/auto-creation (#19)."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from citta.memory.backends import QdrantBackend
from citta.memory.embeddings import EMBEDDING_DIM, EmbeddingEngine


def _static_public_resolver(host: str, port: int) -> list:
    return [(2, 1, 6, "", ("93.184.216.50", port))]


@pytest.mark.asyncio
async def test_qdrant_health_reports_unhealthy_when_collection_missing() -> None:
    """Issue #19: QdrantBackend.health() must report ok=False on HTTP 404 when the collection does not exist."""
    collections: set[str] = set()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path == "/collections/citta_memories":
            if "citta_memories" in collections:
                return httpx.Response(200, json={"result": {"status": "green"}, "status": "ok"})
            return httpx.Response(404, json={"status": {"error": "Not found: Collection `citta_memories` doesn't exist!"}})
        return httpx.Response(500, json={"error": f"Unexpected {req.method} {req.url.path}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        qd = QdrantBackend(
            "https://qdrant.example.com",
            collection="citta_memories",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=client,
        )
        missing = await qd.health()
        assert missing["backend"] == "qdrant"
        assert missing["ok"] is False
        assert missing["status_code"] == 404
        assert "citta_memories" in missing.get("error", "")

        collections.add("citta_memories")
        present = await qd.health()
        assert present["backend"] == "qdrant"
        assert present["ok"] is True
        assert present["status_code"] == 200


@pytest.mark.asyncio
async def test_qdrant_sync_memory_auto_creates_missing_collection_and_retries() -> None:
    """Issue #19: sync_memory() must auto-create the Qdrant collection with embedding dim + Cosine on 404 and retry."""
    collections: dict[str, dict] = {}
    upserted_points: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "PUT" and req.url.path == "/collections/citta_memories/points":
            if "citta_memories" not in collections:
                return httpx.Response(404, json={"status": {"error": "Not found: Collection `citta_memories` doesn't exist!"}})
            body = json.loads(req.content)
            upserted_points.extend(body["points"])
            return httpx.Response(200, json={"result": {"status": "acknowledged"}, "status": "ok"})
        if req.method == "PUT" and req.url.path == "/collections/citta_memories":
            collections["citta_memories"] = json.loads(req.content)
            return httpx.Response(200, json={"result": True, "status": "ok"})
        if req.method == "GET" and req.url.path == "/collections/citta_memories":
            if "citta_memories" in collections:
                return httpx.Response(200, json={"result": {"status": "green"}, "status": "ok"})
            return httpx.Response(404, json={"status": {"error": "Not found"}})
        return httpx.Response(500, json={"error": f"Unexpected {req.method} {req.url.path}"})

    emb = [float(x) for x in EmbeddingEngine().embed("Test three: I drink oat milk lattes.", is_query=False)]
    mem = {
        "id": "mem_qdrant_001",
        "content": "Test three: I drink oat milk lattes.",
        "category": "fact",
        "speaker": "Owner",
        "created_at_utc": "2026-12-14T10:00:00+00:00",
    }

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        qd = QdrantBackend(
            "https://qdrant.example.com",
            collection="citta_memories",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=client,
        )
        assert (await qd.health())["ok"] is False

        res = await qd.sync_memory(mem, embedding=emb)
        assert res["ok"] is True
        assert res["status_code"] == 200
        assert collections["citta_memories"] == {"vectors": {"size": EMBEDDING_DIM, "distance": "Cosine"}}
        assert len(upserted_points) == 1
        vec = upserted_points[0]["vector"]
        assert len(vec) == EMBEDDING_DIM
        assert any(x != 0.0 for x in vec)
        assert vec == pytest.approx(emb, abs=1e-6)

        assert (await qd.health())["ok"] is True


@pytest.mark.asyncio
async def test_qdrant_sync_memory_handles_409_create_race_and_403_create_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Collection creation handles 409 Conflict race cleanly and logs a warning on hard failure (e.g. 403)."""
    emb = [float(x) for x in EmbeddingEngine().embed("Race condition test", is_query=False)]
    mem = {"id": "mem_qdrant_002", "content": "Race condition test"}

    # 1. 409 Conflict race -> retry upsert succeeds
    upsert_attempts = 0

    def race_handler(req: httpx.Request) -> httpx.Response:
        nonlocal upsert_attempts
        if req.method == "PUT" and req.url.path == "/collections/citta_memories/points":
            upsert_attempts += 1
            if upsert_attempts == 1:
                return httpx.Response(404, json={"status": {"error": "Not found"}})
            return httpx.Response(200, json={"result": {"status": "acknowledged"}})
        if req.method == "PUT" and req.url.path == "/collections/citta_memories":
            return httpx.Response(409, json={"status": {"error": "Collection already exists"}})
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(race_handler)) as client:
        qd = QdrantBackend(
            "https://qdrant.example.com",
            collection="citta_memories",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=client,
        )
        res = await qd.sync_memory(mem, embedding=emb)
        assert res["ok"] is True
        assert res["status_code"] == 200
        assert upsert_attempts == 2

    # 2. 403 Forbidden on collection creation -> ok=False, clear error, warning logged
    def forbidden_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "PUT" and req.url.path == "/collections/citta_memories/points":
            return httpx.Response(404, json={"status": {"error": "Not found"}})
        if req.method == "PUT" and req.url.path == "/collections/citta_memories":
            return httpx.Response(403, json={"status": {"error": "Forbidden"}})
        return httpx.Response(500)

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="citta.memory.backends"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden_handler)) as client:
            qd = QdrantBackend(
                "https://qdrant.example.com",
                collection="citta_memories",
                allow_private_egress=False,
                resolver=_static_public_resolver,
                client=client,
            )
            res = await qd.sync_memory(mem, embedding=emb)
            assert res["ok"] is False
            assert res["status_code"] == 403
            assert "citta_memories" in res.get("error", "")
            assert any("qdrant" in rec.message.lower() and "citta_memories" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_qdrant_sync_memory_rejects_missing_embedding_instead_of_zero_vector() -> None:
    """Issue #18: QdrantBackend.sync_memory() must never silently upsert an all-zero fallback vector."""
    called = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        qd = QdrantBackend(
            "https://qdrant.example.com",
            collection="citta_memories",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=client,
        )
        res_none = await qd.sync_memory({"id": "mem_zero_1", "content": "No vector"}, embedding=None)
        assert res_none["ok"] is False
        assert "embedding" in res_none.get("error", "").lower()

        res_empty = await qd.sync_memory({"id": "mem_zero_2", "content": "Empty vector"}, embedding=[])
        assert res_empty["ok"] is False
        assert "embedding" in res_empty.get("error", "").lower()

        res_nan = await qd.sync_memory({"id": "mem_zero_3", "content": "NaN vector"}, embedding=[float("nan")] * 4)
        assert res_nan["ok"] is False
        assert "embedding" in res_nan.get("error", "").lower()

        res_inf = await qd.sync_memory({"id": "mem_zero_4", "content": "Inf vector"}, embedding=[float("inf")] * 4)
        assert res_inf["ok"] is False
        assert "embedding" in res_inf.get("error", "").lower()

        # Whitespace-only collection falls back to default name cleanly
        qd_ws = QdrantBackend(
            "https://qdrant.example.com",
            collection="   ",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=client,
        )
        assert qd_ws.collection == "citta_memories"
        assert called is False


class _FakeQdrantServer:
    """Minimal in-process Qdrant HTTP server on loopback for end-to-end API & AudioPipeline tests."""

    def __init__(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.collections: dict[str, dict] = {}
        self.points: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send(self, status: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                if path.startswith("/collections/"):
                    name = path[len("/collections/") :]
                    if name in outer.collections:
                        self._send(200, {"result": {"status": "green"}, "status": "ok"})
                    else:
                        self._send(404, {"status": {"error": f"Collection `{name}` doesn't exist"}})
                    return
                self._send(404, {"error": "not found"})

            def do_PUT(self) -> None:
                path = self.path.split("?", 1)[0]
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                data = json.loads(raw.decode("utf-8"))
                if path.startswith("/collections/") and path.endswith("/points"):
                    name = path[len("/collections/") : -len("/points")]
                    if name not in outer.collections:
                        self._send(404, {"status": {"error": f"Collection `{name}` doesn't exist"}})
                        return
                    outer.points.extend(data.get("points", []))
                    self._send(200, {"result": {"status": "acknowledged"}, "status": "ok"})
                    return
                if path.startswith("/collections/"):
                    name = path[len("/collections/") :]
                    outer.collections[name] = data
                    self._send(200, {"result": True, "status": "ok"})
                    return
                self._send(404, {"error": "not found"})

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0]
                length = int(self.headers.get("Content-Length", "0"))
                if length > 0:
                    self.rfile.read(length)
                if path == "/v1/chat/completions":
                    extracted = {
                        "summary": "Extracted episode summary",
                        "memories": [{"content": "Favorite espresso beans come from Guatemala.", "category": "fact"}],
                        "todos": [],
                        "waiting_on": [],
                    }
                    self._send(
                        200,
                        {
                            "choices": [
                                {"message": {"role": "assistant", "content": json.dumps(extracted)}},
                            ]
                        },
                    )
                    return
                self._send(404, {"error": "not found"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> _FakeQdrantServer:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def test_api_memories_episodes_and_backend_test_propagate_embeddings_and_autocreate(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issues #18 & #19 end-to-end over HTTP: single-pass embedding propagation + health 404 -> auto-create -> 200."""
    from fastapi.testclient import TestClient

    from citta.api.server import create_app
    from citta.config import RuntimePaths

    with _FakeQdrantServer() as qdrant:
        paths = RuntimePaths(
            data_dir=tmp_path,
            db_path=tmp_path / "citta.db",
            models_dir=tmp_path / "models",
            allow_private_egress=True,
        )
        app = create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)
        with TestClient(app) as client:
            code = app.state.bootstrap_challenge["challenge"].code
            token = client.post("/v1/pair/claim", json={"code": code, "device_name": "Qdrant Test"}).json()["token"]
            hdr = {"Authorization": f"Bearer {token}"}

            patch_r = client.patch(
                "/v1/settings",
                headers=hdr,
                json={
                    "qdrant_enabled": True,
                    "qdrant_url": qdrant.url,
                    "qdrant_collection": "citta_memories",
                    "llm_mode": "byok",
                    "llm_base_url": qdrant.url,
                },
            )
            assert patch_r.status_code == 200

            # 1. Before collection exists, /v1/memory/backends/test must report unhealthy (404)
            test_before = client.post("/v1/memory/backends/test", headers=hdr)
            assert test_before.status_code == 200
            q_before = next(r for r in test_before.json()["results"] if r["backend"] == "qdrant")
            assert q_before["ok"] is False
            assert q_before["status_code"] == 404
            assert "citta_memories" in q_before.get("error", "")

            # Spy on embedder calls to confirm we embed each memory ONCE (not twice)
            orig_embed = app.state.store.embedder.embed
            embed_calls: list[str] = []

            def counting_embed(text: str, *, is_query: bool = False):
                embed_calls.append(text)
                return orig_embed(text, is_query=is_query)

            monkeypatch.setattr(app.state.store.embedder, "embed", counting_embed)

            # 2. POST /v1/memories auto-creates collection and upserts non-zero 384-dim vector
            mem_text = "Test three: I drink oat milk lattes."
            mem_r = client.post(
                "/v1/memories",
                headers=hdr,
                json={"content": mem_text, "speaker": "Owner"},
            )
            assert mem_r.status_code == 200
            body = mem_r.json()
            assert "embedding" not in body["memory"]
            assert body["sync"][0]["backend"] == "qdrant"
            assert body["sync"][0]["ok"] is True
            assert embed_calls == [mem_text]

            assert qdrant.collections["citta_memories"] == {"vectors": {"size": EMBEDDING_DIM, "distance": "Cosine"}}
            assert len(qdrant.points) == 1
            vec1 = qdrant.points[0]["vector"]
            assert len(vec1) == EMBEDDING_DIM
            assert any(x != 0.0 for x in vec1)
            expected_vec1 = [float(x) for x in orig_embed(mem_text, is_query=False)]
            assert vec1 == pytest.approx(expected_vec1, abs=1e-6)

            # 3. After collection exists, /v1/memory/backends/test reports healthy (200)
            test_after = client.post("/v1/memory/backends/test", headers=hdr)
            assert test_after.status_code == 200
            q_after = next(r for r in test_after.json()["results"] if r["backend"] == "qdrant")
            assert q_after["ok"] is True
            assert q_after["status_code"] == 200

            # 4. POST /v1/episodes also propagates non-zero 384-dim embedding (embedded once)
            embed_calls.clear()
            ep_r = client.post(
                "/v1/episodes",
                headers=hdr,
                json={
                    "transcript": "Remember that my favorite espresso beans come from Guatemala.",
                    "speaker": "Owner",
                    "language": "en",
                },
            )
            assert ep_r.status_code == 200
            ep_mems = ep_r.json()["memories"]
            assert len(ep_mems) >= 1
            assert len(embed_calls) == len(ep_mems)
            assert len(qdrant.points) == 1 + len(ep_mems)
            ep_vec = qdrant.points[-1]["vector"]
            assert len(ep_vec) == EMBEDDING_DIM
            assert any(x != 0.0 for x in ep_vec)


@pytest.mark.asyncio
async def test_audio_pipeline_propagates_embedding_to_qdrant(tmp_path) -> None:
    """Issue #18: AudioPipeline.process_pcm must also pass the computed embedding to sync_memory_all."""
    import numpy as np

    from citta.audio.asr_router import AsrRouter
    from citta.audio.pipeline import AudioPipeline
    from citta.config import NodeSettings, RuntimePaths, SettingsStore
    from citta.memory.backends import MemoryBackendRegistry
    from citta.memory.store import CittaStore

    class _FakeStream:
        def __init__(self) -> None:
            self.result = type("Res", (), {"text": "", "lang": "", "confidence": 0.95})()

        def accept_waveform(self, sr: int, samples: np.ndarray) -> None:
            self.samples = samples

    class _FakeRecognizer:
        def __init__(self, text: str, lang: str = "en") -> None:
            self.text = text
            self.lang = lang

        def create_stream(self) -> _FakeStream:
            return _FakeStream()

        def decode_stream(self, stream: _FakeStream) -> None:
            stream.result.text = self.text
            stream.result.lang = self.lang

    with _FakeQdrantServer() as qdrant:
        paths = RuntimePaths(
            data_dir=tmp_path,
            db_path=tmp_path / "citta.db",
            models_dir=tmp_path / "models",
            allow_private_egress=True,
        )
        settings_store = SettingsStore(tmp_path / "settings.json", allow_private_egress=True)
        settings_store.update(
            {
                "qdrant_enabled": True,
                "qdrant_url": qdrant.url,
                "qdrant_collection": "citta_memories",
                "llm_mode": "byok",
                "llm_base_url": qdrant.url,
            }
        )
        store = CittaStore(paths.db_path)
        registry = MemoryBackendRegistry(allow_private_egress=True)
        router = AsrRouter(
            settings=NodeSettings(owner_name="Owner", languages=["en"]),
            parakeet_recognizer=_FakeRecognizer("Remember that the spare bike lock code is 7391.", "en"),
        )
        pipeline = AudioPipeline(
            store=store,
            settings_store=settings_store,
            backend_registry=registry,
            models_dir=paths.models_dir,
            allow_private_egress=True,
            asr_router=router,
        )

        # 1.5s 440 Hz tone triggers energy VAD fallback cleanly
        t = np.linspace(0.0, 1.5, int(16000 * 1.5), endpoint=False, dtype=np.float32)
        pcm = (0.25 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        result = await pipeline.process_pcm(pcm, source="phone_mic")
        assert result.status == "processed"
        assert len(result.memories) >= 1
        assert len(qdrant.points) == len(result.memories)
        vec = qdrant.points[0]["vector"]
        assert len(vec) == EMBEDDING_DIM
        assert any(x != 0.0 for x in vec)
