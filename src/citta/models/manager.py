"""Verified Model Manager: safe path confinement, fail-closed SHA-256 verification, and zero-docker.sock LLM reload."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import re
import shutil
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from citta.models.catalog import (
    CATALOG_BY_ID,
    CATALOG_DOWNLOAD_HOSTS,
    CATALOG_MODELS,
    HARDWARE_PRESETS,
    INDIC_LANGUAGES,
    CatalogModel,
    ModelArtifact,
    probe_hardware,
)
from citta.security import safe_egress_stream, validate_egress_url

logger = logging.getLogger(__name__)

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_MODEL_REDIRECTS = 5
ACTIVE_LLM_MARKER = Path("llm") / ".active_model"


def is_valid_sha256(digest: str) -> bool:
    """Return True iff `digest` is a valid 64-character hexadecimal SHA-256 checksum."""
    return bool(_SHA256_HEX_RE.match((digest or "").strip().lower()))


class ModelSecurityError(ValueError):
    """Raised when a model path, URL, or checksum violates security policy."""


@dataclass
class DownloadJob:
    job_id: str
    model_id: str
    status: str  # queued | downloading | verifying | completed | failed
    bytes_downloaded: int = 0
    bytes_total: int = 0
    current_file: str = ""
    error: str = ""
    started_at: float = 0.0
    finished_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["progress_pct"] = (
            round(min(100.0, (self.bytes_downloaded / self.bytes_total) * 100.0), 1)
            if self.bytes_total > 0
            else (100.0 if self.status == "completed" else 0.0)
        )
        return d


class ModelManager:
    """Manages catalog inspection, verified runtime downloads, disk cleanup, and LLM hot-reload."""

    def __init__(
        self,
        models_dir: Path | str,
        *,
        allow_custom_urls: bool = False,
        allow_unpinned_models: bool = False,
        allow_private_egress: bool = False,
        llm_supervisor_url: str = "",
        llm_supervisor_secret: str = "",
    ) -> None:
        self.models_dir = Path(models_dir).resolve()
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.allow_custom_urls = allow_custom_urls
        self.allow_unpinned_models = allow_unpinned_models
        self.allow_private_egress = allow_private_egress
        self.llm_supervisor_url = llm_supervisor_url.rstrip("/")
        self.llm_supervisor_secret = llm_supervisor_secret
        self._jobs: dict[str, DownloadJob] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._lock = threading.Lock()

    def resolve_safe_path(self, *parts: str) -> Path:
        """Resolve a subpath strictly confined within `self.models_dir` (blocks traversal & symlinks)."""
        for p in parts:
            if not p or ".." in Path(p).parts or p.startswith("/") or "\x00" in p:
                raise ModelSecurityError(f"Unsafe model path component: {p!r}")
        candidate = (self.models_dir.joinpath(*parts)).resolve()
        try:
            candidate.relative_to(self.models_dir)
        except ValueError as exc:
            raise ModelSecurityError("Resolved model path escapes models_dir.") from exc
        return candidate

    def model_dir(self, model: CatalogModel) -> Path:
        return self.resolve_safe_path(model.stage, model.id)

    def is_installed(self, model: CatalogModel, *, indic_lang: str = "") -> bool:
        target = self.model_dir(model)
        if not target.exists():
            return False
        if model.id == "indicconformer-600m-rnnt":
            assets = target / "assets" if (target / "assets").is_dir() else target
            has_decoder = (assets / "rnnt_decoder.onnx").is_file() or (assets / "rnn_decoder.onnx").is_file()
            required = [assets / "encoder.onnx", assets / "vocab.json"]
            if indic_lang:
                required.append(assets / f"joint_post_net_{indic_lang.strip().lower()}.onnx")
            return has_decoder and all(p.is_file() and p.stat().st_size > 0 for p in required)
        if not model.artifacts:
            return any(target.iterdir())
        return all((target / a.filename).is_file() and (target / a.filename).stat().st_size > 0 for a in model.artifacts)

    def installed_size_mb(self, model: CatalogModel) -> float:
        target = self.model_dir(model)
        if not target.exists():
            return 0.0
        total = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        return round(total / (1024 * 1024), 2)

    def list_catalog(self) -> dict[str, Any]:
        items = []
        for m in CATALOG_MODELS:
            entry = m.to_dict()
            entry["installed"] = self.is_installed(m)
            entry["disk_mb"] = self.installed_size_mb(m)
            items.append(entry)
        return {
            "hardware": probe_hardware(self.models_dir),
            "presets": [p.to_dict() for p in HARDWARE_PRESETS],
            "models": items,
            "indic_languages": INDIC_LANGUAGES,
            "custom_model_urls_allowed": self.allow_custom_urls,
        }

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job else None

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [j.to_dict() for j in sorted(self._jobs.values(), key=lambda x: x.started_at, reverse=True)[:20]]

    async def download_artifact(
        self,
        artifact: ModelArtifact,
        dest_dir: Path,
        *,
        job: DownloadJob | None = None,
        client: httpx.AsyncClient | None = None,
        resolve_dns: bool = True,
        resolver: Callable[[str, int], list] | None = None,
        require_sha256: bool | None = None,
        enforce_catalog_hosts: bool = False,
    ) -> Path:
        """Download a single artifact with fail-closed SHA-256 verification and per-hop SSRF egress checks."""
        enforce_pin = (not self.allow_unpinned_models) if require_sha256 is None else require_sha256
        expected = (artifact.sha256 or "").strip().lower()
        if enforce_pin:
            if not is_valid_sha256(expected):
                raise ModelSecurityError(
                    f"Refusing to download unpinned model artifact '{artifact.filename}': "
                    "a pinned 64-character SHA-256 checksum is required."
                )
        elif expected and not is_valid_sha256(expected):
            raise ModelSecurityError(
                f"Invalid SHA-256 checksum format for model artifact '{artifact.filename}'."
            )

        dest_path = self.resolve_safe_path(
            str(dest_dir.relative_to(self.models_dir)),
            artifact.filename,
        )
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.with_suffix(dest_path.suffix + f".part.{uuid.uuid4().hex[:6]}")
        hasher = hashlib.sha256()

        allowed_hosts = CATALOG_DOWNLOAD_HOSTS if enforce_catalog_hosts else None
        try:
            async with safe_egress_stream(
                "GET",
                artifact.url,
                allow_private=self.allow_private_egress,
                require_https=enforce_catalog_hosts,
                allowed_hosts=allowed_hosts,
                max_redirects=MAX_MODEL_REDIRECTS,
                timeout=httpx.Timeout(30.0, read=120.0),
                client=client,
                resolve_dns=resolve_dns,
                resolver=resolver,
            ) as resp:
                resp.raise_for_status()
                content_len = int(resp.headers.get("content-length") or 0)
                if job is not None:
                    job.current_file = artifact.filename
                    if content_len > 0:
                        job.bytes_total += content_len
                with tmp_path.open("wb") as out:
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        out.write(chunk)
                        hasher.update(chunk)
                        if job is not None:
                            job.bytes_downloaded += len(chunk)

            if expected:
                if job is not None:
                    job.status = "verifying"
                actual = hasher.hexdigest().lower()
                if actual != expected:
                    tmp_path.unlink(missing_ok=True)
                    raise ModelSecurityError(
                        f"SHA-256 checksum mismatch for {artifact.filename}: expected {expected[:12]}…, got {actual[:12]}…"
                    )

            tmp_path.replace(dest_path)
            return dest_path
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def start_catalog_download(
        self,
        model_id: str,
        *,
        indic_lang: str = "",
        on_complete: Callable[[CatalogModel], Awaitable[Any] | Any] | None = None,
    ) -> DownloadJob:
        del indic_lang
        if model_id not in CATALOG_BY_ID:
            raise ModelSecurityError(f"Unknown model id '{model_id}'. Only curated catalog models are permitted.")
        model = CATALOG_BY_ID[model_id]
        artifacts = list(model.artifacts)
        if not artifacts:
            raise ModelSecurityError(
                model.setup_hint or f"Model '{model_id}' has no direct downloadable artifacts configured."
            )
        for art in artifacts:
            if not self.allow_unpinned_models and not is_valid_sha256(art.sha256):
                raise ModelSecurityError(
                    f"Model '{model_id}' artifact '{art.filename}' is missing a pinned SHA-256 checksum."
                )

        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        with self._lock:
            for existing in self._jobs.values():
                if existing.model_id == model_id and existing.status in ("queued", "downloading", "verifying"):
                    return existing
            job = DownloadJob(
                job_id=f"dl_{uuid.uuid4().hex[:10]}",
                model_id=model_id,
                status="queued",
                started_at=time.time(),
            )
            self._jobs[job.job_id] = job

        async def _runner() -> None:
            with self._lock:
                job.status = "downloading"
            try:
                dest = self.model_dir(model)
                dest.mkdir(parents=True, exist_ok=True)
                for art in artifacts:
                    await self.download_artifact(
                        art,
                        dest,
                        job=job,
                        require_sha256=not self.allow_unpinned_models,
                        enforce_catalog_hosts=True,
                    )
            except Exception as exc:
                logger.warning("Model download %s failed: %s", model_id, exc)
                with self._lock:
                    job.error = str(exc)
                    job.finished_at = time.time()
                    job.status = "failed"
                return

            if on_complete is not None:
                try:
                    result = on_complete(model)
                    if inspect.isawaitable(result):
                        await result
                except Exception as exc:
                    logger.warning("Post-download reload for %s failed: %s", model_id, exc)

            with self._lock:
                job.finished_at = time.time()
                job.status = "completed"

        if loop is not None:
            coro = _runner()
            try:
                task = loop.create_task(coro)
            except Exception as exc:
                coro.close()
                with self._lock:
                    job.error = str(exc)
                    job.finished_at = time.time()
                    job.status = "failed"
                raise
            with self._lock:
                self._tasks.add(task)

            def _cleanup_task(done_task: asyncio.Task[Any]) -> None:
                with self._lock:
                    self._tasks.discard(done_task)

            task.add_done_callback(_cleanup_task)
        else:
            thread = threading.Thread(
                target=lambda: asyncio.run(_runner()),
                name=f"citta-download-{model_id}",
                daemon=True,
            )
            try:
                thread.start()
            except Exception as exc:
                with self._lock:
                    job.error = str(exc)
                    job.finished_at = time.time()
                    job.status = "failed"
                raise
        return job

    def validate_custom_download_request(
        self,
        url: str,
        filename: str,
        *,
        sha256: str = "",
    ) -> ModelArtifact:
        """Gate arbitrary custom model downloads strictly behind CITTA_ALLOW_CUSTOM_MODEL_URLS."""
        if not self.allow_custom_urls:
            raise ModelSecurityError(
                "Custom model URLs are disabled by security policy. "
                "Choose a curated catalog model or set CITTA_ALLOW_CUSTOM_MODEL_URLS=true on the server."
            )
        clean_name = Path(filename).name
        if clean_name != filename or not clean_name.endswith((".gguf", ".onnx")):
            raise ModelSecurityError("Custom model filename must be a plain .gguf or .onnx filename.")
        expected = (sha256 or "").strip().lower()
        if not self.allow_unpinned_models and not is_valid_sha256(expected):
            raise ModelSecurityError(
                "Custom model downloads require a pinned 64-character SHA-256 checksum "
                "(or explicitly set CITTA_ALLOW_UNPINNED_MODELS=true)."
            )
        safe_url = validate_egress_url(url, allow_private=self.allow_private_egress, require_https=True)
        return ModelArtifact(filename=clean_name, url=safe_url, sha256=expected)

    def delete_model(self, model_id: str) -> bool:
        if model_id not in CATALOG_BY_ID:
            raise ModelSecurityError(f"Unknown model id '{model_id}'.")
        model = CATALOG_BY_ID[model_id]
        target = self.model_dir(model)
        if target.exists():
            shutil.rmtree(target)
            if model.stage == "llm":
                marker = self.models_dir / ACTIVE_LLM_MARKER
                if not marker.is_symlink() and marker.is_file():
                    try:
                        resolved_marker = self.resolve_safe_path("llm", ".active_model")
                        with resolved_marker.open("rb") as f:
                            current = f.read(4096).decode("utf-8", errors="replace").strip()
                        if current.startswith(f"llm/{model.id}/"):
                            resolved_marker.unlink(missing_ok=True)
                    except (OSError, ModelSecurityError):
                        pass
            return True
        return False

    def _catalog_llm_rel_path(self, model_id: str) -> str:
        if model_id not in CATALOG_BY_ID or CATALOG_BY_ID[model_id].stage != "llm":
            raise ModelSecurityError(f"'{model_id}' is not a valid catalog LLM model.")
        model = CATALOG_BY_ID[model_id]
        if not model.artifacts:
            raise ModelSecurityError(f"Catalog LLM '{model_id}' has no GGUF artifact configured.")
        gguf_name = model.artifacts[0].filename
        self.resolve_safe_path("llm", model.id, gguf_name)
        return f"llm/{model.id}/{gguf_name}"

    def persist_active_llm(self, model_id: str) -> str:
        """Persist the selected catalog LLM relative path into `models/llm/.active_model` for restart autoload."""
        rel_path = self._catalog_llm_rel_path(model_id)
        marker = self.resolve_safe_path("llm", ".active_model")
        if marker.is_symlink():
            raise ModelSecurityError("Refusing to write active LLM marker through a symlink.")
        marker.parent.mkdir(parents=True, exist_ok=True)
        tmp = marker.with_name(f".active_model.tmp.{uuid.uuid4().hex[:6]}")
        tmp.write_text(f"{rel_path}\n", encoding="utf-8")
        tmp.replace(marker)
        return rel_path

    async def get_llm_supervisor_health(self) -> dict[str, Any]:
        """Query `citta-llm` supervisor health and running model state over the internal network."""
        if not self.llm_supervisor_url:
            return {"ok": False, "reason": "llm_supervisor_url not configured"}
        headers: dict[str, str] = {}
        if self.llm_supervisor_secret:
            headers["X-Citta-Supervisor-Secret"] = self.llm_supervisor_secret
        async with httpx.AsyncClient(timeout=5.0, follow_redirects=False, trust_env=False) as client:
            resp = await client.get(f"{self.llm_supervisor_url}/internal/health", headers=headers)
            resp.raise_for_status()
            return resp.json()

    async def reload_llm_supervisor(self, model_id: str) -> dict[str, Any]:
        """Request zero-docker.sock `citta-llm` supervisor to switch active GGUF over private network."""
        if not self.llm_supervisor_url:
            return {"ok": False, "reason": "llm_supervisor_url not configured"}
        rel_path = self._catalog_llm_rel_path(model_id)
        headers = {"Content-Type": "application/json"}
        if self.llm_supervisor_secret:
            headers["X-Citta-Supervisor-Secret"] = self.llm_supervisor_secret
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False, trust_env=False) as client:
            resp = await client.post(
                f"{self.llm_supervisor_url}/internal/reload",
                headers=headers,
                json={"model_relative_path": rel_path},
            )
            resp.raise_for_status()
            body = resp.json()
        try:
            self.persist_active_llm(model_id)
        except Exception as exc:
            logger.warning("Could not persist active LLM marker after reload of %s: %s", model_id, exc)
        return body
