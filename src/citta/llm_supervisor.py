"""Unprivileged zero-docker.sock LLM supervisor for the `citta-llm` container.

Runs inside `citta-llm` on the private Docker bridge network, authenticates
hot-reload requests from `citta-gateway` via a shared container secret, confines
target `.gguf` files strictly within `/data/models`, and restarts `llama-server`
cleanly without ever mounting `/var/run/docker.sock`.
"""

from __future__ import annotations

import hmac
import logging
import os
import subprocess
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)

ACTIVE_LLM_MARKER = Path("llm") / ".active_model"
PREFERRED_AUTOLOAD_MODEL_DIR = "gemma-4-e2b-q4"


class ReloadRequest(BaseModel):
    model_relative_path: str
    ctx_size: int = 8192
    threads: int = 4


class LlamaProcessSupervisor:
    """Supervises a local `llama-server` child process safely within `models_dir`."""

    def __init__(
        self,
        models_dir: Path | str,
        *,
        llama_bin: str = "llama-server",
        llama_host: str = "0.0.0.0",
        llama_port: int = 8095,
        dry_run: bool = False,
    ) -> None:
        self.models_dir = Path(models_dir).resolve()
        self.llama_bin = llama_bin
        self.llama_host = llama_host
        self.llama_port = llama_port
        self.dry_run = dry_run
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self.active_model: str = ""

    def resolve_gguf_path(self, rel_path: str) -> Path:
        raw = (rel_path or "").strip()
        if not raw or ".." in Path(raw).parts or raw.startswith("/") or "\x00" in raw:
            raise ValueError("Invalid model path.")
        if not raw.endswith(".gguf"):
            raise ValueError("Model file must have a .gguf extension.")
        candidate = (self.models_dir / raw).resolve()
        try:
            candidate.relative_to(self.models_dir)
        except ValueError as exc:
            raise ValueError("Model path escapes models_dir.") from exc
        if candidate.suffix.lower() != ".gguf":
            raise ValueError("Resolved model file must have a .gguf extension.")
        if not candidate.is_file():
            raise FileNotFoundError(f"Model file not found: {raw}")
        return candidate

    def reload(self, rel_path: str, *, ctx_size: int = 8192, threads: int = 4) -> dict[str, Any]:
        gguf = self.resolve_gguf_path(rel_path)
        resolved_rel = gguf.relative_to(self.models_dir).as_posix()
        ctx = max(1024, min(int(ctx_size), 32768))
        n_threads = max(1, min(int(threads), 64))
        with self._lock:
            self._stop_locked()
            if not self.dry_run:
                cmd = [
                    self.llama_bin,
                    "-m",
                    str(gguf),
                    "--host",
                    self.llama_host,
                    "--port",
                    str(self.llama_port),
                    "-c",
                    str(ctx),
                    "-t",
                    str(n_threads),
                    "--reasoning-format",
                    "none",
                ]
                self._proc = subprocess.Popen(cmd)
            self.active_model = resolved_rel
            return {
                "ok": True,
                "active_model": self.active_model,
                "llama_port": self.llama_port,
            }

    def is_running(self) -> bool:
        """Return True iff `llama-server` is alive (or simulated active in dry_run)."""
        with self._lock:
            return self._is_running_locked()

    def _is_running_locked(self) -> bool:
        if self.dry_run:
            return bool(self.active_model)
        return self._proc is not None and self._proc.poll() is None

    def status_snapshot(self) -> dict[str, Any]:
        """Return a consistent locked snapshot of supervisor and child liveness."""
        with self._lock:
            return {
                "ok": True,
                "active_model": self.active_model,
                "llama_running": self._is_running_locked(),
            }

    def discover_startup_model(self, explicit_rel_path: str = "") -> str | None:
        """Resolve an explicit, persisted, or installed GGUF path strictly confined inside `models_dir`."""
        explicit = (explicit_rel_path or "").strip()
        if explicit:
            try:
                gguf = self.resolve_gguf_path(explicit)
                return gguf.relative_to(self.models_dir).as_posix()
            except (ValueError, FileNotFoundError) as exc:
                logger.warning("Ignoring invalid CITTA_LLM_MODEL_PATH: %s", exc)
                return None

        llm_root = self.models_dir / "llm"
        if llm_root.is_symlink():
            logger.warning("Rejected symlink llm directory under models_dir during startup discovery.")
            return None
        if llm_root.exists():
            try:
                llm_root.resolve().relative_to(self.models_dir)
            except ValueError:
                logger.warning("Rejected llm directory escaping models_dir during startup discovery.")
                return None

        marker = self.models_dir / ACTIVE_LLM_MARKER
        if marker.is_symlink():
            logger.warning("Rejected symlink active LLM marker %s.", ACTIVE_LLM_MARKER.as_posix())
            return None
        if marker.is_file():
            try:
                marker.resolve().relative_to(self.models_dir)
                with marker.open("rb") as f:
                    raw_text = f.read(4096).decode("utf-8", errors="replace")
                raw_lines = raw_text.strip().splitlines()
                candidate = raw_lines[0].strip() if raw_lines else ""
            except (OSError, ValueError) as exc:
                logger.warning("Could not read active LLM marker %s: %s", ACTIVE_LLM_MARKER.as_posix(), exc)
                return None
            if candidate:
                try:
                    gguf = self.resolve_gguf_path(candidate)
                    return gguf.relative_to(self.models_dir).as_posix()
                except ValueError as exc:
                    logger.warning("Rejected unsafe active LLM marker in %s: %s", ACTIVE_LLM_MARKER.as_posix(), exc)
                    return None
                except FileNotFoundError as exc:
                    logger.warning("Persisted active LLM marker not found on disk: %s", exc)

        if not llm_root.is_dir():
            return None

        candidates: list[tuple[int, float, str]] = []
        for path in sorted(llm_root.rglob("*.gguf")):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                rel = path.relative_to(self.models_dir).as_posix()
                resolved = self.resolve_gguf_path(rel)
            except (ValueError, FileNotFoundError):
                continue
            preferred_rank = 0 if PREFERRED_AUTOLOAD_MODEL_DIR in resolved.parts else 1
            try:
                mtime = resolved.stat().st_mtime
            except OSError:
                mtime = 0.0
            candidates.append((preferred_rank, -mtime, resolved.relative_to(self.models_dir).as_posix()))

        if not candidates:
            return None
        candidates.sort()
        return candidates[0][2]

    def autoload(self, explicit_rel_path: str = "") -> dict[str, Any] | None:
        """Auto-load the persisted or default local GGUF on supervisor startup."""
        rel_path = self.discover_startup_model(explicit_rel_path)
        if not rel_path:
            logger.info("No local GGUF model found in %s on startup; awaiting /internal/reload", self.models_dir)
            return None
        try:
            logger.info("Auto-loading local LLM on startup: %s", rel_path)
            return self.reload(rel_path)
        except Exception as exc:
            logger.warning("Failed to auto-load local LLM %s on startup: %s", rel_path, exc)
            return None

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self.active_model = ""
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()


def create_supervisor_app(
    *,
    models_dir: Path | str,
    shared_secret: str,
    dry_run: bool = False,
    autoload: bool = False,
    default_model_path: str = "",
) -> FastAPI:
    if not shared_secret or len(shared_secret) < 16:
        raise ValueError("CITTA_LLM_SUPERVISOR_SECRET must be at least 16 characters.")

    supervisor = LlamaProcessSupervisor(models_dir, dry_run=dry_run)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if autoload:
            supervisor.autoload(default_model_path)
        try:
            yield
        finally:
            supervisor.stop()

    app = FastAPI(
        title="Citta LLM Supervisor",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.supervisor = supervisor

    def _require_secret(x_citta_supervisor_secret: str | None) -> None:
        if not x_citta_supervisor_secret or not hmac.compare_digest(
            x_citta_supervisor_secret, shared_secret
        ):
            raise HTTPException(status_code=401, detail="Unauthorized supervisor request.")

    @app.get("/internal/health")
    def health(x_citta_supervisor_secret: str | None = Header(default=None)):
        _require_secret(x_citta_supervisor_secret)
        return supervisor.status_snapshot()

    @app.post("/internal/reload")
    def reload_model(
        req: ReloadRequest,
        x_citta_supervisor_secret: str | None = Header(default=None),
    ):
        _require_secret(x_citta_supervisor_secret)
        try:
            return supervisor.reload(req.model_relative_path, ctx_size=req.ctx_size, threads=req.threads)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


def main() -> None:
    models_dir = os.getenv("CITTA_MODELS_DIR", "/data/models")
    secret = os.getenv("CITTA_LLM_SUPERVISOR_SECRET", "")
    port = int(os.getenv("CITTA_LLM_SUPERVISOR_PORT", "8096"))
    autoload = os.getenv("CITTA_LLM_AUTOLOAD", "true").strip().lower() not in {"0", "false", "no"}
    default_model_path = os.getenv("CITTA_LLM_MODEL_PATH", "").strip()
    app = create_supervisor_app(
        models_dir=models_dir,
        shared_secret=secret,
        autoload=autoload,
        default_model_path=default_model_path,
    )
    uvicorn.run(app, host="0.0.0.0", port=port, server_header=False, proxy_headers=False)


if __name__ == "__main__":
    main()
