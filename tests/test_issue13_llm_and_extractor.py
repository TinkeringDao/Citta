"""Regression tests for Issue #13: Dockerfile.llm pinning/backends, LLM autoload persistence,
fallback warning visibility, sync download fallback, and LM Studio response_format compatibility.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from citta.config import NodeSettings
from citta.intelligence.extractor import extract_with_llm
from citta.llm_supervisor import create_supervisor_app
from citta.models.catalog import ModelArtifact
from citta.models.manager import DownloadJob, ModelManager

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_dockerfile_llm_pins_base_and_preserves_backend_libraries() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile.llm").read_text(encoding="utf-8")
    gpu_compose = (REPO_ROOT / "docker-compose.gpu.yml").read_text(encoding="utf-8")

    # Must pin llama.cpp tag rather than floating :server / :server-cuda
    assert "ghcr.io/ggml-org/llama.cpp:server-b" in dockerfile
    assert "ghcr.io/ggml-org/llama.cpp:server-cuda-b" in gpu_compose

    # Must preserve dynamic ggml backend shared libraries alongside llama-server
    assert "/opt/llama/" in dockerfile
    assert "ldconfig" in dockerfile


@pytest.mark.asyncio
async def test_lmstudio_response_format_400_retries_with_json_schema() -> None:
    seen_payloads: list[dict[str, Any]] = []
    seen_urls: list[str] = []

    def _lmstudio_handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        body = json.loads(req.content.decode("utf-8"))
        seen_payloads.append(body)
        rf = body.get("response_format") or {}
        if rf.get("type") == "json_object":
            return httpx.Response(
                400,
                json={"error": "'response_format.type' must be 'json_schema' or 'text'"},
            )
        assert rf.get("type") == "json_schema"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "summary": "Dentist appointment reminder",
                                    "memories": [{"content": "Needs dentist appointment", "category": "health"}],
                                    "todos": [
                                        {
                                            "title": "Call the dentist tomorrow",
                                            "due_hint": "tomorrow",
                                            "source_quote": "Remind me to call the dentist tomorrow",
                                        }
                                    ],
                                    "waiting_on": [],
                                }
                            )
                        }
                    }
                ]
            },
        )

    settings = NodeSettings(
        owner_name="Alex",
        llm_mode="byok",
        llm_base_url="http://127.0.0.1:1234/v1",
        llm_byok_model="gemma-4-e2b-it-qat",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_lmstudio_handler)) as mock_client:
        res = await extract_with_llm(
            "Remind me to call the dentist tomorrow.",
            settings=settings,
            allow_private_egress=True,
            client=mock_client,
            resolve_dns=False,
        )

    assert res.used_llm is True
    assert len(seen_payloads) == 2
    # Must normalize trailing /v1 rather than calling /v1/v1/chat/completions
    assert all(u.endswith("/v1/chat/completions") and "/v1/v1/" not in u for u in seen_urls)
    # Must not leak llama.cpp-specific chat_template_kwargs to external BYOK servers
    assert "chat_template_kwargs" not in seen_payloads[0]
    assert seen_payloads[1]["response_format"]["type"] == "json_schema"
    assert res.todos and res.todos[0]["title"] == "Call the dentist tomorrow"


@pytest.mark.asyncio
async def test_byok_rejecting_all_response_formats_falls_back_to_plain_prompt_and_parses_fenced_json() -> None:
    seen_payloads: list[dict[str, Any]] = []

    def _strict_server(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_payloads.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "Unsupported field response_format"})
        fenced = (
            "```json\n"
            '{"summary": "Project update", "memories": [{"content": "Shipped patch", "category": "work"}], '
            '"todos": [], "waiting_on": []}\n'
            "```"
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": fenced}}]})

    settings = NodeSettings(
        owner_name="Alex",
        llm_mode="byok",
        llm_base_url="http://127.0.0.1:1234",
        llm_byok_model="custom-model",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_strict_server)) as mock_client:
        res = await extract_with_llm(
            "We shipped the patch today.",
            settings=settings,
            allow_private_egress=True,
            client=mock_client,
            resolve_dns=False,
        )

    assert res.used_llm is True
    assert res.summary == "Project update"
    assert "response_format" not in seen_payloads[-1]


@pytest.mark.asyncio
async def test_llm_extraction_fallback_emits_warning_log(caplog: pytest.LogCaptureFixture) -> None:
    def _failing_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "model not loaded"})

    settings = NodeSettings(
        owner_name="Alex",
        llm_mode="local",
        llm_model_id="gemma-4-e2b-q4",
    )

    with caplog.at_level(logging.WARNING, logger="citta.intelligence.extractor"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(_failing_handler)) as mock_client:
            res = await extract_with_llm(
                "Remind me to check the logs.",
                settings=settings,
                local_llm_url="http://127.0.0.1:8095",
                allow_private_egress=True,
                client=mock_client,
                resolve_dns=False,
            )

    assert res.used_llm is False
    assert any(rec.levelno >= logging.WARNING and "deterministic" in rec.message.lower() for rec in caplog.records)


def test_llm_supervisor_autoloads_persisted_active_model_on_restart(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    gguf_a = models_dir / "llm" / "gemma-3-1b-q4" / "google_gemma-3-1b-it-Q4_K_M.gguf"
    gguf_b = models_dir / "llm" / "gemma-4-e2b-q4" / "gemma-4-E2B-it-Q4_0.gguf"
    gguf_a.parent.mkdir(parents=True, exist_ok=True)
    gguf_b.parent.mkdir(parents=True, exist_ok=True)
    gguf_a.write_bytes(b"GGUF-A")
    gguf_b.write_bytes(b"GGUF-B")

    mm = ModelManager(models_dir)
    persisted = mm.persist_active_llm("gemma-3-1b-q4")
    assert persisted == "llm/gemma-3-1b-q4/google_gemma-3-1b-it-Q4_K_M.gguf"

    secret = "s" * 32
    app = create_supervisor_app(models_dir=models_dir, shared_secret=secret, dry_run=True, autoload=True)
    with TestClient(app) as client:
        r = client.get("/internal/health", headers={"X-Citta-Supervisor-Secret": secret})
        assert r.status_code == 200
        body = r.json()
        assert body["active_model"] == "llm/gemma-3-1b-q4/google_gemma-3-1b-it-Q4_K_M.gguf"
        assert body["llama_running"] is True


def test_llm_supervisor_rejects_traversal_in_active_model_marker(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    (models_dir / "llm").mkdir(parents=True, exist_ok=True)
    (models_dir / "llm" / ".active_model").write_text("../../etc/passwd.gguf\n", encoding="utf-8")

    secret = "s" * 32
    app = create_supervisor_app(models_dir=models_dir, shared_secret=secret, dry_run=True, autoload=True)
    with TestClient(app) as client:
        r = client.get("/internal/health", headers={"X-Citta-Supervisor-Secret": secret})
        assert r.status_code == 200
        assert r.json()["active_model"] == ""
        assert r.json()["llama_running"] is False


def test_model_manager_start_catalog_download_works_without_running_event_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mm = ModelManager(tmp_path / "models")

    async def fake_download(
        artifact: ModelArtifact,
        dest_dir: Path,
        *,
        job: DownloadJob | None = None,
        **_kwargs: Any,
    ) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = dest_dir / artifact.filename
        out.write_bytes(b"ok")
        if job is not None:
            job.bytes_total += 2
            job.bytes_downloaded += 2
        return out

    monkeypatch.setattr(mm, "download_artifact", fake_download)

    # Calling outside any asyncio loop must succeed via daemon thread fallback instead of raising RuntimeError
    job = mm.start_catalog_download("campp-voiceprint")
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        cur = mm.get_job(job.job_id)
        if cur and cur["status"] in ("completed", "failed"):
            assert cur["status"] == "completed", cur
            break
        time.sleep(0.02)
    else:
        raise AssertionError("Sync fallback download job did not complete")
