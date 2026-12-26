"""Runtime SQLite-backed settings store for Citta Node.

Zero hardcoded personal names, LAN IPs, or secrets. Mutable owner preferences
(owner_name, spoken languages, active models, BYOK endpoints, memory backend
configuration) are managed directly from the Citta app and redacted on read.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from citta.security import validate_egress_url

_TLS_SPKI_PIN_RE = re.compile(r"sha256/[A-Za-z0-9+/]{43}=")

SECRET_KEYS = frozenset(
    {
        "llm_api_key",
        "stt_api_key",
        "hindsight_api_key",
        "qdrant_api_key",
        "webhook_secret",
    }
)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def redact_secret(value: str | None) -> dict[str, Any]:
    """Never return stored secret values over HTTP; expose only presence + masked hint."""
    clean = (value or "").strip()
    if not clean:
        return {"configured": False, "hint": ""}
    if len(clean) <= 8:
        return {"configured": True, "hint": "****"}
    return {"configured": True, "hint": f"{clean[:3]}...{clean[-4:]}"}


def _parse_deception_delay_ms(raw: str | None) -> tuple[float, float]:
    clean = (raw if raw is not None else "650,1650").strip() or "650,1650"
    if clean in {"0", "0,0"}:
        return (0.0, 0.0)
    parts = [p.strip() for p in clean.split(",")]
    if len(parts) == 1:
        min_ms = max_ms = float(parts[0])
    elif len(parts) == 2:
        min_ms = float(parts[0])
        max_ms = float(parts[1])
    else:
        raise ValueError("CITTA_DECEPTION_DELAY_MS must be '<ms>' or '<min_ms>,<max_ms>'")
    if math.isnan(min_ms) or math.isnan(max_ms):
        raise ValueError("CITTA_DECEPTION_DELAY_MS must not be NaN")
    low_s = min(5.0, max(0.0, min_ms / 1000.0))
    high_s = min(5.0, max(0.0, max_ms / 1000.0))
    return (min(low_s, high_s), max(low_s, high_s))


class RuntimePaths(BaseModel):
    data_dir: Path
    db_path: Path
    models_dir: Path
    allow_private_egress: bool = False
    allow_custom_model_urls: bool = False
    allow_unpinned_models: bool = False
    lan_url: str = ""
    tailscale_url: str = ""
    llm_supervisor_url: str = ""
    llm_supervisor_secret: str = ""
    tls_spki_pin: str = ""
    deception_delay_bounds: tuple[float, float] = (0.0, 0.0)

    @field_validator("tls_spki_pin")
    @classmethod
    def _validate_tls_spki_pin(cls, value: str) -> str:
        clean = (value or "").strip()
        if clean and not _TLS_SPKI_PIN_RE.fullmatch(clean):
            raise ValueError("CITTA_TLS_SPKI_PIN must be 'sha256/<44-char-base64>'")
        return clean

    @classmethod
    def from_env(cls, data_dir: Path | str | None = None) -> RuntimePaths:
        base = Path(data_dir or os.getenv("CITTA_DATA_DIR", "./data")).resolve()
        models = Path(os.getenv("CITTA_MODELS_DIR", str(base / "models"))).resolve()
        db = Path(os.getenv("CITTA_DB_PATH", str(base / "citta.db"))).resolve()
        tls_pin = os.getenv("CITTA_TLS_SPKI_PIN", "").strip()
        if tls_pin and not _TLS_SPKI_PIN_RE.fullmatch(tls_pin):
            raise ValueError("CITTA_TLS_SPKI_PIN must be 'sha256/<44-char-base64>'")
        delay_bounds = _parse_deception_delay_ms(os.getenv("CITTA_DECEPTION_DELAY_MS", "650,1650"))
        return cls(
            data_dir=base,
            db_path=db,
            models_dir=models,
            allow_private_egress=_env_bool("CITTA_ALLOW_PRIVATE_EGRESS", False),
            allow_custom_model_urls=_env_bool("CITTA_ALLOW_CUSTOM_MODEL_URLS", False),
            allow_unpinned_models=_env_bool("CITTA_ALLOW_UNPINNED_MODELS", False),
            lan_url=os.getenv("CITTA_LAN_URL", "").strip(),
            tailscale_url=os.getenv("CITTA_TAILSCALE_URL", "").strip(),
            llm_supervisor_url=os.getenv("CITTA_LLM_SUPERVISOR_URL", "").strip(),
            llm_supervisor_secret=os.getenv("CITTA_LLM_SUPERVISOR_SECRET", "").strip(),
            tls_spki_pin=tls_pin,
            deception_delay_bounds=delay_bounds,
        )


class NodeSettings(BaseModel):
    """Owner-configurable runtime configuration for a Citta Node."""

    owner_name: str = Field(default="Owner", min_length=1, max_length=64)
    node_name: str = Field(default="Citta Node", min_length=1, max_length=64)
    setup_completed: bool = False
    languages: list[str] = Field(default_factory=lambda: ["en"])
    hardware_preset: str = "lite-cpu"

    # Model selection (changeable from app)
    asr_model_id: str = "parakeet-tdt-0.6b-v3-int8"
    indic_asr_model_id: str = ""
    indic_language: str = ""
    translation_model_id: str = ""
    embedding_model_id: str = "multilingual-e5-small-int8"
    llm_mode: str = "local"  # local | byok | disabled
    llm_model_id: str = "gemma-4-e2b-q4"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_byok_model: str = ""
    stt_mode: str = "local"  # local | byok
    stt_base_url: str = ""
    stt_api_key: str = ""

    # Wake commands
    wake_phrases: list[str] = Field(default_factory=lambda: ["citta", "hey citta", "ok citta"])

    # Pluggable external memory backends (embedded SQLite + sqlite-vec is always active)
    hindsight_enabled: bool = False
    hindsight_endpoint: str = ""
    hindsight_namespace: str = "citta"
    hindsight_api_key: str = ""

    qdrant_enabled: bool = False
    qdrant_url: str = ""
    qdrant_collection: str = "citta_memories"
    qdrant_api_key: str = ""

    webhook_enabled: bool = False
    webhook_url: str = ""
    webhook_secret: str = ""

    # UI preferences synced across owner devices (optional)
    default_theme: str = "oled-matte"


URL_SETTINGS_FIELDS = (
    "llm_base_url",
    "stt_base_url",
    "hindsight_endpoint",
    "qdrant_url",
    "webhook_url",
)


class SettingsStore:
    """Thread-safe SQLite settings store with SSRF validation on outbound URLs."""

    def __init__(self, db_path: Path | str, *, allow_private_egress: bool = False) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.allow_private_egress = allow_private_egress
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS node_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )

    def get(self) -> NodeSettings:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM node_settings").fetchall()
        data: dict[str, Any] = {}
        for row in rows:
            if row["key"] in NodeSettings.model_fields:
                try:
                    data[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    continue
        return NodeSettings(**data)

    def get_redacted(self) -> dict[str, Any]:
        """Return API-safe settings dict with all secrets replaced by presence/hint objects."""
        raw = self.get().model_dump()
        for key in SECRET_KEYS:
            raw[key] = redact_secret(raw.get(key))
        return raw

    def update(self, patch: dict[str, Any], *, resolve_dns: bool = True) -> NodeSettings:
        """Validate and persist a partial settings update."""
        unknown = set(patch.keys()) - set(NodeSettings.model_fields.keys())
        if unknown:
            raise ValueError(f"Unknown settings fields: {sorted(unknown)}")

        for url_field in URL_SETTINGS_FIELDS:
            if url_field in patch:
                val = (patch[url_field] or "").strip()
                if val:
                    validate_egress_url(
                        val,
                        allow_private=self.allow_private_egress,
                        resolve_dns=resolve_dns,
                    )
                patch[url_field] = val

        with self._lock:
            current = self.get().model_dump()
            written_keys: list[str] = []
            for k, v in patch.items():
                # Preserve existing secret if client submits None or redaction dict
                if k in SECRET_KEYS and (v is None or isinstance(v, dict)):
                    continue
                current[k] = v
                written_keys.append(k)
            validated = NodeSettings(**current)
            validated_dump = validated.model_dump()
            now = time.time()
            with self._connect() as conn:
                for k in written_keys:
                    conn.execute(
                        """
                        INSERT INTO node_settings (key, value_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                        """,
                        (k, json.dumps(validated_dump[k]), now),
                    )
            return validated
