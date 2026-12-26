"""Hardened FastAPI Gateway for Citta Node."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import math
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import uvicorn
from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi import (
    Path as ApiPath,
)
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from citta import __version__
from citta.api.exporter import export_episode_bytes
from citta.api.mdns import MdnsAnnouncer
from citta.audio import AudioPipeline, decode_audio_bytes
from citta.config import RuntimePaths, SettingsStore
from citta.intelligence import extract_deterministic, extract_with_llm, synthesize_ask_answer
from citta.memory import (
    CittaStore,
    EmbeddingEngine,
    MemoryBackendRegistry,
    handle_mcp_request,
)
from citta.models import CATALOG_BY_ID, PRESETS_BY_ID, CatalogModel, ModelManager, ModelSecurityError
from citta.protocol.packet_assembler import AssembledOpusFrame, OmiPacketAssembler
from citta.protocol.ring_custody import RING_RECORD_BYTES, unpack_ring_record
from citta.security import (
    DeceptionMiddleware,
    DeceptionShield,
    DevicePrincipal,
    EgressBlockedError,
    PairingClaimError,
    SecurityHeadersMiddleware,
    SecurityManager,
    SlidingWindowRateLimiter,
)
from citta.telemetry import TelemetryLedger

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB audio upload cap
MAX_WS_FRAME_BYTES = 64 * 1024       # 64 KB per WebSocket binary frame
MAX_CONCURRENT_WS = 4


# ------------------------------------------------------------------
# Request Schemas
# ------------------------------------------------------------------
class PairClaimRequest(BaseModel):
    code: str = Field(..., min_length=10, max_length=256)
    device_name: str = Field(default="Citta Android", min_length=1, max_length=80)


class IssueTokenRequest(BaseModel):
    device_name: str = Field(..., min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=lambda: ["mcp"])


class EpisodeCreateRequest(BaseModel):
    transcript: str = Field(..., min_length=1, max_length=32000)
    english_reading: str = Field(default="", max_length=32000)
    language: str = Field(default="en", max_length=16)
    speaker: str = Field(default="Owner", max_length=64)
    source: str = Field(default="phone_mic", max_length=32)


class MemoryCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=2000)
    category: str = Field(default="fact", max_length=32)
    speaker: str = Field(default="Owner", max_length=64)


class TodoCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    due_hint: str = Field(default="", max_length=64)
    source_quote: str = Field(default="", max_length=240)


class TodoStatusRequest(BaseModel):
    status: str = Field(..., pattern="^(open|done|dismissed)$")


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=25)


class ModelDownloadRequest(BaseModel):
    model_id: str = Field(..., min_length=1, max_length=128)
    indic_language: str = Field(default="", max_length=16)


class PresetApplyRequest(BaseModel):
    preset_id: str = Field(..., min_length=1, max_length=64)
    indic_language: str = Field(default="", max_length=16)
    start_downloads: bool = False


class ModelActivateRequest(BaseModel):
    model_id: str = Field(..., min_length=1, max_length=128)


class SandboxTestRequest(BaseModel):
    feature: str = Field(..., min_length=1, max_length=64)
    sample_text: str = Field(default="", max_length=2000)


class RingBatchRequest(BaseModel):
    device_id: str = Field(default="omi-cv1", min_length=1, max_length=128)
    ring_id: int = Field(..., ge=0)
    start_seq: int | None = Field(default=None, ge=0)
    end_seq: int | None = Field(default=None, ge=0)
    new_read_seq: int | None = Field(default=None, ge=0)
    firmware_revision: str = Field(default="", max_length=32)
    records_b64: list[str] = Field(default_factory=list, max_length=512)
    records_hex: list[str] = Field(default_factory=list, max_length=512)
    opus_frames_b64: list[str] = Field(default_factory=list, max_length=8192)
    connect_utc: int = Field(default=0, ge=0)
    current_uptime_sec: int = Field(default=0, ge=0)
    fallback_anchor_utc: int = Field(default=0, ge=0)
    lang_hint: str = Field(default="", max_length=16)


class SpeakerRenameRequest(BaseModel):
    old_name: str = Field(..., min_length=1, max_length=64)
    new_name: str = Field(..., min_length=1, max_length=64)


_WINDOW_SECONDS: dict[str, int] = {
    "1h": 3600,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 24 * 3600,
}

_BUCKET_SECONDS: dict[str, int] = {
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "6h": 6 * 3600,
    "1d": 86400,
}


_DEFAULT_BUCKET_FOR_WINDOW: dict[str, str] = {
    "1h": "5m",
    "6h": "15m",
    "24h": "1h",
    "7d": "6h",
}


def _parse_timestamp_param(raw: str | None) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    val = raw.strip()
    try:
        ts_float = float(val)
    except ValueError:
        ts_float = None
    if ts_float is not None:
        if not math.isfinite(ts_float):
            raise HTTPException(status_code=400, detail=f"Invalid timestamp: {val}")
        try:
            return datetime.fromtimestamp(ts_float, tz=UTC)
        except (ValueError, OverflowError, OSError) as exc:
            raise HTTPException(status_code=400, detail=f"Timestamp out of range: {val}") from exc
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid timestamp: {val}") from exc


def _parse_ws_control(text: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(text)
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


# ------------------------------------------------------------------
# App Factory
# ------------------------------------------------------------------
def create_app(
    *,
    paths: RuntimePaths | None = None,
    enable_mdns: bool = False,
    resolve_egress_dns: bool = True,
) -> FastAPI:
    runtime_paths = paths or RuntimePaths.from_env()
    runtime_paths.data_dir.mkdir(parents=True, exist_ok=True)
    runtime_paths.models_dir.mkdir(parents=True, exist_ok=True)

    security = SecurityManager(runtime_paths.db_path)
    settings_store = SettingsStore(
        runtime_paths.db_path,
        allow_private_egress=runtime_paths.allow_private_egress,
    )
    embedder = EmbeddingEngine(runtime_paths.models_dir / "embedding" / "multilingual-e5-small-int8")
    store = CittaStore(runtime_paths.db_path, embedder=embedder)
    telemetry_ledger = TelemetryLedger(store)
    model_manager = ModelManager(
        runtime_paths.models_dir,
        allow_custom_urls=runtime_paths.allow_custom_model_urls,
        allow_unpinned_models=runtime_paths.allow_unpinned_models,
        allow_private_egress=runtime_paths.allow_private_egress,
        llm_supervisor_url=runtime_paths.llm_supervisor_url,
        llm_supervisor_secret=runtime_paths.llm_supervisor_secret,
    )
    backend_registry = MemoryBackendRegistry(allow_private_egress=runtime_paths.allow_private_egress)

    deception_shield = DeceptionShield(delay_bounds=runtime_paths.deception_delay_bounds)
    pair_limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60.0)
    api_limiter = SlidingWindowRateLimiter(max_requests=180, window_seconds=60.0)
    mcp_limiter = SlidingWindowRateLimiter(max_requests=60, window_seconds=60.0)
    ws_lock = threading.Lock()
    active_ws_count = {"count": 0}
    local_llm_url = os.getenv("CITTA_LOCAL_LLM_URL", "").strip()
    audio_pipeline = AudioPipeline(
        store=store,
        settings_store=settings_store,
        backend_registry=backend_registry,
        models_dir=runtime_paths.models_dir,
        local_llm_url=local_llm_url,
        allow_private_egress=runtime_paths.allow_private_egress,
    )

    mdns_announcer: MdnsAnnouncer | None = None
    bootstrap_challenge_holder: dict[str, Any] = {"challenge": None}

    def _persist_installed_local_llm(model_id: str) -> None:
        if model_id in CATALOG_BY_ID and CATALOG_BY_ID[model_id].stage == "llm":
            llm_model = CATALOG_BY_ID[model_id]
            if llm_model.artifacts and model_manager.is_installed(llm_model):
                try:
                    model_manager.persist_active_llm(model_id)
                except Exception as exc:
                    logger.warning("Could not persist active LLM marker for %s: %s", model_id, exc)

    async def _sync_local_llm_on_boot(model_id: str) -> None:
        if not runtime_paths.llm_supervisor_url:
            return
        model = CATALOG_BY_ID.get(model_id)
        if model is None or model.stage != "llm" or not model.artifacts:
            return
        expected_rel = f"llm/{model_id}/{model.artifacts[0].filename}"
        for attempt in range(3):
            cfg = settings_store.get()
            if cfg.llm_mode != "local" or cfg.llm_model_id != model_id or not model_manager.is_installed(model):
                return
            try:
                health = await model_manager.get_llm_supervisor_health()
                if health.get("llama_running") and health.get("active_model") == expected_rel:
                    return
                await model_manager.reload_llm_supervisor(model_id)
                logger.info("Synchronized local LLM %s with citta-llm supervisor on boot", model_id)
                return
            except Exception as exc:
                if attempt < 2:
                    await asyncio.sleep(2.0)
                else:
                    logger.warning("Could not sync local LLM %s with citta-llm on boot: %s", model_id, exc)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal mdns_announcer
        boot_sync_task: asyncio.Task[Any] | None = None
        challenge = security.ensure_bootstrap_pairing(
            lan_url=runtime_paths.lan_url,
            tailscale_url=runtime_paths.tailscale_url,
            tls_spki_pin=runtime_paths.tls_spki_pin,
        )
        bootstrap_challenge_holder["challenge"] = challenge
        if challenge is not None:
            qr_ascii = security.render_terminal_qr(challenge.qr_uri)
            logger.warning(
                "\n================ CITTA FIRST-BOOT PAIRING QR ================\n"
                "%s\nPairing URI: %s\nExpires in %d seconds\n"
                "=============================================================",
                qr_ascii,
                challenge.qr_uri,
                security.pairing_ttl_seconds,
            )
        node_cfg = settings_store.get()
        boot_llm_id = ""
        if (
            node_cfg.llm_mode == "local"
            and node_cfg.llm_model_id in CATALOG_BY_ID
            and CATALOG_BY_ID[node_cfg.llm_model_id].stage == "llm"
            and CATALOG_BY_ID[node_cfg.llm_model_id].artifacts
            and model_manager.is_installed(CATALOG_BY_ID[node_cfg.llm_model_id])
        ):
            _persist_installed_local_llm(node_cfg.llm_model_id)
            boot_llm_id = node_cfg.llm_model_id
        if enable_mdns:
            mdns_announcer = MdnsAnnouncer(
                node_name=node_cfg.node_name,
                port=int(os.getenv("CITTA_PORT", "8000")),
                tailscale_url=runtime_paths.tailscale_url,
            )
            mdns_announcer.start()
        try:
            if boot_llm_id and runtime_paths.llm_supervisor_url:
                boot_sync_task = asyncio.create_task(_sync_local_llm_on_boot(boot_llm_id))
            yield
        finally:
            if boot_sync_task is not None and not boot_sync_task.done():
                boot_sync_task.cancel()
                try:
                    await boot_sync_task
                except asyncio.CancelledError:
                    pass
            if mdns_announcer is not None:
                mdns_announcer.stop()

    enable_docs = os.getenv("CITTA_ENABLE_DOCS", "").strip().lower() in {"1", "true", "yes"}
    app = FastAPI(
        title="Citta Gateway",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
    )

    app.add_middleware(SecurityHeadersMiddleware)
    cors_origins_raw = os.getenv("CITTA_CORS_ORIGINS", "").strip()
    if cors_origins_raw:
        origins = [o.strip() for o in cors_origins_raw.split(",") if o.strip() and o.strip() != "*"]
        if origins:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=origins,
                allow_methods=["GET", "POST", "PATCH", "DELETE"],
                allow_headers=["Authorization", "Content-Type", "X-Citta-Confirm"],
            )
    app.add_middleware(DeceptionMiddleware, shield=deception_shield)

    # Expose handles for programmatic/test inspection without breaking encapsulation
    app.state.security = security
    app.state.deception_shield = deception_shield
    app.state.settings_store = settings_store
    app.state.store = store
    app.state.model_manager = model_manager
    app.state.backend_registry = backend_registry
    app.state.audio_pipeline = audio_pipeline
    app.state.speaker_gate = audio_pipeline.speaker_gate
    app.state.asr_router = audio_pipeline.asr_router
    app.state.bootstrap_challenge = bootstrap_challenge_holder

    # ------------------------------------------------------------------
    # Auth Dependencies (Default-Deny)
    # ------------------------------------------------------------------
    def _client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def _extract_bearer(authorization: str | None) -> str | None:
        if not authorization:
            return None
        parts = authorization.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        return parts[1].strip()

    def require_principal(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> DevicePrincipal:
        if not api_limiter.allow(_client_ip(request)):
            raise HTTPException(status_code=429, detail="Rate limit exceeded.")
        token = _extract_bearer(authorization)
        principal = security.verify_bearer_token(token)
        if principal is None:
            raise HTTPException(
                status_code=401,
                detail="Authentication required.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.principal = principal
        return principal

    def require_scope(scope: str):
        def _dep(principal: DevicePrincipal = Depends(require_principal)) -> DevicePrincipal:
            if scope not in principal.scopes and "admin" not in principal.scopes:
                raise HTTPException(status_code=403, detail=f"Token missing required scope '{scope}'.")
            return principal

        return _dep

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        principal: DevicePrincipal | None = getattr(request.state, "principal", None)
        if principal is None:
            raw_token = _extract_bearer(request.headers.get("authorization"))
            if raw_token is not None:
                if not api_limiter.allow(_client_ip(request)):
                    return JSONResponse(
                        status_code=429,
                        content={"detail": "Rate limit exceeded."},
                        headers={"Cache-Control": "no-store"},
                    )
                principal = security.verify_bearer_token(raw_token)
        if principal is not None:
            return JSONResponse(
                status_code=422,
                content={"detail": jsonable_encoder(exc.errors())},
            )
        if request.url.path not in ("/healthz", "/v1/pair/claim"):
            return JSONResponse(
                status_code=401,
                content={"detail": "Authentication required."},
                headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
            )
        if request.url.path == "/v1/pair/claim":
            return JSONResponse(
                status_code=422,
                content={"detail": "Invalid pairing request."},
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid request."},
            headers={"Cache-Control": "no-store"},
        )

    # ------------------------------------------------------------------
    # Public Minimal Health + Rate-Limited One-Time Pairing
    # ------------------------------------------------------------------
    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.post("/v1/pair/claim")
    def pair_claim(req: PairClaimRequest, request: Request):
        ip = _client_ip(request)
        if not pair_limiter.allow(ip):
            raise HTTPException(status_code=429, detail="Too many pairing attempts. Try again later.")
        try:
            raw_token, principal = security.claim_pairing(
                req.code,
                device_name=req.device_name,
                client_key=ip,
            )
        except PairingClaimError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return {
            "token": raw_token,
            "token_id": principal.token_id,
            "device_name": principal.device_name,
            "scopes": sorted(principal.scopes),
            "endpoints": {
                "lan_url": runtime_paths.lan_url,
                "tailscale_url": runtime_paths.tailscale_url,
            },
        }

    # ------------------------------------------------------------------
    # Device Token Management & Pairing Rotation
    # ------------------------------------------------------------------
    @app.post("/v1/pair/rotate")
    def pair_rotate(_principal: DevicePrincipal = Depends(require_scope("admin"))):
        ch = security.create_pairing_challenge(
            lan_url=runtime_paths.lan_url,
            tailscale_url=runtime_paths.tailscale_url,
            tls_spki_pin=runtime_paths.tls_spki_pin,
            scopes=frozenset({"device"}),
        )
        return {
            "session_id": ch.session_id,
            "code": ch.code,
            "qr_uri": ch.qr_uri,
            "expires_at": ch.expires_at,
        }

    @app.get("/v1/security/decoys")
    def list_security_decoys(_principal: DevicePrincipal = Depends(require_scope("admin"))):
        return deception_shield.summary()

    @app.get("/v1/devices")
    def list_devices(_principal: DevicePrincipal = Depends(require_scope("admin"))):
        return {"devices": security.list_devices()}

    @app.post("/v1/devices/tokens")
    def create_scoped_token(
        req: IssueTokenRequest,
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        try:
            raw_token, principal = security.issue_scoped_token(
                device_name=req.device_name,
                scopes=set(req.scopes),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "token": raw_token,
            "token_id": principal.token_id,
            "device_name": principal.device_name,
            "scopes": sorted(principal.scopes),
        }

    @app.delete("/v1/devices/{token_id}")
    def revoke_device(token_id: str, _principal: DevicePrincipal = Depends(require_scope("admin"))):
        if not security.revoke_device(token_id):
            raise HTTPException(status_code=404, detail="Device token not found or already revoked.")
        return {"revoked": True, "token_id": token_id}

    # ------------------------------------------------------------------
    # Node Status & Settings (Redacted Secrets + SSRF Validation)
    # ------------------------------------------------------------------
    @app.get("/v1/status")
    def node_status(principal: DevicePrincipal = Depends(require_principal)):
        cfg = settings_store.get()
        return {
            "version": __version__,
            "releases_url": "https://github.com/TinkeringDao/Citta/releases/latest",
            "node_name": cfg.node_name,
            "owner_name": cfg.owner_name,
            "setup_completed": cfg.setup_completed,
            "principal": {
                "token_id": principal.token_id,
                "device_name": principal.device_name,
                "scopes": sorted(principal.scopes),
            },
            "store": store.stats(),
            "endpoints": {
                "lan_url": runtime_paths.lan_url,
                "tailscale_url": runtime_paths.tailscale_url,
            },
            "active_backends": [b.name for b in backend_registry.active_backends(cfg)],
        }

    @app.get("/v1/settings")
    def get_settings(_principal: DevicePrincipal = Depends(require_principal)):
        return {"settings": settings_store.get_redacted()}

    @app.patch("/v1/settings")
    def patch_settings(
        patch: dict[str, Any],
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        try:
            settings_store.update(patch, resolve_dns=resolve_egress_dns)
        except (ValueError, EgressBlockedError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        updated = settings_store.get()
        if updated.llm_mode == "local" and ("llm_model_id" in patch or "llm_mode" in patch):
            _persist_installed_local_llm(updated.llm_model_id)
        return {"settings": settings_store.get_redacted()}

    # ------------------------------------------------------------------
    # Model Catalog, Hardware Presets, Downloads & Zero-Docker-Sock Reload
    # ------------------------------------------------------------------
    async def _reload_downloaded_model(model: CatalogModel) -> None:
        if model.stage == "embedding":
            await asyncio.to_thread(embedder.try_load, model_manager.model_dir(model))
        elif model.stage in ("asr", "indic_asr", "translation", "voiceprint"):
            await asyncio.to_thread(audio_pipeline.reload_models)
        elif model.stage == "llm" and settings_store.get().llm_model_id == model.id:
            _persist_installed_local_llm(model.id)
            if runtime_paths.llm_supervisor_url:
                await model_manager.reload_llm_supervisor(model.id)

    @app.get("/v1/models/catalog")
    def models_catalog(_principal: DevicePrincipal = Depends(require_principal)):
        return model_manager.list_catalog()

    @app.post("/v1/models/preset")
    async def apply_preset(
        req: PresetApplyRequest,
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        if req.preset_id not in PRESETS_BY_ID:
            raise HTTPException(status_code=404, detail=f"Unknown preset '{req.preset_id}'.")
        preset = PRESETS_BY_ID[req.preset_id]
        patch: dict[str, Any] = {
            "hardware_preset": preset.id,
            "llm_mode": preset.llm_mode,
        }
        for mid in preset.models:
            m = CATALOG_BY_ID[mid]
            if m.stage == "asr":
                patch["asr_model_id"] = mid
            elif m.stage == "indic_asr":
                patch["indic_asr_model_id"] = mid
                if req.indic_language:
                    patch["indic_language"] = req.indic_language
            elif m.stage == "translation":
                patch["translation_model_id"] = mid
            elif m.stage == "embedding":
                patch["embedding_model_id"] = mid
            elif m.stage == "llm":
                patch["llm_model_id"] = mid
        settings_store.update(patch, resolve_dns=resolve_egress_dns)
        if preset.llm_mode == "local" and "llm_model_id" in patch:
            _persist_installed_local_llm(str(patch["llm_model_id"]))
        jobs = []
        if req.start_downloads:
            try:
                for mid in preset.models:
                    m = CATALOG_BY_ID[mid]
                    if m.artifacts and not model_manager.is_installed(m, indic_lang=req.indic_language):
                        jobs.append(
                            model_manager.start_catalog_download(
                                mid,
                                indic_lang=req.indic_language,
                                on_complete=_reload_downloaded_model,
                            ).to_dict()
                        )
            except (ModelSecurityError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"preset": preset.to_dict(), "settings": settings_store.get_redacted(), "jobs": jobs}

    @app.post("/v1/models/download")
    async def download_model(
        req: ModelDownloadRequest,
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        try:
            job = model_manager.start_catalog_download(
                req.model_id,
                indic_lang=req.indic_language,
                on_complete=_reload_downloaded_model,
            )
        except (ModelSecurityError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": job.to_dict()}

    @app.get("/v1/models/jobs")
    def list_model_jobs(_principal: DevicePrincipal = Depends(require_principal)):
        return {"jobs": model_manager.list_jobs()}

    @app.get("/v1/models/jobs/{job_id}")
    def get_model_job(job_id: str, _principal: DevicePrincipal = Depends(require_principal)):
        job = model_manager.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Download job not found.")
        return {"job": job}

    @app.post("/v1/models/activate")
    async def activate_model(
        req: ModelActivateRequest,
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        if req.model_id not in CATALOG_BY_ID:
            raise HTTPException(status_code=404, detail=f"Unknown catalog model '{req.model_id}'.")
        model = CATALOG_BY_ID[req.model_id]
        field_map = {
            "asr": "asr_model_id",
            "indic_asr": "indic_asr_model_id",
            "translation": "translation_model_id",
            "embedding": "embedding_model_id",
            "llm": "llm_model_id",
        }
        if model.stage in field_map:
            settings_store.update({field_map[model.stage]: model.id}, resolve_dns=resolve_egress_dns)
        reload_info: dict[str, Any] = {"reloaded": True}
        if model.stage == "embedding":
            embedder.try_load(model_manager.model_dir(model))
            reload_info["embedding_backend"] = embedder.backend_name
        elif model.stage in ("asr", "indic_asr", "translation", "voiceprint"):
            reload_info["audio"] = audio_pipeline.reload_models()
        elif model.stage == "llm":
            _persist_installed_local_llm(model.id)
            if runtime_paths.llm_supervisor_url:
                try:
                    reload_info["supervisor"] = await model_manager.reload_llm_supervisor(model.id)
                except Exception as exc:
                    reload_info["supervisor"] = {"ok": False, "error": str(exc)}
        return {"activated": model.id, "stage": model.stage, "reload": reload_info}

    @app.delete("/v1/models/{model_id}")
    def delete_model(model_id: str, _principal: DevicePrincipal = Depends(require_scope("admin"))):
        try:
            deleted = model_manager.delete_model(model_id)
        except ModelSecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"deleted": deleted, "model_id": model_id}

    # ------------------------------------------------------------------
    # Pluggable Memory Backends & Data Export
    # ------------------------------------------------------------------
    @app.get("/v1/memory/backends")
    def memory_backends_status(_principal: DevicePrincipal = Depends(require_principal)):
        cfg = settings_store.get()
        return {
            "default_embedded": {
                "name": "sqlite-vec",
                "active": True,
                "sqlite_vec_native": store.sqlite_vec_enabled,
                "embedding_backend": embedder.backend_name,
            },
            "optional": {
                "hindsight": {
                    "enabled": cfg.hindsight_enabled,
                    "endpoint": cfg.hindsight_endpoint,
                    "namespace": cfg.hindsight_namespace,
                },
                "qdrant": {"enabled": cfg.qdrant_enabled, "url": cfg.qdrant_url, "collection": cfg.qdrant_collection},
                "webhook": {"enabled": cfg.webhook_enabled, "url": cfg.webhook_url, "signed": bool(cfg.webhook_secret)},
                "mcp_server": {"enabled": True, "endpoint": "/mcp"},
            },
        }

    @app.post("/v1/memory/backends/test")
    async def test_memory_backends(_principal: DevicePrincipal = Depends(require_scope("admin"))):
        cfg = settings_store.get()
        results = []
        for backend in backend_registry.active_backends(cfg):
            try:
                results.append(await backend.health())
            except Exception as exc:
                results.append({"backend": backend.name, "ok": False, "error": str(exc)})
        return {"results": results}

    @app.get("/v1/export/json")
    def export_json(_principal: DevicePrincipal = Depends(require_principal)):
        return store.export_json()

    @app.get("/v1/export/markdown")
    def export_markdown(_principal: DevicePrincipal = Depends(require_principal)):
        return PlainTextResponse(store.export_markdown(), media_type="text/markdown; charset=utf-8")

    # ------------------------------------------------------------------
    # Episodes, Memories, Recall, Todos, Waiting-On & Voiceprint
    # ------------------------------------------------------------------
    @app.post("/v1/episodes")
    async def create_episode(
        req: EpisodeCreateRequest,
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        cfg = settings_store.get()
        accepted_tasks, rejected_tasks = store.get_task_feedback_examples()
        ext = await extract_with_llm(
            req.transcript,
            settings=cfg,
            local_llm_url=local_llm_url,
            allow_private_egress=runtime_paths.allow_private_egress,
            speaker=req.speaker,
            english_reading=req.english_reading,
            accepted_tasks=accepted_tasks,
            rejected_tasks=rejected_tasks,
        )
        ep = store.add_episode(
            transcript=req.transcript,
            english_reading=req.english_reading,
            summary=ext.summary,
            language=req.language,
            source=req.source,
            speakers=[req.speaker],
        )
        created_memories = []
        for m in ext.memories:
            mem, embedding = store.add_memory_with_embedding(
                content=m["content"],
                category=m.get("category", "fact"),
                speaker=req.speaker,
                episode_id=ep["id"],
            )
            created_memories.append(mem)
            await backend_registry.sync_memory_all(cfg, mem, embedding=embedding)
        created_todos = [
            store.add_todo(
                title=t["title"],
                owner_name=t.get("owner_name", cfg.owner_name),
                due_hint=t.get("due_hint", ""),
                source_quote=t.get("source_quote", ""),
                episode_id=ep["id"],
            )
            for t in ext.todos
        ]
        created_waiting = [
            store.add_waiting_on(
                person=w["person"],
                item=w["item"],
                source_quote=w.get("source_quote", ""),
                episode_id=ep["id"],
            )
            for w in ext.waiting_on
        ]
        await backend_registry.sync_episode_all(cfg, ep)
        return {
            "episode": ep,
            "memories": created_memories,
            "todos": created_todos,
            "waiting_on": created_waiting,
            "wake_command": ext.wake_command,
        }

    @app.get("/v1/episodes")
    def list_episodes(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        return {"episodes": store.list_episodes(limit=limit, offset=offset)}

    @app.get("/v1/episodes/{episode_id}/export")
    async def export_episode(
        episode_id: str = ApiPath(..., min_length=1, max_length=64),
        format: str = Query(default="md", max_length=16),
        include: str = Query(default="both", max_length=16),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        detail = store.get_episode_detail(episode_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Episode not found.")
        try:
            payload, media_type, filename = await asyncio.to_thread(
                export_episode_bytes,
                detail,
                fmt=format,
                include=include,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=payload,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/v1/memories")
    async def create_memory(
        req: MemoryCreateRequest,
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        cfg = settings_store.get()
        mem, embedding = store.add_memory_with_embedding(
            content=req.content,
            category=req.category,
            speaker=req.speaker,
        )
        sync_results = await backend_registry.sync_memory_all(cfg, mem, embedding=embedding)
        return {"memory": mem, "sync": sync_results}

    @app.get("/v1/memories")
    def list_memories(
        q: str = Query(default="", max_length=500),
        since: str | None = Query(default=None, max_length=64),
        until: str | None = Query(default=None, max_length=64),
        window: str | None = Query(default=None, pattern="^(1h|6h|24h|7d)$"),
        speaker: str | None = Query(default=None, max_length=64),
        source_device: str | None = Query(default=None, max_length=64),
        order: str = Query(default="desc", pattern="^(asc|desc)$"),
        cursor: str | None = Query(default=None, max_length=256),
        limit: int = Query(default=50, ge=1, le=200),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        if q.strip():
            return {"memories": store.search_memories(q, limit=min(limit, 50)), "next_cursor": None}
        since_dt = _parse_timestamp_param(since)
        until_dt = _parse_timestamp_param(until)
        if window and since_dt is None:
            anchor = until_dt or datetime.now(UTC)
            since_dt = anchor - timedelta(seconds=_WINDOW_SECONDS[window])
        try:
            items, next_cursor = store.browse_memories(
                since_utc=since_dt.isoformat() if since_dt else None,
                until_utc=until_dt.isoformat() if until_dt else None,
                speaker=speaker,
                source_device=source_device,
                limit=limit,
                order=order,
                cursor=cursor,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"memories": items, "next_cursor": next_cursor}

    @app.get("/v1/memories/summary")
    def memories_summary(
        window: str = Query(default="6h", pattern="^(1h|6h|24h|7d)$"),
        bucket: str | None = Query(default=None, pattern="^(5m|15m|30m|1h|6h|1d)$"),
        since: str | None = Query(default=None, max_length=64),
        until: str | None = Query(default=None, max_length=64),
        speaker: str | None = Query(default=None, max_length=64),
        source_device: str | None = Query(default=None, max_length=64),
        gap_minutes: int | None = Query(default=None, ge=1, le=10080),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        until_dt = _parse_timestamp_param(until) or datetime.now(UTC)
        since_dt = _parse_timestamp_param(since) or (until_dt - timedelta(seconds=_WINDOW_SECONDS[window]))
        bucket_key = bucket or _DEFAULT_BUCKET_FOR_WINDOW[window]
        try:
            return store.summarize_memory_buckets(
                since_dt=since_dt,
                until_dt=until_dt,
                bucket_seconds=_BUCKET_SECONDS[bucket_key],
                speaker=speaker,
                source_device=source_device,
                gap_minutes=gap_minutes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/v1/speakers")
    def list_speakers(_principal: DevicePrincipal = Depends(require_principal)):
        return {"speakers": store.list_speakers()}

    @app.get("/v1/speakers/{speaker_name}/episodes")
    def speaker_dossier(
        speaker_name: str = ApiPath(..., min_length=1, max_length=64),
        limit: int = Query(default=50, ge=1, le=200),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        try:
            return store.get_speaker_dossier(speaker_name, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/speakers/rename")
    def rename_speaker(
        req: SpeakerRenameRequest,
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        try:
            return store.rename_speaker(req.old_name, req.new_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/ask")
    async def ask_citta(req: AskRequest, _principal: DevicePrincipal = Depends(require_principal)):
        cfg = settings_store.get()
        hits = store.search_memories(req.question, limit=req.limit)
        answer, used_llm = await synthesize_ask_answer(
            req.question,
            hits,
            settings=cfg,
            local_llm_url=local_llm_url,
            allow_private_egress=runtime_paths.allow_private_egress,
            resolve_dns=resolve_egress_dns,
        )
        return {"question": req.question, "answer": answer, "sources": hits, "used_llm": used_llm}

    @app.get("/v1/todos")
    def list_todos(
        status: str | None = Query(default=None, pattern="^(open|done|dismissed)$"),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        return {"todos": store.list_todos(status=status)}

    @app.post("/v1/todos")
    def create_todo(req: TodoCreateRequest, _principal: DevicePrincipal = Depends(require_principal)):
        cfg = settings_store.get()
        todo = store.add_todo(
            title=req.title,
            owner_name=cfg.owner_name,
            due_hint=req.due_hint,
            source_quote=req.source_quote,
        )
        return {"todo": todo}

    @app.patch("/v1/todos/{todo_id}")
    def update_todo(
        todo_id: str,
        req: TodoStatusRequest,
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        if not store.update_todo_status(todo_id, req.status):
            raise HTTPException(status_code=404, detail="Todo not found.")
        return {"updated": True, "id": todo_id, "status": req.status}

    @app.get("/v1/waiting-on")
    def list_waiting_on(_principal: DevicePrincipal = Depends(require_principal)):
        return {"waiting_on": store.list_waiting_on(status="open")}

    @app.get("/v1/voiceprint")
    def voiceprint_status(_principal: DevicePrincipal = Depends(require_principal)):
        return {"voiceprints": store.get_voiceprint_status()}

    @app.post("/v1/voiceprint/enroll")
    async def enroll_voiceprint(
        file: UploadFile = File(...),
        speaker_name: str = Query(default="", max_length=64),
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        raw = await _read_bounded_upload(file, MAX_UPLOAD_BYTES)
        if len(raw) < 3200:
            raise HTTPException(status_code=400, detail="Audio clip too short for voiceprint enrollment.")
        cfg = settings_store.get()
        name = (speaker_name or cfg.owner_name).strip()[:64] or cfg.owner_name
        try:
            pcm, _fmt = decode_audio_bytes(raw)
            enrollment = audio_pipeline.speaker_gate.enroll_from_pcm(pcm, name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Could not decode audio clip for voiceprint enrollment.") from exc
        store.save_voiceprint(enrollment.speaker_name, enrollment.embedding, enrollment.sample_seconds)
        return {
            "enrolled": True,
            "speaker_name": enrollment.speaker_name,
            "sample_seconds": enrollment.sample_seconds,
            "backend": enrollment.backend,
            "embedding_dim": int(enrollment.embedding.size),
        }

    # ------------------------------------------------------------------
    # Bounded Audio Upload, Gen-3 SD Ring Custody & Authenticated WebSocket
    # ------------------------------------------------------------------
    async def _read_bounded_upload(upload: UploadFile, max_bytes: int) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await upload.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(status_code=413, detail=f"Upload exceeds {max_bytes} byte limit.")
            chunks.append(chunk)
        return b"".join(chunks)

    @app.post("/v1/audio/ingest")
    async def ingest_audio(
        file: UploadFile = File(...),
        source: str = Query(default="phone_mic", pattern="^(omi_ble|omi_sd|phone_mic)$"),
        audio_format: str = Query(default="", pattern="^(|wav|pcm16|pcm|opus)$"),
        lang_hint: str = Query(default="", max_length=16),
        bookmarked: bool = Query(default=False),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        raw = await _read_bounded_upload(file, MAX_UPLOAD_BYTES)
        result = await audio_pipeline.process_audio_bytes(
            raw,
            source=source,
            format_hint=audio_format,
            lang_hint=lang_hint or None,
            is_bookmarked=bookmarked,
        )
        return {
            "accepted": True,
            "source": source,
            "bytes_received": len(raw),
            **result.to_dict(),
        }

    @app.post("/v1/audio/ring-batch")
    async def ingest_ring_batch(
        req: RingBatchRequest,
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        total_records = len(req.records_b64) + len(req.records_hex)
        if req.start_seq is not None and req.end_seq is not None:
            eff_start_seq = req.start_seq
            eff_end_seq = req.end_seq
        elif req.new_read_seq is not None:
            eff_end_seq = req.new_read_seq
            eff_start_seq = (
                req.start_seq
                if req.start_seq is not None
                else max(0, eff_end_seq - total_records)
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="Ring batch requires either (start_seq, end_seq) or new_read_seq.",
            )

        if eff_end_seq < eff_start_seq:
            raise HTTPException(status_code=400, detail="end_seq must be greater than or equal to start_seq.")
        if (eff_end_seq - eff_start_seq) > 10_000:
            raise HTTPException(
                status_code=400,
                detail="Ring batch sequence span exceeds maximum allowed range (10000).",
            )

        opus_frames: list[bytes] = []
        button_markers: list[int] = []
        timestamps: list[int] = []
        total_decoded_bytes = 0

        def _account_bytes(raw_bytes: bytes) -> bytes:
            nonlocal total_decoded_bytes
            total_decoded_bytes += len(raw_bytes)
            if total_decoded_bytes > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Ring batch exceeds {MAX_UPLOAD_BYTES} byte limit.",
                )
            return raw_bytes

        def _decode_b64_item(b64_val: str) -> bytes:
            try:
                decoded = base64.b64decode(b64_val.strip(), validate=True)
            except (binascii.Error, ValueError) as exc:
                raise HTTPException(status_code=400, detail="Invalid base64 payload in ring batch.") from exc
            return _account_bytes(decoded)

        def _decode_hex_item(hex_val: str) -> bytes:
            try:
                decoded = bytes.fromhex(hex_val.strip())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid hex payload in ring batch.") from exc
            return _account_bytes(decoded)

        def _consume_record_bytes(raw_rec: bytes) -> None:
            if not raw_rec:
                return
            if len(raw_rec) in (RING_RECORD_BYTES, RING_RECORD_BYTES + 1):
                try:
                    unpacked = unpack_ring_record(
                        raw_rec,
                        connect_utc=req.connect_utc,
                        current_uptime_sec=req.current_uptime_sec,
                        fallback_anchor_utc=req.fallback_anchor_utc,
                    )
                    opus_frames.extend(unpacked.opus_frames)
                    button_markers.extend(unpacked.button_markers)
                    if unpacked.timestamp_utc > 0:
                        timestamps.append(unpacked.timestamp_utc)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            else:
                opus_frames.append(raw_rec)

        for raw_b64 in req.records_b64:
            _consume_record_bytes(_decode_b64_item(raw_b64))

        for raw_hex in req.records_hex:
            _consume_record_bytes(_decode_hex_item(raw_hex))

        for frame_b64 in req.opus_frames_b64:
            frame_bytes = _decode_b64_item(frame_b64)
            if frame_bytes:
                opus_frames.append(frame_bytes)

        claimed, existing = store.claim_ring_batch(
            ring_id=req.ring_id,
            start_seq=eff_start_seq,
            end_seq=eff_end_seq,
            device_id=req.device_id,
            frame_count=len(opus_frames),
        )
        if not claimed:
            return {
                "accepted": True,
                "deduplicated": True,
                "status": "duplicate",
                "device_id": req.device_id,
                "ring_id": req.ring_id,
                "start_seq": eff_start_seq,
                "end_seq": eff_end_seq,
                "existing_episode_id": existing["episode_id"] if existing else None,
                "existing_status": existing["status"] if existing else "duplicate",
            }

        started_at = float(min(timestamps)) if timestamps else None
        ended_at = float(max(timestamps)) if timestamps else None
        try:
            result = await audio_pipeline.process_opus_frames(
                opus_frames,
                source="omi_sd",
                started_at=started_at,
                ended_at=ended_at,
                lang_hint=req.lang_hint or None,
                is_bookmarked=bool(button_markers),
                metadata={
                    "device_id": req.device_id,
                    "ring_id": req.ring_id,
                    "start_seq": eff_start_seq,
                    "end_seq": eff_end_seq,
                    "firmware_revision": req.firmware_revision,
                    "button_markers": button_markers,
                },
            )
        except Exception:
            store.release_ring_batch(req.ring_id, eff_start_seq, eff_end_seq)
            raise

        store.finalize_ring_batch(
            ring_id=req.ring_id,
            start_seq=eff_start_seq,
            end_seq=eff_end_seq,
            episode_id=result.episode["id"] if result.episode else None,
            status=result.status,
            frame_count=len(opus_frames),
        )
        return {
            "accepted": True,
            "deduplicated": False,
            "device_id": req.device_id,
            "ring_id": req.ring_id,
            "start_seq": eff_start_seq,
            "end_seq": eff_end_seq,
            "frames_received": len(opus_frames),
            "button_markers": button_markers,
            **result.to_dict(),
        }

    @app.websocket("/v1/audio/stream")
    async def audio_stream_ws(ws: WebSocket):
        # Auth strictly via Authorization header or Sec-WebSocket-Protocol (never query-string token!)
        token = _extract_bearer(ws.headers.get("authorization"))
        selected_subproto = None
        if not token:
            proto_hdr = ws.headers.get("sec-websocket-protocol", "")
            for proto in (p.strip() for p in proto_hdr.split(",")):
                if proto.startswith("citta.bearer."):
                    token = proto.removeprefix("citta.bearer.")
                    selected_subproto = proto
                    break
        principal = security.verify_bearer_token(token)
        if principal is None:
            if deception_shield.is_honey_token(token):
                deception_shield.record_event(
                    "honey_token_replay",
                    ws.client.host if ws.client else "unknown",
                    "WS",
                    "/v1/audio/stream",
                    ws.headers.get("user-agent", ""),
                )
            await ws.close(code=4401, reason="Unauthorized")
            return

        with ws_lock:
            if active_ws_count["count"] >= MAX_CONCURRENT_WS:
                await ws.close(code=4429, reason="Too many concurrent streams")
                return
            active_ws_count["count"] += 1

        assembler = OmiPacketAssembler()
        buffered_frames: list[AssembledOpusFrame] = []
        buffered_bytes = 0
        stream_bookmarked = False

        try:
            await ws.accept(subprotocol=selected_subproto)
            frames = 0
            total_bytes = 0
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                data = msg.get("bytes")
                if data is not None:
                    if len(data) > MAX_WS_FRAME_BYTES:
                        await ws.close(code=1009, reason="Frame exceeds 64 KB cap")
                        break
                    frames += 1
                    total_bytes += len(data)
                    if len(data) >= 3:
                        emitted = assembler.push(data, now_ms=int(time.time() * 1000))
                        for frame in emitted:
                            if buffered_bytes + len(frame.payload) <= MAX_UPLOAD_BYTES:
                                buffered_frames.append(frame)
                                buffered_bytes += len(frame.payload)
                    if frames % 25 == 0:
                        await ws.send_json(
                            {
                                "ack_frames": frames,
                                "assembled_frames": len(buffered_frames),
                                "bytes": total_bytes,
                            }
                        )
                elif msg.get("text") is not None:
                    text = msg["text"]
                    if len(text) > 4096:
                        await ws.close(code=1009, reason="Control message too large")
                        break
                    stripped = text.strip()
                    if stripped == "ping":
                        await ws.send_json({"pong": True, "ts": int(time.time())})
                        continue
                    ctrl = _parse_ws_control(stripped) if stripped.startswith("{") else None
                    if stripped == "flush" or (
                        ctrl is not None and str(ctrl.get("action", "")).strip().lower() == "flush"
                    ):
                        buffered_frames.extend(assembler.flush())
                        res = await audio_pipeline.process_opus_frames(
                            buffered_frames,
                            source="omi_ble",
                            is_bookmarked=stream_bookmarked,
                        )
                        buffered_frames.clear()
                        buffered_bytes = 0
                        stream_bookmarked = False
                        await ws.send_json({"flushed": True, **res.to_dict()})
                    elif ctrl is not None and ctrl.get("type") == "button_event":
                        ev_code = int(ctrl.get("event_code", 0) or 0)
                        if ev_code in (1, 2):
                            stream_bookmarked = True
                        await ws.send_json({"ack_button_event": ev_code, "bookmarked": ev_code in (1, 2)})
                    elif ctrl is not None and ctrl.get("type") == "telemetry":
                        now_ts = int(time.time())
                        try:
                            telemetry_ledger.ingest_snapshot(ctrl, ts_utc=now_ts, source="phone_relay")
                        except Exception as exc:
                            logger.debug("Ignoring malformed WS telemetry snapshot: %s", exc)
                        await ws.send_json({"ack_telemetry": True, "ts": now_ts})
        except WebSocketDisconnect:
            pass
        finally:
            try:
                telemetry_ledger.record_disconnect(ts_utc=int(time.time()), source="phone_relay")
            except Exception as exc:
                logger.debug("Telemetry disconnect record skipped: %s", exc)
            with ws_lock:
                active_ws_count["count"] = max(0, active_ws_count["count"] - 1)

    @app.get("/v1/ble/telemetry")
    def get_ble_telemetry(
        hours: int = Query(default=24, ge=1, le=168),
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        return telemetry_ledger.get_summary(hours=hours)

    @app.post("/v1/ble/telemetry")
    async def ingest_ble_telemetry(
        request: Request,
        _principal: DevicePrincipal = Depends(require_scope("ingest")),
    ):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("Telemetry payload must be a JSON object")
            ts_val = int(body["ts_utc"]) if body.get("ts_utc") is not None else int(time.time())
            source = str(body.get("source") or "phone_relay")
            last_known = telemetry_ledger.ingest_snapshot(body, ts_utc=ts_val, source=source)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid telemetry payload: {exc}") from exc
        return {"status": "ok", "last_known": last_known}

    # ------------------------------------------------------------------
    # Interactive Feature Explorer Sandbox (100% Read-Only / Zero DB Pollution)
    # ------------------------------------------------------------------
    @app.post("/v1/sandbox/run")
    def run_feature_sandbox(
        req: SandboxTestRequest,
        _principal: DevicePrincipal = Depends(require_principal),
    ):
        """Interactive mini-sandbox powering the Android Feature Explorer.
        Executes real parsing/extraction/search logic without writing to SQLite.
        """
        cfg = settings_store.get()
        feat = req.feature.strip().lower()
        if feat == "wake_command":
            sample = req.sample_text.strip() or "Hey Citta, remind me to renew the passport next Tuesday"
            ext = extract_deterministic(sample, owner_name=cfg.owner_name, wake_phrases=cfg.wake_phrases)
            return {
                "feature": feat,
                "persisted": False,
                "input": sample,
                "wake_command": ext.wake_command,
                "extracted_todos": ext.todos,
                "explanation": "Wake commands trigger instant grounded Todo creation without cloud round-trips.",
            }
        if feat == "action_items":
            sample = (
                req.sample_text.strip()
                or "Remind me to send the invoice before Friday. Alex promised to send the final CAD drawing."
            )
            ext = extract_deterministic(sample, owner_name=cfg.owner_name, wake_phrases=cfg.wake_phrases)
            return {
                "feature": feat,
                "persisted": False,
                "input": sample,
                "todos": ext.todos,
                "waiting_on": ext.waiting_on,
                "explanation": "Separates commitments you own (Todos) from follow-ups owed by others (Waiting-On).",
            }
        if feat == "ask_recall":
            query = req.sample_text.strip() or "passport renewal"
            live_hits = store.search_memories(query, limit=3)
            return {
                "feature": feat,
                "persisted": False,
                "query": query,
                "live_matches": live_hits,
                "pipeline": ["FTS5 exact", "German umlaut fold", "384-dim multilingual-e5-small vector", "4-way RRF"],
                "explanation": "Combines keyword and multilingual semantic search locally in ~15 ms.",
            }
        if feat == "ble_custody":
            return {
                "feature": feat,
                "persisted": False,
                "tiers": [
                    {"tier": 1, "name": "Live BLE Opus Stream", "detail": "Real-time audio frames while pendant is within Bluetooth range."},
                    {"tier": 2, "name": "Gen-3 SD Ring Custody", "detail": "Offline recordings buffer safely on the Omi CV1 SD card until acknowledged."},
                    {"tier": 3, "name": "Dual LAN & Tailscale Failover", "detail": "Prefers local LAN at home and switches automatically to Tailscale HTTPS away."},
                ],
                "explanation": "Zero-loss capture ensures disconnected walks never drop spoken context.",
            }
        if feat == "models_memory":
            return {
                "feature": feat,
                "persisted": False,
                "active_preset": cfg.hardware_preset,
                "asr_model": cfg.asr_model_id,
                "llm_mode": cfg.llm_mode,
                "memory_default": "Embedded SQLite + FTS5 + sqlite-vec",
                "optional_sinks": [b.name for b in backend_registry.active_backends(cfg)],
                "explanation": "Every speech, LLM, and external memory stage is modular and hot-swappable from the app.",
            }
        raise HTTPException(status_code=404, detail=f"Unknown sandbox feature '{req.feature}'.")

    # ------------------------------------------------------------------
    # Destructive Endpoint (Admin Scope + Explicit Confirmation Header)
    # ------------------------------------------------------------------
    @app.post("/v1/system/clear-all")
    def clear_all_system_data(
        x_citta_confirm: str | None = Header(default=None),
        _principal: DevicePrincipal = Depends(require_scope("admin")),
    ):
        if x_citta_confirm != "CLEAR_ALL_DATA":
            raise HTTPException(
                status_code=400,
                detail="Destructive action requires header 'X-Citta-Confirm: CLEAR_ALL_DATA'.",
            )
        store.clear_all_data()
        return {"cleared": True}

    # ------------------------------------------------------------------
    # Built-In Authenticated MCP Endpoint (Streamable HTTP JSON-RPC 2.0)
    # ------------------------------------------------------------------
    @app.post("/mcp")
    async def mcp_endpoint(
        request: Request,
        _principal: DevicePrincipal = Depends(require_scope("mcp")),
    ):
        if not mcp_limiter.allow(f"mcp:{_principal.token_id}"):
            deception_shield.record_event(
                "mcp_burst_throttled",
                _client_ip(request),
                "POST",
                "/mcp",
                request.headers.get("user-agent", ""),
            )
            raise HTTPException(status_code=429, detail="MCP rate limit exceeded.")
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON-RPC payload.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON-RPC payload must be an object.")
        return handle_mcp_request(store, body)

    return app


def main() -> None:
    logging.basicConfig(level=os.getenv("CITTA_LOG_LEVEL", "INFO"))
    host = os.getenv("CITTA_HOST", "0.0.0.0")
    port = int(os.getenv("CITTA_PORT", "8000"))
    enable_mdns = os.getenv("CITTA_ENABLE_MDNS", "true").strip().lower() in {"1", "true", "yes"}
    app = create_app(enable_mdns=enable_mdns)
    uvicorn.run(app, host=host, port=port, server_header=False, proxy_headers=False)


if __name__ == "__main__":
    main()
