"""Pluggable external MemoryBackend adapters (Hindsight, Qdrant, Signed HMAC Webhook)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Protocol

import httpx

from citta.config import NodeSettings
from citta.security import validate_egress_url

logger = logging.getLogger(__name__)


class MemoryBackend(Protocol):
    name: str

    async def health(self) -> dict[str, Any]: ...

    async def sync_memory(self, memory: dict[str, Any], embedding: list[float] | None = None) -> dict[str, Any]: ...

    async def sync_episode(self, episode: dict[str, Any]) -> dict[str, Any]: ...


class HindsightBackend:
    """Optional outbound sync adapter for a Hindsight sidecar or existing Hindsight server."""

    name = "hindsight"

    def __init__(
        self,
        base_url: str,
        *,
        bank: str = "citta",
        api_key: str = "",
        allow_private_egress: bool = False,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = validate_egress_url(base_url, allow_private=allow_private_egress).rstrip("/")
        self.bank = (bank or "citta").strip()
        self.api_key = api_key.strip()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def health(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            resp = await client.get(f"{self.base_url}/health", headers=self._headers())
            return {"backend": self.name, "ok": resp.status_code < 400, "status_code": resp.status_code}

    async def sync_memory(self, memory: dict[str, Any], embedding: list[float] | None = None) -> dict[str, Any]:
        payload = {
            "items": [
                {
                    "content": memory["content"],
                    "context": f"citta:{memory.get('category', 'fact')}:{memory.get('speaker', 'Owner')}",
                    "metadata": {"memory_id": memory["id"], "created_at_utc": memory.get("created_at_utc")},
                }
            ],
            "async": True,
        }
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            resp = await client.post(
                f"{self.base_url}/v1/default/banks/{self.bank}/memories",
                headers=self._headers(),
                json=payload,
            )
            return {"backend": self.name, "ok": resp.status_code < 400, "status_code": resp.status_code}

    async def sync_episode(self, episode: dict[str, Any]) -> dict[str, Any]:
        text = episode.get("summary") or episode.get("transcript", "")
        return await self.sync_memory(
            {
                "id": episode["id"],
                "content": text,
                "category": "episode",
                "speaker": ",".join(episode.get("speakers", [])) or "Owner",
                "created_at_utc": episode.get("created_at_utc"),
            }
        )


class QdrantBackend:
    """Optional external Qdrant vector store adapter."""

    name = "qdrant"

    def __init__(
        self,
        base_url: str,
        *,
        collection: str = "citta_memories",
        api_key: str = "",
        allow_private_egress: bool = False,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = validate_egress_url(base_url, allow_private=allow_private_egress).rstrip("/")
        self.collection = (collection or "citta_memories").strip()
        self.api_key = api_key.strip()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["api-key"] = self.api_key
        return h

    async def health(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            resp = await client.get(f"{self.base_url}/collections/{self.collection}", headers=self._headers())
            return {"backend": self.name, "ok": resp.status_code in (200, 404), "status_code": resp.status_code}

    async def sync_memory(self, memory: dict[str, Any], embedding: list[float] | None = None) -> dict[str, Any]:
        point_id = int(hashlib.sha256(memory["id"].encode("utf-8")).hexdigest()[:15], 16)
        payload = {
            "points": [
                {
                    "id": point_id,
                    "vector": embedding or [0.0] * 384,
                    "payload": {
                        "memory_id": memory["id"],
                        "content": memory["content"],
                        "category": memory.get("category", "fact"),
                        "speaker": memory.get("speaker", "Owner"),
                        "created_at_utc": memory.get("created_at_utc"),
                    },
                }
            ]
        }
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            resp = await client.put(
                f"{self.base_url}/collections/{self.collection}/points?wait=false",
                headers=self._headers(),
                json=payload,
            )
            return {"backend": self.name, "ok": resp.status_code < 400, "status_code": resp.status_code}

    async def sync_episode(self, episode: dict[str, Any]) -> dict[str, Any]:
        return {"backend": self.name, "ok": True, "skipped": True}


def sign_webhook_payload(secret: str, timestamp: str, body: bytes) -> str:
    """Compute canonical HMAC-SHA256 signature over `<timestamp>.<body>`."""
    mac = hmac.new(secret.encode("utf-8"), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"sha256={mac.hexdigest()}"


class SignedWebhookBackend:
    """Signed HMAC-SHA256 JSON webhook adapter for custom memory repos or automations."""

    name = "webhook"

    def __init__(
        self,
        url: str,
        *,
        secret: str = "",
        allow_private_egress: bool = False,
        timeout: float = 10.0,
    ) -> None:
        self.url = validate_egress_url(url, allow_private=allow_private_egress)
        self.secret = secret
        self.timeout = timeout

    async def _post_event(self, event: str, data: dict[str, Any]) -> dict[str, Any]:
        ts = str(int(time.time()))
        envelope = {"event": event, "timestamp": int(ts), "data": data}
        body = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-Citta-Event": event,
            "X-Citta-Timestamp": ts,
        }
        if self.secret:
            headers["X-Citta-Signature"] = sign_webhook_payload(self.secret, ts, body)
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=False) as client:
            resp = await client.post(self.url, headers=headers, content=body)
            return {"backend": self.name, "ok": resp.status_code < 400, "status_code": resp.status_code}

    async def health(self) -> dict[str, Any]:
        return await self._post_event("citta.ping", {"ok": True})

    async def sync_memory(self, memory: dict[str, Any], embedding: list[float] | None = None) -> dict[str, Any]:
        return await self._post_event("memory.created", memory)

    async def sync_episode(self, episode: dict[str, Any]) -> dict[str, Any]:
        return await self._post_event("episode.created", episode)


class MemoryBackendRegistry:
    """Builds and dispatches to all enabled optional memory sinks for a Citta Node."""

    def __init__(self, *, allow_private_egress: bool = False) -> None:
        self.allow_private_egress = allow_private_egress

    def active_backends(self, settings: NodeSettings) -> list[MemoryBackend]:
        backends: list[MemoryBackend] = []
        if settings.hindsight_enabled and settings.hindsight_endpoint:
            backends.append(
                HindsightBackend(
                    settings.hindsight_endpoint,
                    bank=settings.hindsight_namespace,
                    api_key=settings.hindsight_api_key,
                    allow_private_egress=self.allow_private_egress,
                )
            )
        if settings.qdrant_enabled and settings.qdrant_url:
            backends.append(
                QdrantBackend(
                    settings.qdrant_url,
                    collection=settings.qdrant_collection,
                    api_key=settings.qdrant_api_key,
                    allow_private_egress=self.allow_private_egress,
                )
            )
        if settings.webhook_enabled and settings.webhook_url:
            backends.append(
                SignedWebhookBackend(
                    settings.webhook_url,
                    secret=settings.webhook_secret,
                    allow_private_egress=self.allow_private_egress,
                )
            )
        return backends

    async def sync_memory_all(
        self,
        settings: NodeSettings,
        memory: dict[str, Any],
        embedding: list[float] | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for backend in self.active_backends(settings):
            try:
                results.append(await backend.sync_memory(memory, embedding=embedding))
            except Exception as exc:
                logger.warning("Memory sync to %s failed: %s", backend.name, exc)
                results.append({"backend": backend.name, "ok": False, "error": str(exc)})
        return results

    async def sync_episode_all(self, settings: NodeSettings, episode: dict[str, Any]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for backend in self.active_backends(settings):
            try:
                results.append(await backend.sync_episode(episode))
            except Exception as exc:
                logger.warning("Episode sync to %s failed: %s", backend.name, exc)
                results.append({"backend": backend.name, "ok": False, "error": str(exc)})
        return results
