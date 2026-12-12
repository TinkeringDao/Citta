"""Regression tests for async model download scheduling, preset batch downloads, and failure reporting."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from citta.api.server import create_app
from citta.config import RuntimePaths
from citta.models.catalog import ModelArtifact
from citta.models.manager import DownloadJob


def _make_app(tmp_path: Path):
    paths = RuntimePaths(
        data_dir=tmp_path,
        db_path=tmp_path / "citta.db",
        models_dir=tmp_path / "models",
    )
    return create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)


def _pair_headers(app, client: TestClient) -> dict[str, str]:
    code = app.state.bootstrap_challenge["challenge"].code
    resp = client.post("/v1/pair/claim", json={"code": code, "device_name": "Download Test Phone"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def _wait_for_job(client: TestClient, headers: dict[str, str], job_id: str, timeout_s: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        r = client.get(f"/v1/models/jobs/{job_id}", headers=headers)
        assert r.status_code == 200
        last = r.json()["job"]
        if last["status"] in ("completed", "failed"):
            return last
        time.sleep(0.02)
    return last


def test_model_download_endpoint_schedules_background_job_and_reloads_pipeline(
    tmp_path: Path,
    monkeypatch,
) -> None:
    app = _make_app(tmp_path)
    gate = threading.Event()
    started = threading.Event()
    downloaded_files: list[str] = []
    reload_calls: list[str] = []

    async def fake_download_artifact(
        artifact: ModelArtifact,
        dest_dir: Path,
        *,
        job: DownloadJob | None = None,
        **_kwargs: Any,
    ) -> Path:
        started.set()
        await asyncio.to_thread(gate.wait, 5.0)
        dest_dir.mkdir(parents=True, exist_ok=True)
        out = dest_dir / artifact.filename
        payload = f"stub:{artifact.filename}".encode()
        out.write_bytes(payload)
        downloaded_files.append(artifact.filename)
        if job is not None:
            job.current_file = artifact.filename
            job.bytes_total += len(payload)
            job.bytes_downloaded += len(payload)
        return out

    monkeypatch.setattr(app.state.model_manager, "download_artifact", fake_download_artifact)
    monkeypatch.setattr(
        app.state.audio_pipeline,
        "reload_models",
        lambda: reload_calls.append("reloaded") or {"asr": {"reloaded": True}},
    )

    with TestClient(app, raise_server_exceptions=False) as client:
        hdr = _pair_headers(app, client)

        # Must return 200 OK instead of 500 RuntimeError: no running event loop
        r1 = client.post(
            "/v1/models/download",
            headers=hdr,
            json={"model_id": "parakeet-tdt-0.6b-v3-int8"},
        )
        assert r1.status_code == 200, f"Expected 200 OK, got {r1.status_code}: {r1.text}"
        job1 = r1.json()["job"]
        assert job1["model_id"] == "parakeet-tdt-0.6b-v3-int8"

        # Wait briefly until background task is active, then verify duplicate download deduplicates
        deadline = time.monotonic() + 2.0
        while not started.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        r_dup = client.post(
            "/v1/models/download",
            headers=hdr,
            json={"model_id": "parakeet-tdt-0.6b-v3-int8"},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["job"]["job_id"] == job1["job_id"]

        # Release the stub downloads and confirm completion + catalog installed flag + pipeline reload
        gate.set()
        final_job = _wait_for_job(client, hdr, job1["job_id"])
        assert final_job["status"] == "completed", final_job
        assert set(downloaded_files) == {
            "encoder.int8.onnx",
            "decoder.int8.onnx",
            "joiner.int8.onnx",
            "tokens.txt",
        }
        assert len(reload_calls) == 1

        cat = client.get("/v1/models/catalog", headers=hdr).json()
        parakeet = next(m for m in cat["models"] if m["id"] == "parakeet-tdt-0.6b-v3-int8")
        assert parakeet["installed"] is True


def test_model_preset_start_downloads_endpoint_succeeds(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)

    async def fake_download_artifact(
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

    monkeypatch.setattr(app.state.model_manager, "download_artifact", fake_download_artifact)
    monkeypatch.setattr(app.state.audio_pipeline, "reload_models", lambda: {"asr": {"reloaded": True}})

    with TestClient(app, raise_server_exceptions=False) as client:
        hdr = _pair_headers(app, client)
        resp = client.post(
            "/v1/models/preset",
            headers=hdr,
            json={"preset_id": "lite-cpu", "start_downloads": True},
        )
        assert resp.status_code == 200, f"Expected 200 OK, got {resp.status_code}: {resp.text}"
        jobs = resp.json()["jobs"]
        assert len(jobs) == 4
        for job in jobs:
            final_job = _wait_for_job(client, hdr, job["job_id"])
            assert final_job["status"] == "completed", final_job


def test_model_download_records_directory_permission_error_in_job(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    original_mkdir = Path.mkdir

    def failing_mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        if "parakeet-tdt-0.6b-v3-int8" in str(self):
            raise PermissionError("Read-only /data/models directory")
        original_mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", failing_mkdir)

    with TestClient(app, raise_server_exceptions=False) as client:
        hdr = _pair_headers(app, client)
        resp = client.post(
            "/v1/models/download",
            headers=hdr,
            json={"model_id": "parakeet-tdt-0.6b-v3-int8"},
        )
        assert resp.status_code == 200, f"Expected 200 OK, got {resp.status_code}: {resp.text}"
        job_id = resp.json()["job"]["job_id"]
        final_job = _wait_for_job(client, hdr, job_id)
        assert final_job["status"] == "failed"
        assert "Read-only /data/models" in final_job["error"]


def test_model_download_gated_model_returns_400_with_hint(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, raise_server_exceptions=False) as client:
        hdr = _pair_headers(app, client)
        resp = client.post(
            "/v1/models/download",
            headers=hdr,
            json={"model_id": "indicconformer-600m-rnnt"},
        )
        assert resp.status_code == 400
        assert "gated" in resp.json()["detail"].lower()
