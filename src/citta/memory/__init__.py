"""Public memory module facade for Citta."""

from citta.memory.backends import (
    HindsightBackend,
    MemoryBackend,
    MemoryBackendRegistry,
    QdrantBackend,
    SignedWebhookBackend,
    sign_webhook_payload,
)
from citta.memory.embeddings import EMBEDDING_DIM, EmbeddingEngine
from citta.memory.german_fts import normalize_german, sanitize_fts5_query
from citta.memory.mcp_server import MCP_TOOLS, handle_mcp_request
from citta.memory.store import CittaStore

__all__ = [
    "CittaStore",
    "EMBEDDING_DIM",
    "EmbeddingEngine",
    "HindsightBackend",
    "MCP_TOOLS",
    "MemoryBackend",
    "MemoryBackendRegistry",
    "QdrantBackend",
    "SignedWebhookBackend",
    "handle_mcp_request",
    "normalize_german",
    "sanitize_fts5_query",
    "sign_webhook_payload",
]
