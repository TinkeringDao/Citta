"""Pluggable external MemoryBackend adapters (Hindsight, Qdrant, Signed HMAC Webhook)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from citta.config import NodeSettings
from citta.security import safe_egress_request, validate_egress_url

logger = logging.getLogger(__name__)


class MemoryBackend(Protocol):
    name: str

    async def health(self) -> dict[str, Any]: ...

    async def sync_memory(
        self, memory: dict[str, Any], embedding: Sequence[float] | None = None
    ) -> dict[str, Any]: ...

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
        resolve_dns: bool = True,
        resolver: Callable[[str, int], list] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = validate_egress_url(
            base_url,
            allow_private=allow_private_egress,
            resolve_dns=False,
        ).rstrip("/")
        self.bank = (bank or "citta").strip()
        self.api_key = api_key.strip()
        self.allow_private_egress = allow_private_egress
        self.timeout = timeout
        self._resolve_dns = resolve_dns
        self._resolver = resolver
        self._client = client

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    async def health(self) -> dict[str, Any]:
        resp = await safe_egress_request(
            "GET",
            f"{self.base_url}/health",
            allow_private=self.allow_private_egress,
            max_redirects=0,
            headers=self._headers(),
            timeout=self.timeout,
            client=self._client,
            resolve_dns=self._resolve_dns,
            resolver=self._resolver,
        )
        return {"backend": self.name, "ok": 200 <= resp.status_code < 300, "status_code": resp.status_code}

    async def sync_memory(self, memory: dict[str, Any], embedding: Sequence[float] | None = None) -> dict[str, Any]:
        del embedding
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
        resp = await safe_egress_request(
            "POST",
            f"{self.base_url}/v1/default/banks/{self.bank}/memories",
            allow_private=self.allow_private_egress,
            max_redirects=0,
            headers=self._headers(),
            json=payload,
            timeout=self.timeout,
            client=self._client,
            resolve_dns=self._resolve_dns,
            resolver=self._resolver,
        )
        return {"backend": self.name, "ok": 200 <= resp.status_code < 300, "status_code": resp.status_code}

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
        resolve_dns: bool = True,
        resolver: Callable[[str, int], list] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = validate_egress_url(
            base_url,
            allow_private=allow_private_egress,
            resolve_dns=False,
        ).rstrip("/")
        self.collection = (collection or "").strip() or "citta_memories"
        self.api_key = api_key.strip()
        self.allow_private_egress = allow_private_egress
        self.timeout = timeout
        self._resolve_dns = resolve_dns
        self._resolver = resolver
        self._client = client

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["api-key"] = self.api_key
        return h

    def _collection_url(self) -> str:
        return f"{self.base_url}/collections/{quote(self.collection, safe='')}"

    async def _request(self, method: str, url: str, *, json: dict[str, Any] | None = None) -> httpx.Response:
        kwargs: dict[str, Any] = {
            "allow_private": self.allow_private_egress,
            "max_redirects": 0,
            "headers": self._headers(),
            "timeout": self.timeout,
            "client": self._client,
            "resolve_dns": self._resolve_dns,
            "resolver": self._resolver,
        }
        if json is not None:
            kwargs["json"] = json
        return await safe_egress_request(method, url, **kwargs)

    async def health(self) -> dict[str, Any]:
        resp = await self._request("GET", self._collection_url())
        ok = 200 <= resp.status_code < 300
        result: dict[str, Any] = {"backend": self.name, "ok": ok, "status_code": resp.status_code}
        if resp.status_code == 404:
            result["error"] = f"Collection '{self.collection}' not found"
        elif not ok:
            result["error"] = f"Qdrant health check failed (HTTP {resp.status_code})"
        return result

    async def _ensure_collection(self, vector_size: int) -> httpx.Response:
        return await self._request(
            "PUT",
            self._collection_url(),
            json={"vectors": {"size": vector_size, "distance": "Cosine"}},
        )

    @staticmethod
    def _coerce_vector(embedding: Sequence[float] | None) -> list[float] | None:
        if embedding is None:
            return None
        try:
            vector = [float(x) for x in embedding]
        except (TypeError, ValueError):
            return None
        if not vector or not all(math.isfinite(v) for v in vector):
            return None
        return vector

    async def sync_memory(self, memory: dict[str, Any], embedding: Sequence[float] | None = None) -> dict[str, Any]:
        vector = self._coerce_vector(embedding)
        if vector is None:
            msg = f"Missing or invalid non-empty finite embedding vector for Qdrant collection '{self.collection}'"
            logger.warning("Qdrant sync skipped: %s", msg)
            return {"backend": self.name, "ok": False, "error": msg}

        point_id = int(hashlib.sha256(memory["id"].encode("utf-8")).hexdigest()[:15], 16)
        payload = {
            "points": [
                {
                    "id": point_id,
                    "vector": vector,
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
        points_url = f"{self._collection_url()}/points?wait=false"
        resp = await self._request("PUT", points_url, json=payload)
        if resp.status_code == 404:
            create_resp = await self._ensure_collection(len(vector))
            if not (200 <= create_resp.status_code < 300 or create_resp.status_code == 409):
                msg = f"Failed to create Qdrant collection '{self.collection}' (HTTP {create_resp.status_code})"
                logger.warning("Qdrant sync failed: %s", msg)
                return {
                    "backend": self.name,
                    "ok": False,
                    "status_code": create_resp.status_code,
                    "error": msg,
                }
            resp = await self._request("PUT", points_url, json=payload)

        ok = 200 <= resp.status_code < 300
        result: dict[str, Any] = {"backend": self.name, "ok": ok, "status_code": resp.status_code}
        if not ok:
            msg = f"Qdrant upsert to collection '{self.collection}' failed (HTTP {resp.status_code})"
            logger.warning("%s", msg)
            result["error"] = msg
        return result

    async def sync_episode(self, episode: dict[str, Any]) -> dict[str, Any]:
        del episode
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
        resolve_dns: bool = True,
        resolver: Callable[[str, int], list] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.url = validate_egress_url(url, allow_private=allow_private_egress, resolve_dns=False)
        self.secret = secret
        self.allow_private_egress = allow_private_egress
        self.timeout = timeout
        self._resolve_dns = resolve_dns
        self._resolver = resolver
        self._client = client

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
        resp = await safe_egress_request(
            "POST",
            self.url,
            allow_private=self.allow_private_egress,
            max_redirects=0,
            headers=headers,
            content=body,
            timeout=self.timeout,
            client=self._client,
            resolve_dns=self._resolve_dns,
            resolver=self._resolver,
        )
        return {"backend": self.name, "ok": 200 <= resp.status_code < 300, "status_code": resp.status_code}

    async def health(self) -> dict[str, Any]:
        return await self._post_event("citta.ping", {"ok": True})

    async def sync_memory(self, memory: dict[str, Any], embedding: Sequence[float] | None = None) -> dict[str, Any]:
        del embedding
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
        embedding: Sequence[float] | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for backend in self.active_backends(settings):
            try:
                res = await backend.sync_memory(memory, embedding=embedding)
                if not res.get("ok") and not res.get("error"):
                    logger.warning(
                        "Memory sync to %s returned ok=False (status=%s)",
                        backend.name,
                        res.get("status_code"),
                    )
                results.append(res)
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
