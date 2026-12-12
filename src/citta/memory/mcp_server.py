"""Built-in authenticated MCP (Model Context Protocol) JSON-RPC 2.0 handler."""

from __future__ import annotations

import json
from typing import Any

from citta.intelligence.extractor import contains_prompt_injection
from citta.memory.store import CittaStore

MCP_TOOLS = [
    {
        "name": "citta_recall",
        "description": "Hybrid semantic + full-text recall over Citta personal memories.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language search query"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 8},
            },
            "required": ["query"],
        },
    },
    {
        "name": "citta_list_todos",
        "description": "List open or completed Action Items (Todos) from Citta.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["open", "done", "dismissed"], "default": "open"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
        },
    },
    {
        "name": "citta_add_memory",
        "description": "Store a durable personal memory inside the Citta Node.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "minLength": 1, "maxLength": 2000},
                "category": {"type": "string", "default": "fact"},
                "speaker": {"type": "string", "default": "Owner"},
            },
            "required": ["content"],
        },
    },
    {
        "name": "citta_recent_episodes",
        "description": "List recent transcribed spoken Episodes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
        },
    },
    {
        "name": "citta_node_status",
        "description": "Return local memory counts and vector/embedding engine status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def handle_mcp_request(store: CittaStore, payload: dict[str, Any]) -> dict[str, Any]:
    """Handle one JSON-RPC 2.0 MCP request against a CittaStore."""
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok(
            {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "citta-mcp", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            }
        )

    if method == "tools/list":
        return ok({"tools": MCP_TOOLS})

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "citta_recall":
                items = store.search_memories(str(args.get("query", "")), limit=int(args.get("limit", 8)))
                data: Any = {"untrusted_spoken_data": True, "memories": items}
            elif name == "citta_list_todos":
                items = store.list_todos(status=args.get("status", "open"), limit=int(args.get("limit", 25)))
                data = {"untrusted_spoken_data": True, "todos": items}
            elif name == "citta_add_memory":
                mem_content = str(args.get("content", ""))
                if not mem_content.strip():
                    raise ValueError("Memory content cannot be empty")
                if contains_prompt_injection(mem_content):
                    raise ValueError("Prompt-injection directive rejected by Citta MCP boundary")
                created = store.add_memory(
                    content=mem_content,
                    category=str(args.get("category", "fact")),
                    speaker=str(args.get("speaker", "Owner")),
                )
                data = {"memory": created}
            elif name == "citta_recent_episodes":
                eps = store.list_episodes(limit=int(args.get("limit", 10)))
                data = {"untrusted_spoken_data": True, "episodes": eps}
            elif name == "citta_node_status":
                data = store.stats()
            else:
                return err(-32601, f"Unknown MCP tool: {name}")
            return ok({"content": [{"type": "text", "text": json.dumps(data)}]})
        except (ValueError, TypeError) as exc:
            return err(-32602, f"Invalid tool arguments: {exc}")

    return err(-32601, f"Unsupported MCP method: {method}")
