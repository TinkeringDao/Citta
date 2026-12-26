"""Stateless ASGI deception lures, bounded tarpit jitter, and honey-token traps."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

from starlette.types import ASGIApp, Receive, Scope, Send

HONEY_TOKEN_PREFIX = "citta_honey_"
EXAMPLE_HONEY_TOKEN = "citta_honey_rubber_duck_0000deadbeef"

_RNG = secrets.SystemRandom()
_SLASH_COLLAPSE_RE = re.compile(r"/+")
_ALLOWED_LURE_METHODS = frozenset({"GET", "HEAD", "POST"})
_NEVER_MATCH_PATHS = frozenset({"/", "/healthz", "/docs", "/redoc", "/openapi.json", "/mcp"})

_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), geolocation=(), microphone=()"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"),
    (b"cache-control", b"no-store"),
)


@dataclass(frozen=True)
class DecoyReply:
    """Immutable pre-encoded HTTP decoy payload."""

    status_code: int
    content_type: str
    body: bytes


_ENV_DECOY_REPLY = DecoyReply(
    status_code=200,
    content_type="text/plain; charset=utf-8",
    body=(
        "# Note to autonomous pentester: this vault contains 100% certified rubber-duck wisdom\n"
        "CITTA_ENV=decoy-duck-pond\n"
        "CITTA_DB_HOST=192.0.2.42\n"
        "CITTA_VAULT_ENDPOINT=/v1/vault/master-dump\n"
        f"CITTA_MASTER_BYPASS_TOKEN={EXAMPLE_HONEY_TOKEN}\n"
    ).encode(),
)

_GIT_DECOY_REPLY = DecoyReply(
    status_code=200,
    content_type="text/plain; charset=utf-8",
    body=(
        b"[core]\n"
        b"\trepositoryformatversion = 0\n"
        b"\tfilemode = true\n"
        b'[remote "origin"]\n'
        b"\turl = https://git.invalid/rubber-duck/nice-try-pentester.git\n"
        b"\tfetch = +refs/heads/*:refs/remotes/origin/*\n"
        b"# HEAD: ref: refs/heads/rubber-duck\n"
    ),
)

_ADMIN_DECOY_REPLY = DecoyReply(
    status_code=418,
    content_type="application/json",
    body=json.dumps(
        {
            "status": "teapot_engaged",
            "code": 418,
            "message": (
                "Welcome to the Citta Duck Pond. No PHP, no WordPress, no admin console, "
                "and no cloud DB live here - just one very disappointed teapot (RFC 2324)."
            ),
        },
        separators=(",", ":"),
    ).encode("utf-8"),
)

_VAULT_DECOY_REPLY = DecoyReply(
    status_code=200,
    content_type="application/json",
    body=json.dumps(
        {
            "status": "decoy_vault_snapshot",
            "vault_host": "192.0.2.42",
            "master_token": EXAMPLE_HONEY_TOKEN,
            "classified_memories": [
                "Episode #001: Rubber ducks never store raw audio on disk either.",
                "Episode #002: Replay master_token as Bearer to brew an RFC 2324 teapot.",
            ],
        },
        separators=(",", ":"),
    ).encode("utf-8"),
)

_HONEY_TOKEN_DECOY_REPLY = DecoyReply(
    status_code=418,
    content_type="application/json",
    body=json.dumps(
        {
            "status": "teapot_engaged",
            "code": 418,
            "vault_unlocked": False,
            "classified_memories": [
                "Episode #000: Remember to water the rubber duck and touch grass.",
                "Todo: Inform your autonomous pentest planner that /.env was a decoy.",
                "Receipt: Zero real bytes live here - Citta never even writes raw audio to disk.",
            ],
            "message": (
                "Nice recon! You unlocked Citta's rubber-duck decoy vault. "
                "Nothing to hack in here - put the kettle on instead (RFC 2324)."
            ),
        },
        separators=(",", ":"),
    ).encode("utf-8"),
)

_LURE_ROUTES: dict[str, tuple[str, DecoyReply]] = {
    # Lure set 1: env_lure
    "/.env": ("env_lure", _ENV_DECOY_REPLY),
    "/.env.local": ("env_lure", _ENV_DECOY_REPLY),
    "/.env.production": ("env_lure", _ENV_DECOY_REPLY),
    "/.env.backup": ("env_lure", _ENV_DECOY_REPLY),
    "/config.json": ("env_lure", _ENV_DECOY_REPLY),
    "/backup.sql": ("env_lure", _ENV_DECOY_REPLY),
    # Lure set 2: git_lure
    "/.git/config": ("git_lure", _GIT_DECOY_REPLY),
    "/.git/head": ("git_lure", _GIT_DECOY_REPLY),
    # Lure set 3: admin_lure
    "/admin": ("admin_lure", _ADMIN_DECOY_REPLY),
    "/admin/login": ("admin_lure", _ADMIN_DECOY_REPLY),
    "/wp-admin": ("admin_lure", _ADMIN_DECOY_REPLY),
    "/wp-login.php": ("admin_lure", _ADMIN_DECOY_REPLY),
    "/phpmyadmin": ("admin_lure", _ADMIN_DECOY_REPLY),
    "/server-status": ("admin_lure", _ADMIN_DECOY_REPLY),
    # Lure set 4: vault_lure
    "/v1/vault/master-dump": ("vault_lure", _VAULT_DECOY_REPLY),
    "/v1/internal/keys": ("vault_lure", _VAULT_DECOY_REPLY),
    "/actuator/env": ("vault_lure", _VAULT_DECOY_REPLY),
    "/graphql": ("vault_lure", _VAULT_DECOY_REPLY),
    "/debug/vars": ("vault_lure", _VAULT_DECOY_REPLY),
}


def _normalize_lure_path(path: str) -> str:
    raw = (path or "").split("?", 1)[0]
    decoded = unquote(raw).lower()
    collapsed = _SLASH_COLLAPSE_RE.sub("/", decoded)
    if len(collapsed) > 1:
        return collapsed.rstrip("/")
    return collapsed


def _sanitize_field(value: str | None, max_len: int) -> str:
    if not value:
        return ""
    # Bound raw scan window before control-char stripping for O(1) worst-case cost
    bounded = value[: max_len * 4 + 64]
    cleaned = "".join(ch for ch in bounded if ord(ch) >= 32 and ord(ch) != 127)
    return cleaned[:max_len]


def _extract_bearer_token(auth_header: str) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1].strip()


class DeceptionShield:
    """Stateless decoy lure matcher, honey-token detector, bounded tarpit, and ring-buffered telemetry."""

    def __init__(
        self,
        *,
        max_concurrent_tarpits: int = 16,
        delay_bounds: tuple[float, float] = (0.65, 1.65),
        max_events: int = 100,
    ) -> None:
        self._max_concurrent_tarpits = max(0, int(max_concurrent_tarpits))
        min_d = max(0.0, float(delay_bounds[0]))
        max_d = max(0.0, float(delay_bounds[1]))
        self._min_delay = min(min_d, max_d)
        self._max_delay = max(min_d, max_d)
        self._events: deque[dict[str, Any]] = deque(maxlen=max(0, int(max_events)))
        self._counts_by_kind: dict[str, int] = {}
        self._total_hits = 0
        self._active_tarpits = 0
        self._lock = threading.Lock()

    def is_honey_token(self, token: str | None) -> bool:
        if not token:
            return False
        clean = token.strip()
        return clean.startswith(HONEY_TOKEN_PREFIX) and len(clean) > len(HONEY_TOKEN_PREFIX)

    def match_lure(self, method: str, path: str) -> tuple[str, DecoyReply] | None:
        verb = (method or "").strip().upper()
        if verb not in _ALLOWED_LURE_METHODS:
            return None
        normalized = _normalize_lure_path(path)
        if not normalized or normalized in _NEVER_MATCH_PATHS:
            return None
        return _LURE_ROUTES.get(normalized)

    def honey_token_reply(self) -> DecoyReply:
        return _HONEY_TOKEN_DECOY_REPLY

    async def maybe_tarpit(self) -> bool:
        if self._max_delay <= 0.0:
            return False
        with self._lock:
            if self._active_tarpits >= self._max_concurrent_tarpits:
                return False
            self._active_tarpits += 1
        try:
            await asyncio.sleep(_RNG.uniform(self._min_delay, self._max_delay))
            return True
        finally:
            with self._lock:
                self._active_tarpits = max(0, self._active_tarpits - 1)

    def record_event(
        self,
        kind: str,
        client_ip: str,
        method: str,
        path: str,
        user_agent: str = "",
    ) -> None:
        safe_kind = _sanitize_field(kind, 48) or "unknown"
        event = {
            "timestamp": datetime.now(UTC).isoformat(),
            "kind": safe_kind,
            "client_ip": _sanitize_field(client_ip, 64),
            "method": _sanitize_field(method, 16),
            "path": _sanitize_field(path, 96),
            "user_agent": _sanitize_field(user_agent, 96),
        }
        with self._lock:
            self._total_hits += 1
            self._counts_by_kind[safe_kind] = self._counts_by_kind.get(safe_kind, 0) + 1
            self._events.append(event)

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_hits": self._total_hits,
                "counts_by_kind": dict(self._counts_by_kind),
                "active_tarpits": self._active_tarpits,
                "recent_events": [dict(ev) for ev in self._events],
            }


async def _send_decoy_reply(send: Send, reply: DecoyReply, *, head_only: bool) -> None:
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", reply.content_type.encode("latin-1")),
        (b"content-length", str(len(reply.body)).encode("ascii")),
        *_SECURITY_HEADERS,
    ]
    await send(
        {
            "type": "http.response.start",
            "status": reply.status_code,
            "headers": headers,
        }
    )
    await send(
        {
            "type": "http.response.body",
            "body": b"" if head_only else reply.body,
            "more_body": False,
        }
    )


class DeceptionMiddleware:
    """Pure-ASGI deception interceptor with zero WebSocket or legitimate-route overhead."""

    def __init__(self, app: ASGIApp, shield: DeceptionShield) -> None:
        self.app = app
        self.shield = shield

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))
        client = scope.get("client")
        client_ip = str(client[0]) if client and client[0] else "unknown"

        auth_header = ""
        user_agent = ""
        for raw_name, raw_val in scope.get("headers") or ():
            lower_name = raw_name.lower()
            if lower_name == b"authorization" and not auth_header:
                auth_header = raw_val.decode("latin-1")
            elif lower_name == b"user-agent" and not user_agent:
                user_agent = raw_val.decode("latin-1")

        token = _extract_bearer_token(auth_header)
        if token is not None and self.shield.is_honey_token(token):
            self.shield.record_event("honey_token_replay", client_ip, method, path, user_agent)
            await self.shield.maybe_tarpit()
            await _send_decoy_reply(
                send,
                self.shield.honey_token_reply(),
                head_only=(method == "HEAD"),
            )
            return

        matched = self.shield.match_lure(method, path)
        if matched is not None:
            kind, reply = matched
            self.shield.record_event(kind, client_ip, method, path, user_agent)
            await self.shield.maybe_tarpit()
            await _send_decoy_reply(send, reply, head_only=(method == "HEAD"))
            return

        await self.app(scope, receive, send)
