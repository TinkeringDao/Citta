"""Zero-account QR Device Pairing and Argon2id-hashed scoped Bearer Device Tokens."""

from __future__ import annotations

import hmac
import io
import json
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import segno
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

VALID_SCOPES = frozenset({"device", "admin", "mcp"})
TOKEN_PREFIX = "citta_"
_TLS_SPKI_PIN_RE = re.compile(r"^sha256/[A-Za-z0-9+/]{43}=$")


def validate_tls_spki_pin(value: str) -> str:
    """Validate and strip an optional TLS SPKI SHA-256 pin ('sha256/<44-char-base64>')."""
    clean = (value or "").strip()
    if not clean:
        return ""
    if not _TLS_SPKI_PIN_RE.fullmatch(clean):
        raise ValueError("TLS SPKI pin must match 'sha256/<44-char-base64>'.")
    return clean


class PairingClaimError(ValueError):
    """Raised when a pairing secret is invalid, expired, already used, or locked out."""


@dataclass(frozen=True)
class DevicePrincipal:
    token_id: str
    device_name: str
    scopes: frozenset[str]


@dataclass(frozen=True)
class PairingChallenge:
    session_id: str
    code: str
    expires_at: float
    qr_uri: str


class SecurityManager:
    """Owns zero-account pairing ceremonies and revocable Argon2id-hashed Device Tokens."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        pairing_ttl_seconds: int = 900,
        max_failed_claims: int = 5,
        lockout_seconds: int = 300,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.pairing_ttl_seconds = pairing_ttl_seconds
        self.max_failed_claims = max_failed_claims
        self.lockout_seconds = lockout_seconds
        # Tuned Argon2id parameters: strong offline brute-force resistance while fast enough for mobile auth
        self._hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
        self._lock = threading.Lock()
        self._failed_claims: dict[str, tuple[int, float]] = {}
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS device_tokens (
                    token_id TEXT PRIMARY KEY,
                    device_name TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    scopes_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    last_used_at REAL,
                    revoked_at REAL
                );
                CREATE TABLE IF NOT EXISTS pairing_sessions (
                    session_id TEXT PRIMARY KEY,
                    secret_hash TEXT NOT NULL,
                    scopes_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    claimed_at REAL,
                    claimed_device_id TEXT
                );
                """
            )

    def has_active_devices(self) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM device_tokens WHERE revoked_at IS NULL"
            ).fetchone()
            return bool(row and row["cnt"] > 0)

    def create_pairing_challenge(
        self,
        *,
        lan_url: str = "",
        tailscale_url: str = "",
        tls_spki_pin: str = "",
        scopes: set[str] | frozenset[str] = frozenset({"device", "admin"}),
        ttl_seconds: int | None = None,
    ) -> PairingChallenge:
        clean_pin = validate_tls_spki_pin(tls_spki_pin)
        norm_scopes = frozenset(scopes & VALID_SCOPES) or frozenset({"device"})
        session_id = secrets.token_hex(8)
        raw_secret = secrets.token_urlsafe(32)
        code = f"{session_id}.{raw_secret}"
        now = time.time()
        expires = now + (ttl_seconds if ttl_seconds is not None else self.pairing_ttl_seconds)
        secret_hash = self._hasher.hash(raw_secret)

        with self._lock, self._connect() as conn:
            # Invalidate prior unclaimed sessions so only one active QR code exists at a time
            conn.execute(
                "UPDATE pairing_sessions SET claimed_at = ? WHERE claimed_at IS NULL",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO pairing_sessions (session_id, secret_hash, scopes_json, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, secret_hash, json.dumps(sorted(norm_scopes)), now, expires),
            )

        params: dict[str, str] = {"v": "1", "code": code}
        if lan_url:
            params["lan"] = lan_url
        if tailscale_url:
            params["ts"] = tailscale_url
        if clean_pin:
            params["pin"] = clean_pin
        qr_uri = f"citta://pair?{urlencode(params)}"
        return PairingChallenge(session_id=session_id, code=code, expires_at=expires, qr_uri=qr_uri)

    @staticmethod
    def render_terminal_qr(qr_uri: str) -> str:
        """Render a compact UTF-8 terminal QR code for first-boot container logs."""
        qr = segno.make(qr_uri, error="m")
        buf = io.StringIO()
        qr.terminal(out=buf, compact=True)
        return buf.getvalue()

    def ensure_bootstrap_pairing(
        self,
        *,
        lan_url: str = "",
        tailscale_url: str = "",
        tls_spki_pin: str = "",
    ) -> PairingChallenge | None:
        """Emit a fresh first-boot pairing challenge if no device has paired yet."""
        clean_pin = validate_tls_spki_pin(tls_spki_pin)
        if self.has_active_devices():
            return None
        return self.create_pairing_challenge(
            lan_url=lan_url,
            tailscale_url=tailscale_url,
            tls_spki_pin=clean_pin,
            scopes=frozenset({"device", "admin", "mcp"}),
        )

    def _record_claim_failure(self, client_key: str) -> None:
        now = time.monotonic()
        count, locked_until = self._failed_claims.get(client_key, (0, 0.0))
        if now < locked_until:
            return
        count += 1
        if count >= self.max_failed_claims:
            self._failed_claims[client_key] = (0, now + self.lockout_seconds)
        else:
            self._failed_claims[client_key] = (count, 0.0)

    def _check_claim_lockout(self, client_key: str) -> None:
        now = time.monotonic()
        _, locked_until = self._failed_claims.get(client_key, (0, 0.0))
        if now < locked_until:
            raise PairingClaimError("Too many failed pairing attempts; temporarily locked out.")

    def claim_pairing(
        self,
        code: str,
        *,
        device_name: str,
        client_key: str = "default",
    ) -> tuple[str, DevicePrincipal]:
        """Exchange a valid one-time pairing code for a fresh revocable Bearer Device Token."""
        clean_name = (device_name or "Citta Device").strip()[:80] or "Citta Device"
        with self._lock:
            self._check_claim_lockout(client_key)

            raw_code = (code or "").strip()
            if "." not in raw_code or len(raw_code) > 256:
                self._record_claim_failure(client_key)
                raise PairingClaimError("Invalid pairing code format.")

            session_id, raw_secret = raw_code.split(".", 1)
            now = time.time()
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT session_id, secret_hash, scopes_json, expires_at, claimed_at
                    FROM pairing_sessions
                    WHERE session_id = ?
                    """,
                    (session_id,),
                ).fetchone()
                if not row or row["claimed_at"] is not None or float(row["expires_at"]) < now:
                    self._record_claim_failure(client_key)
                    raise PairingClaimError("Pairing code is invalid, expired, or already used.")

                try:
                    self._hasher.verify(row["secret_hash"], raw_secret)
                except (VerifyMismatchError, InvalidHashError):
                    self._record_claim_failure(client_key)
                    raise PairingClaimError("Pairing code is invalid, expired, or already used.") from None

                scopes = frozenset(json.loads(row["scopes_json"])) & VALID_SCOPES
                raw_token, principal = self._issue_token_locked(
                    conn, device_name=clean_name, scopes=scopes or frozenset({"device"})
                )
                conn.execute(
                    "UPDATE pairing_sessions SET claimed_at = ?, claimed_device_id = ? WHERE session_id = ?",
                    (now, principal.token_id, session_id),
                )
                self._failed_claims.pop(client_key, None)
                return raw_token, principal

    def _issue_token_locked(
        self,
        conn: sqlite3.Connection,
        *,
        device_name: str,
        scopes: frozenset[str],
    ) -> tuple[str, DevicePrincipal]:
        token_id = secrets.token_hex(8)
        secret_part = secrets.token_urlsafe(32)
        raw_token = f"{TOKEN_PREFIX}{token_id}.{secret_part}"
        token_hash = self._hasher.hash(secret_part)
        now = time.time()
        conn.execute(
            """
            INSERT INTO device_tokens (token_id, device_name, token_hash, scopes_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (token_id, device_name, token_hash, json.dumps(sorted(scopes)), now),
        )
        return raw_token, DevicePrincipal(token_id=token_id, device_name=device_name, scopes=scopes)

    def issue_scoped_token(
        self,
        *,
        device_name: str,
        scopes: set[str] | frozenset[str],
    ) -> tuple[str, DevicePrincipal]:
        """Mint an additional scoped token (e.g., MCP client or secondary device)."""
        norm_scopes = frozenset(scopes & VALID_SCOPES)
        if not norm_scopes:
            raise ValueError("At least one valid scope is required.")
        clean_name = (device_name or "Scoped Client").strip()[:80] or "Scoped Client"
        with self._lock, self._connect() as conn:
            return self._issue_token_locked(conn, device_name=clean_name, scopes=norm_scopes)

    def verify_bearer_token(self, raw_token: str | None) -> DevicePrincipal | None:
        """Verify a raw Bearer token against Argon2id hash; returns principal or None."""
        if not raw_token:
            return None
        token = raw_token.strip()
        if not token.startswith(TOKEN_PREFIX) or "." not in token or len(token) > 256:
            return None
        body = token[len(TOKEN_PREFIX) :]
        token_id, secret_part = body.split(".", 1)
        if len(token_id) != 16 or not secret_part:
            return None

        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT token_id, device_name, token_hash, scopes_json, revoked_at
                FROM device_tokens
                WHERE token_id = ?
                """,
                (token_id,),
            ).fetchone()
            if not row or row["revoked_at"] is not None:
                return None
            if not hmac.compare_digest(row["token_id"], token_id):
                return None
            try:
                self._hasher.verify(row["token_hash"], secret_part)
            except (VerifyMismatchError, InvalidHashError):
                return None

            now = time.time()
            conn.execute(
                "UPDATE device_tokens SET last_used_at = ? WHERE token_id = ?",
                (now, token_id),
            )
            scopes = frozenset(json.loads(row["scopes_json"])) & VALID_SCOPES
            return DevicePrincipal(
                token_id=row["token_id"],
                device_name=row["device_name"],
                scopes=scopes,
            )

    def list_devices(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT token_id, device_name, scopes_json, created_at, last_used_at, revoked_at
                FROM device_tokens
                ORDER BY created_at DESC
                """
            ).fetchall()
            return [
                {
                    "token_id": r["token_id"],
                    "device_name": r["device_name"],
                    "scopes": json.loads(r["scopes_json"]),
                    "created_at": r["created_at"],
                    "last_used_at": r["last_used_at"],
                    "revoked": r["revoked_at"] is not None,
                }
                for r in rows
            ]

    def revoke_device(self, token_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE device_tokens SET revoked_at = ? WHERE token_id = ? AND revoked_at IS NULL",
                (time.time(), token_id),
            )
            return cur.rowcount > 0
