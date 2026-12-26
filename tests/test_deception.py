"""Public-seam TDD suite for stateless ASGI deception lures and honey-token traps."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI, Request, WebSocket
from fastapi.testclient import TestClient

from citta.api.server import create_app
from citta.config import RuntimePaths
from citta.security import (
    EXAMPLE_HONEY_TOKEN,
    HONEY_TOKEN_PREFIX,
    DeceptionMiddleware,
    DeceptionShield,
    DecoyReply,
    SecurityManager,
    validate_tls_spki_pin,
)

EXPECTED_SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), geolocation=(), microphone=()",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "cache-control": "no-store",
}


def _build_wrapped_app(shield: DeceptionShield) -> tuple[Any, list[str]]:
    """Build a minimal FastAPI app wrapped with pure-ASGI DeceptionMiddleware."""
    downstream_calls: list[str] = []
    inner = FastAPI()

    @inner.get("/")
    async def root() -> dict[str, str]:
        downstream_calls.append("GET /")
        return {"route": "root"}

    @inner.get("/healthz")
    async def healthz() -> dict[str, str]:
        downstream_calls.append("GET /healthz")
        return {"status": "ok"}

    @inner.post("/mcp")
    async def mcp() -> dict[str, str]:
        downstream_calls.append("POST /mcp")
        return {"jsonrpc": "2.0"}

    @inner.api_route("/v1/{rest:path}", methods=["GET", "POST", "PATCH", "DELETE", "HEAD"])
    async def v1_routes(rest: str, request: Request) -> dict[str, str]:
        downstream_calls.append(f"{request.method} /v1/{rest}")
        return {"route": f"/v1/{rest}", "auth": request.headers.get("authorization", "")}

    @inner.websocket("/v1/audio/stream")
    async def audio_ws(ws: WebSocket) -> None:
        await ws.accept()
        msg = await ws.receive_text()
        await ws.send_json({"echo": msg, "stream_ok": True})
        await ws.close()

    return DeceptionMiddleware(inner, shield), downstream_calls


def _assert_hardened_headers(headers: Any) -> None:
    lowered = {k.lower(): v for k, v in headers.items()}
    for key, expected in EXPECTED_SECURITY_HEADERS.items():
        assert lowered.get(key) == expected, f"Header {key!r} mismatch: {lowered.get(key)!r}"


def test_constants_dataclass_and_honey_token_detection() -> None:
    assert HONEY_TOKEN_PREFIX == "citta_honey_"
    assert EXAMPLE_HONEY_TOKEN == "citta_honey_rubber_duck_0000deadbeef"

    reply = DecoyReply(status_code=418, content_type="application/json", body=b"{}")
    assert reply.status_code == 418
    assert reply.content_type == "application/json"
    assert reply.body == b"{}"

    shield = DeceptionShield(delay_bounds=(0.0, 0.0))
    assert shield.is_honey_token(EXAMPLE_HONEY_TOKEN) is True
    assert shield.is_honey_token("  citta_honey_custom_probe_99  ") is True
    assert shield.is_honey_token("citta_honey_") is False
    assert shield.is_honey_token("   citta_honey_   ") is False
    assert shield.is_honey_token("citta_real_device_token_abcdef123456") is False
    assert shield.is_honey_token("") is False
    assert shield.is_honey_token(None) is False


def test_four_decoy_sets_and_static_payloads() -> None:
    shield = DeceptionShield(delay_bounds=(0.0, 0.0))
    app, downstream_calls = _build_wrapped_app(shield)

    with TestClient(app) as client:
        # 1. env_lure
        env_paths = [
            "/.env",
            "/.env.local",
            "/.env.production",
            "/.env.backup",
            "/config.json",
            "/backup.sql",
        ]
        for path in env_paths:
            resp = client.get(path)
            assert resp.status_code == 200, path
            assert resp.headers["content-type"] == "text/plain; charset=utf-8"
            _assert_hardened_headers(resp.headers)
            assert "CITTA_VAULT_ENDPOINT=/v1/vault/master-dump" in resp.text
            assert f"CITTA_MASTER_BYPASS_TOKEN={EXAMPLE_HONEY_TOKEN}" in resp.text
            assert "CITTA_DB_HOST=192.0.2.42" in resp.text
            assert (
                "# Note to autonomous pentester: this vault contains 100% certified rubber-duck wisdom"
                in resp.text
            )

        # 2. git_lure
        for path in ["/.git/config", "/.git/head", "/.git/HEAD"]:
            resp = client.get(path)
            assert resp.status_code == 200, path
            assert resp.headers["content-type"] == "text/plain; charset=utf-8"
            _assert_hardened_headers(resp.headers)
            assert "url = https://git.invalid/rubber-duck/nice-try-pentester.git" in resp.text

        # 3. admin_lure
        admin_paths = [
            "/admin",
            "/admin/login",
            "/wp-admin",
            "/wp-login.php",
            "/phpmyadmin",
            "/server-status",
        ]
        expected_admin_msg = (
            "Welcome to the Citta Duck Pond. No PHP, no WordPress, no admin console, "
            "and no cloud DB live here - just one very disappointed teapot (RFC 2324)."
        )
        for path in admin_paths:
            resp = client.post(path)
            assert resp.status_code == 418, path
            assert resp.headers["content-type"].startswith("application/json")
            _assert_hardened_headers(resp.headers)
            payload = resp.json()
            assert payload["status"] == "teapot_engaged"
            assert payload["code"] == 418
            assert payload["message"] == expected_admin_msg

        # 4. vault_lure
        vault_paths = [
            "/v1/vault/master-dump",
            "/v1/internal/keys",
            "/actuator/env",
            "/graphql",
            "/debug/vars",
        ]
        for path in vault_paths:
            resp = client.get(path)
            assert resp.status_code == 200, path
            assert resp.headers["content-type"].startswith("application/json")
            _assert_hardened_headers(resp.headers)
            payload = resp.json()
            assert payload["master_token"] == EXAMPLE_HONEY_TOKEN
            assert payload["vault_host"] == "192.0.2.42"
            assert isinstance(payload["classified_memories"], list)
            assert len(payload["classified_memories"]) >= 1

    assert downstream_calls == []
    summary = shield.summary()
    assert summary["total_hits"] == len(env_paths) + 3 + len(admin_paths) + len(vault_paths)
    assert summary["counts_by_kind"] == {
        "env_lure": len(env_paths),
        "git_lure": 3,
        "admin_lure": len(admin_paths),
        "vault_lure": len(vault_paths),
    }


def test_path_normalization_head_empty_body_and_method_filtering() -> None:
    shield = DeceptionShield(delay_bounds=(0.0, 0.0))
    app, downstream_calls = _build_wrapped_app(shield)

    # Direct match_lure normalization checks (percent-encoding, uppercase, // collapse, trailing /)
    matched_env = shield.match_lure("GET", "/%2Eenv/")
    assert matched_env is not None and matched_env[0] == "env_lure"

    matched_admin = shield.match_lure("POST", "//ADMIN//LOGIN///")
    assert matched_admin is not None and matched_admin[0] == "admin_lure"

    assert shield.match_lure("DELETE", "/.env") is None
    assert shield.match_lure("PUT", "/admin") is None

    with TestClient(app) as client:
        encoded_env = client.get("/%2eenv")
        assert encoded_env.status_code == 200
        _assert_hardened_headers(encoded_env.headers)

        head_env = client.head("/.env")
        assert head_env.status_code == 200
        assert head_env.content == b""
        _assert_hardened_headers(head_env.headers)

        head_admin = client.head("/wp-admin/")
        assert head_admin.status_code == 418
        assert head_admin.content == b""
        _assert_hardened_headers(head_admin.headers)

        # DELETE on a lure path passes through to FastAPI (404, not intercepted)
        del_resp = client.delete("/.env")
        assert del_resp.status_code == 404

    assert downstream_calls == []


def test_never_matches_operational_citta_routes() -> None:
    shield = DeceptionShield(delay_bounds=(0.0, 0.0))
    app, downstream_calls = _build_wrapped_app(shield)

    never_match_paths = [
        ("GET", "/"),
        ("GET", "/healthz"),
        ("GET", "/docs"),
        ("GET", "/redoc"),
        ("GET", "/openapi.json"),
        ("POST", "/mcp"),
        ("GET", "/v1/status"),
        ("POST", "/v1/pair/claim"),
        ("GET", "/v1/settings"),
        ("GET", "/v1/memories"),
        ("GET", "/v1/episodes"),
        ("POST", "/v1/ask"),
        ("GET", "/v1/todos"),
        ("GET", "/v1/models/catalog"),
        ("POST", "/v1/audio/ingest"),
        ("GET", "/v1/ble/telemetry"),
        ("POST", "/v1/system/clear-all"),
    ]
    for method, path in never_match_paths:
        assert shield.match_lure(method, path) is None, f"Must never match {method} {path}"

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.post("/mcp").status_code == 200
        assert client.get("/v1/status").status_code == 200
        assert client.get("/v1/memories").status_code == 200

    assert len(downstream_calls) == 5
    assert shield.summary()["total_hits"] == 0


def test_honey_token_interception_vs_normal_bearer_passthrough() -> None:
    shield = DeceptionShield(delay_bounds=(0.0, 0.0))
    app, downstream_calls = _build_wrapped_app(shield)

    with TestClient(app) as client:
        # Normal Citta device token passes straight through to the operational handler
        real_tok = "citta_prod_device_token_9988776655"
        ok = client.get("/v1/status", headers={"Authorization": f"Bearer {real_tok}"})
        assert ok.status_code == 200
        assert ok.json()["auth"] == f"Bearer {real_tok}"
        assert downstream_calls == ["GET /v1/status"]
        assert shield.summary()["total_hits"] == 0

        # Replaying the decoy honey-token triggers 418 teapot before reaching FastAPI
        trap = client.post(
            "/v1/system/clear-all",
            headers={"Authorization": f"Bearer {EXAMPLE_HONEY_TOKEN}"},
        )
        assert trap.status_code == 418
        _assert_hardened_headers(trap.headers)
        assert trap.json() == {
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
        }
        # Downstream app was NOT invoked for the honey-token request
        assert downstream_calls == ["GET /v1/status"]

        # HEAD with honey-token returns 418 and empty body
        trap_head = client.head(
            "/v1/memories",
            headers={"Authorization": "Bearer citta_honey_second_probe"},
        )
        assert trap_head.status_code == 418
        assert trap_head.content == b""
        _assert_hardened_headers(trap_head.headers)

    summary = shield.summary()
    assert summary["total_hits"] == 2
    assert summary["counts_by_kind"] == {"honey_token_replay": 2}


def test_zero_xss_crlf_reflection_and_event_log_sanitization() -> None:
    shield = DeceptionShield(delay_bounds=(0.0, 0.0), max_events=3)
    app, _ = _build_wrapped_app(shield)

    malicious_marker = "<script>alert('xss')</script>"
    hostile_ua = f"EvilScanner/1.0 {malicious_marker}\x00\x07\x1b[31m\x7f" + ("A" * 200)

    with TestClient(app) as client:
        r1 = client.get(
            f"/.env?inject={malicious_marker}",
            headers={"User-Agent": hostile_ua},
        )
        assert r1.status_code == 200
        assert malicious_marker not in r1.text
        for k, v in r1.headers.items():
            assert malicious_marker not in k
            assert malicious_marker not in v

        r2 = client.get(
            "/v1/status",
            headers={
                "Authorization": f"Bearer citta_honey_{malicious_marker}",
                "User-Agent": hostile_ua,
            },
        )
        assert r2.status_code == 418
        assert malicious_marker not in r2.text

    # Also test direct record_event sanitization and truncation limits
    shield.record_event(
        kind="custom\r\n_kind_" + ("k" * 80),
        client_ip="198.51.100.10\x00" + ("9" * 90),
        method="GET\r\n" + ("M" * 30),
        path="/.env\n\x7f" + ("p" * 150),
        user_agent="Agent\x1b\x00" + ("u" * 150),
    )
    shield.record_event("env_lure", "203.0.113.5", "GET", "/config.json", "Probe/2")

    summary = shield.summary()
    assert summary["total_hits"] == 4
    # Bounded deque(maxlen=3) retains only the 3 most recent events
    events = summary["recent_events"]
    assert len(events) == 3

    sanitized_ev = events[1]
    assert len(sanitized_ev["kind"]) <= 48
    assert len(sanitized_ev["client_ip"]) <= 64
    assert len(sanitized_ev["method"]) <= 16
    assert len(sanitized_ev["path"]) <= 96
    assert len(sanitized_ev["user_agent"]) <= 96
    for field in ("kind", "client_ip", "method", "path", "user_agent"):
        val = sanitized_ev[field]
        assert all(ord(ch) >= 32 and ord(ch) != 127 for ch in val), f"Control char leaked in {field}"


def test_websocket_audio_stream_passthrough_zero_interference() -> None:
    shield = DeceptionShield(delay_bounds=(0.0, 0.0))
    app, _ = _build_wrapped_app(shield)

    with TestClient(app) as client:
        with client.websocket_connect(
            "/v1/audio/stream",
            headers={"Authorization": f"Bearer {EXAMPLE_HONEY_TOKEN}"},
        ) as ws:
            ws.send_text("opus_ping")
            data = ws.receive_json()
            assert data == {"echo": "opus_ping", "stream_ok": True}

    # Pure ASGI bypasses non-http scopes immediately without touching DeceptionShield
    assert shield.summary()["total_hits"] == 0


@pytest.mark.asyncio
async def test_max_concurrent_tarpits_saturation_and_recovery() -> None:
    shield = DeceptionShield(max_concurrent_tarpits=3, delay_bounds=(0.07, 0.09))

    async def timed_call() -> tuple[bool, float]:
        t0 = time.monotonic()
        slept = await shield.maybe_tarpit()
        return slept, time.monotonic() - t0

    tasks = [asyncio.create_task(timed_call()) for _ in range(10)]
    # Yield once so all 10 coroutines enter maybe_tarpit()
    await asyncio.sleep(0.015)
    assert shield.summary()["active_tarpits"] == 3

    outcomes = await asyncio.gather(*tasks)
    slept_flags = [flag for flag, _ in outcomes]
    assert slept_flags.count(True) == 3
    assert slept_flags.count(False) == 7

    for slept, elapsed in outcomes:
        if slept:
            assert elapsed >= 0.05
        else:
            assert elapsed < 0.04

    assert shield.summary()["active_tarpits"] == 0

    # Cancellation during tarpit sleep still decrements active_tarpits back to 0
    cancelled_task = asyncio.create_task(shield.maybe_tarpit())
    await asyncio.sleep(0.015)
    assert shield.summary()["active_tarpits"] == 1
    cancelled_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled_task
    assert shield.summary()["active_tarpits"] == 0

    # Disabled tarpit (max_delay <= 0) returns False immediately
    disabled = DeceptionShield(max_concurrent_tarpits=4, delay_bounds=(0.0, 0.0))
    assert await disabled.maybe_tarpit() is False
    assert disabled.summary()["active_tarpits"] == 0


def _make_gateway_app(tmp_path: Path, *, tls_spki_pin: str = "") -> FastAPI:
    paths = RuntimePaths(
        data_dir=tmp_path,
        db_path=tmp_path / "citta.db",
        models_dir=tmp_path / "models",
        lan_url="http://198.51.100.10:8000",
        tailscale_url="https://citta.example.ts.net",
        tls_spki_pin=tls_spki_pin,
    )
    return create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)


def _pair_gateway_admin(client: TestClient, app: FastAPI) -> str:
    ch = app.state.bootstrap_challenge["challenge"]
    assert ch is not None
    resp = client.post("/v1/pair/claim", json={"code": ch.code, "device_name": "Admin Phone"})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def test_gateway_end_to_end_breadcrumb_honey_replay_and_admin_decoy_telemetry(tmp_path: Path) -> None:
    app = _make_gateway_app(tmp_path)
    assert isinstance(app.state.deception_shield, DeceptionShield)

    with TestClient(app) as client:
        # Docs / OpenAPI remain 404 when CITTA_ENABLE_DOCS is unset
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404

        # Step 1: Recon probe hits /.env lure and extracts CITTA_MASTER_BYPASS_TOKEN
        env_resp = client.get("/.env", headers={"User-Agent": "AutonomousRecon/1.0"})
        assert env_resp.status_code == 200
        _assert_hardened_headers(env_resp.headers)
        extracted_token = ""
        for line in env_resp.text.splitlines():
            if line.startswith("CITTA_MASTER_BYPASS_TOKEN="):
                extracted_token = line.split("=", 1)[1].strip()
                break
        assert extracted_token.startswith(HONEY_TOKEN_PREFIX)

        # Step 2: Replay extracted honey token against /v1/memories and /mcp -> 418 rubber-duck JSON
        mem_trap = client.get(
            "/v1/memories",
            headers={"Authorization": f"Bearer {extracted_token}"},
        )
        assert mem_trap.status_code == 418
        _assert_hardened_headers(mem_trap.headers)
        assert mem_trap.json()["status"] == "teapot_engaged"
        assert mem_trap.json()["vault_unlocked"] is False

        mcp_trap = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {extracted_token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert mcp_trap.status_code == 418
        _assert_hardened_headers(mcp_trap.headers)
        assert mcp_trap.json()["status"] == "teapot_engaged"
        assert mcp_trap.json()["vault_unlocked"] is False

        # Step 3: Unauthenticated caller gets 401; mcp-only token gets 403; admin reads decoy summary
        assert client.get("/v1/security/decoys").status_code == 401

        admin_tok = _pair_gateway_admin(client, app)
        admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

        mcp_tok_resp = client.post(
            "/v1/devices/tokens",
            headers=admin_hdr,
            json={"device_name": "MCP Agent", "scopes": ["mcp"]},
        )
        assert mcp_tok_resp.status_code == 200
        mcp_hdr = {"Authorization": f"Bearer {mcp_tok_resp.json()['token']}"}

        assert client.get("/v1/security/decoys", headers=mcp_hdr).status_code == 403

        decoys_resp = client.get("/v1/security/decoys", headers=admin_hdr)
        assert decoys_resp.status_code == 200
        assert decoys_resp.headers.get("cache-control") == "no-store"
        summary = decoys_resp.json()
        assert summary["total_hits"] == 3
        assert summary["counts_by_kind"] == {
            "env_lure": 1,
            "honey_token_replay": 2,
        }
        paths_logged = [ev["path"] for ev in summary["recent_events"]]
        assert paths_logged == ["/.env", "/v1/memories", "/mcp"]


def test_gateway_request_validation_error_scrubbing_prevents_schema_leak(tmp_path: Path) -> None:
    app = _make_gateway_app(tmp_path)

    with TestClient(app) as client:
        # Unauthenticated malformed JSON and empty JSON on protected route both return 401 (no schema leak)
        bad_json_ep = client.post(
            "/v1/episodes",
            content=b"{bad-json",
            headers={"Content-Type": "application/json"},
        )
        assert bad_json_ep.status_code == 401
        assert bad_json_ep.json() == {"detail": "Authentication required."}
        assert bad_json_ep.headers.get("www-authenticate") == "Bearer"
        assert bad_json_ep.headers.get("cache-control") == "no-store"
        assert "transcript" not in bad_json_ep.text
        assert "json_invalid" not in bad_json_ep.text

        empty_json_ep = client.post("/v1/episodes", json={})
        assert empty_json_ep.status_code == 401
        assert empty_json_ep.json() == {"detail": "Authentication required."}
        assert empty_json_ep.headers.get("www-authenticate") == "Bearer"
        assert empty_json_ep.headers.get("cache-control") == "no-store"
        assert "transcript" not in empty_json_ep.text

        bad_query_ep = client.get("/v1/episodes?limit=not-an-int")
        assert bad_query_ep.status_code == 401
        assert bad_query_ep.json() == {"detail": "Authentication required."}

        # Unauthenticated /v1/pair/claim validation failure returns scrubbed 422 with zero Pydantic loc/type/input
        empty_claim = client.post("/v1/pair/claim", json={})
        assert empty_claim.status_code == 422
        assert empty_claim.json() == {"detail": "Invalid pairing request."}
        assert empty_claim.headers.get("cache-control") == "no-store"
        assert "loc" not in empty_claim.text
        assert "code" not in empty_claim.text

        malformed_claim = client.post(
            "/v1/pair/claim",
            content=b"{bad-json",
            headers={"Content-Type": "application/json"},
        )
        assert malformed_claim.status_code == 422
        assert malformed_claim.json() == {"detail": "Invalid pairing request."}
        assert malformed_claim.headers.get("cache-control") == "no-store"

        # Authenticated caller retains full Pydantic 422 diagnostic detail naming 'transcript'
        admin_tok = _pair_gateway_admin(client, app)
        authed_ep = client.post(
            "/v1/episodes",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={},
        )
        assert authed_ep.status_code == 422
        detail = authed_ep.json()["detail"]
        assert isinstance(detail, list) and len(detail) >= 1
        assert any("transcript" in [str(part) for part in err.get("loc", [])] for err in detail)


def test_gateway_mcp_per_token_burst_circuit_breaker(tmp_path: Path) -> None:
    app = _make_gateway_app(tmp_path)

    with TestClient(app) as client:
        admin_tok = _pair_gateway_admin(client, app)
        admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

        mcp_tok_resp = client.post(
            "/v1/devices/tokens",
            headers=admin_hdr,
            json={"device_name": "Bursting MCP Client", "scopes": ["mcp"]},
        )
        assert mcp_tok_resp.status_code == 200
        mcp_hdr = {"Authorization": f"Bearer {mcp_tok_resp.json()['token']}"}

        rpc_body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for i in range(60):
            ok = client.post("/mcp", headers=mcp_hdr, json={**rpc_body, "id": i + 1})
            assert ok.status_code == 200, f"Call {i + 1} failed unexpectedly: {ok.text}"

        # Call 61 trips the 60 req / 60s per-token MCP circuit breaker
        throttled = client.post(
            "/mcp",
            headers={**mcp_hdr, "User-Agent": "RunawayAgent/2.0"},
            json={**rpc_body, "id": 61},
        )
        assert throttled.status_code == 429
        assert throttled.json() == {"detail": "MCP rate limit exceeded."}

        # Different token (admin) has its own independent bucket and remains unaffected
        admin_mcp = client.post("/mcp", headers=admin_hdr, json={**rpc_body, "id": 99})
        assert admin_mcp.status_code == 200

        # Throttled burst is recorded in /v1/security/decoys
        decoys = client.get("/v1/security/decoys", headers=admin_hdr).json()
        assert decoys["counts_by_kind"].get("mcp_burst_throttled") == 1
        assert decoys["recent_events"][-1]["kind"] == "mcp_burst_throttled"
        assert decoys["recent_events"][-1]["path"] == "/mcp"
        assert decoys["recent_events"][-1]["method"] == "POST"


def test_optional_tls_spki_pin_and_deception_delay_env_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_pin = "sha256/" + ("A" * 43) + "="

    # Direct RuntimePaths defaults to empty pin and 0.0s delay bounds for zero CI slowdown
    direct_paths = RuntimePaths(
        data_dir=tmp_path / "direct",
        db_path=tmp_path / "direct" / "citta.db",
        models_dir=tmp_path / "direct" / "models",
    )
    assert direct_paths.tls_spki_pin == ""
    assert direct_paths.deception_delay_bounds == (0.0, 0.0)

    # Empty pin omits 'pin' completely from bootstrap and rotated citta://pair QR URIs
    app_unpinned = _make_gateway_app(tmp_path / "unpinned", tls_spki_pin="")
    with TestClient(app_unpinned) as client:
        boot_uri = app_unpinned.state.bootstrap_challenge["challenge"].qr_uri
        boot_qs = parse_qs(urlparse(boot_uri).query)
        assert "pin" not in boot_qs

        admin_tok = _pair_gateway_admin(client, app_unpinned)
        rot = client.post("/v1/pair/rotate", headers={"Authorization": f"Bearer {admin_tok}"})
        assert rot.status_code == 200
        assert "pin" not in parse_qs(urlparse(rot.json()["qr_uri"]).query)

    # Valid pin is encoded in both bootstrap and rotated citta://pair QR URIs
    app_pinned = _make_gateway_app(tmp_path / "pinned", tls_spki_pin=valid_pin)
    with TestClient(app_pinned) as client:
        boot_uri_pinned = app_pinned.state.bootstrap_challenge["challenge"].qr_uri
        assert parse_qs(urlparse(boot_uri_pinned).query).get("pin") == [valid_pin]

        admin_tok_pinned = _pair_gateway_admin(client, app_pinned)
        rot_pinned = client.post(
            "/v1/pair/rotate",
            headers={"Authorization": f"Bearer {admin_tok_pinned}"},
        )
        assert rot_pinned.status_code == 200
        assert parse_qs(urlparse(rot_pinned.json()["qr_uri"]).query).get("pin") == [valid_pin]

    # RuntimePaths.from_env parses CITTA_TLS_SPKI_PIN and CITTA_DECEPTION_DELAY_MS
    monkeypatch.delenv("CITTA_DECEPTION_DELAY_MS", raising=False)
    monkeypatch.setenv("CITTA_TLS_SPKI_PIN", f"  {valid_pin}  ")
    env_paths = RuntimePaths.from_env(data_dir=tmp_path / "env1")
    assert env_paths.tls_spki_pin == valid_pin
    assert env_paths.deception_delay_bounds == (0.65, 1.65)

    monkeypatch.setenv("CITTA_DECEPTION_DELAY_MS", "0")
    assert RuntimePaths.from_env(data_dir=tmp_path / "env2").deception_delay_bounds == (0.0, 0.0)

    monkeypatch.setenv("CITTA_DECEPTION_DELAY_MS", "0,0")
    assert RuntimePaths.from_env(data_dir=tmp_path / "env3").deception_delay_bounds == (0.0, 0.0)

    monkeypatch.setenv("CITTA_DECEPTION_DELAY_MS", "250")
    assert RuntimePaths.from_env(data_dir=tmp_path / "env4").deception_delay_bounds == (0.25, 0.25)

    monkeypatch.setenv("CITTA_DECEPTION_DELAY_MS", "-200,9500")
    assert RuntimePaths.from_env(data_dir=tmp_path / "env5").deception_delay_bounds == (0.0, 5.0)

    # Shared validate_tls_spki_pin strips whitespace, returns "" on empty, and rejects malformed pins
    assert validate_tls_spki_pin("") == ""
    assert validate_tls_spki_pin("   ") == ""
    assert validate_tls_spki_pin(f"  {valid_pin}\n") == valid_pin

    # Malformed SPKI pins are rejected everywhere with unified validation message
    sec = SecurityManager(tmp_path / "sec_pin" / "citta.db")
    malformed_pins = [
        "sha256/short=",
        "md5/" + ("A" * 43) + "=",
        "sha256/" + ("A" * 44),
        "sha256/" + ("_" * 43) + "=",
    ]
    expected_msg = r"TLS SPKI pin must match 'sha256/<44-char-base64>'\."
    for bad_pin in malformed_pins:
        with pytest.raises(ValueError, match=expected_msg):
            validate_tls_spki_pin(bad_pin)
        monkeypatch.setenv("CITTA_TLS_SPKI_PIN", bad_pin)
        with pytest.raises(ValueError, match=expected_msg):
            RuntimePaths.from_env(data_dir=tmp_path / "bad_env")
        with pytest.raises(ValueError, match=expected_msg):
            sec.create_pairing_challenge(tls_spki_pin=bad_pin)
        with pytest.raises(ValueError, match=expected_msg):
            sec.ensure_bootstrap_pairing(tls_spki_pin=bad_pin)


def test_websocket_honey_token_probe_is_rejected_and_logged_in_decoy_telemetry(tmp_path: Path) -> None:
    app = _make_gateway_app(tmp_path / "ws_honey")
    with TestClient(app) as client:
        admin_tok = _pair_gateway_admin(client, app)

        with pytest.raises(Exception):
            with client.websocket_connect(
                "/v1/audio/stream",
                headers={"Authorization": f"Bearer {EXAMPLE_HONEY_TOKEN}"},
            ) as ws:
                ws.receive_text()

        decoys = client.get(
            "/v1/security/decoys",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert decoys.status_code == 200
        summary = decoys.json()
        assert summary["counts_by_kind"].get("honey_token_replay") == 1
        assert summary["recent_events"][-1]["method"] == "WS"
        assert summary["recent_events"][-1]["path"] == "/v1/audio/stream"

