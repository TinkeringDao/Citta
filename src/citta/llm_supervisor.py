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
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)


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
        if not candidate.is_file():
            raise FileNotFoundError(f"Model file not found: {raw}")
        return candidate

    def reload(self, rel_path: str, *, ctx_size: int = 8192, threads: int = 4) -> dict[str, Any]:
        gguf = self.resolve_gguf_path(rel_path)
        ctx = max(1024, min(int(ctx_size), 32768))
        n_threads = max(1, min(int(threads), 64))
        with self._lock:
            self.stop()
            self.active_model = str(gguf.relative_to(self.models_dir))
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
            return {
                "ok": True,
                "active_model": self.active_model,
                "llama_port": self.llama_port,
            }

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None


def create_supervisor_app(
    *,
    models_dir: Path | str,
    shared_secret: str,
    dry_run: bool = False,
) -> FastAPI:
    if not shared_secret or len(shared_secret) < 16:
        raise ValueError("CITTA_LLM_SUPERVISOR_SECRET must be at least 16 characters.")

    app = FastAPI(title="Citta LLM Supervisor", docs_url=None, redoc_url=None, openapi_url=None)
    supervisor = LlamaProcessSupervisor(models_dir, dry_run=dry_run)

    def _require_secret(x_citta_supervisor_secret: str | None) -> None:
        if not x_citta_supervisor_secret or not hmac.compare_digest(
            x_citta_supervisor_secret, shared_secret
        ):
            raise HTTPException(status_code=401, detail="Unauthorized supervisor request.")

    @app.get("/internal/health")
    def health(x_citta_supervisor_secret: str | None = Header(default=None)):
        _require_secret(x_citta_supervisor_secret)
        return {"ok": True, "active_model": supervisor.active_model}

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
    app = create_supervisor_app(models_dir=models_dir, shared_secret=secret)
    uvicorn.run(app, host="0.0.0.0", port=port, server_header=False, proxy_headers=False)


if __name__ == "__main__":
    main()
