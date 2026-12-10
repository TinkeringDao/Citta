"""Pre-Artex adversarial security test suite covering auth, SSRF, injection, traversal, and supervisor isolation."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from citta.api.server import create_app
from citta.config import NodeSettings, RuntimePaths
from citta.intelligence import extract_with_llm
from citta.llm_supervisor import create_supervisor_app
from citta.memory.backends import HindsightBackend, QdrantBackend, SignedWebhookBackend
from citta.models import (
    CATALOG_DOWNLOAD_HOSTS,
    CATALOG_MODELS,
    ModelArtifact,
    ModelManager,
    ModelSecurityError,
    is_valid_sha256,
)
from citta.security import (
    EgressBlockedError,
    resolve_and_validate_egress_url,
    safe_egress_request,
    validate_egress_url,
)


def _make_app(tmp_path: Path, *, allow_private_egress: bool = False):
    paths = RuntimePaths(
        data_dir=tmp_path,
        db_path=tmp_path / "citta.db",
        models_dir=tmp_path / "models",
        allow_private_egress=allow_private_egress,
        allow_custom_model_urls=False,
        lan_url="http://198.51.100.10:8000",
        tailscale_url="https://citta.example.ts.net",
    )
    return create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)


def _pair_admin(client: TestClient, app) -> str:
    ch = app.state.bootstrap_challenge["challenge"]
    assert ch is not None
    resp = client.post("/v1/pair/claim", json={"code": ch.code, "device_name": "Primary Phone"})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def test_default_deny_unauthenticated_surface_and_minimal_healthz(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        # Minimal /healthz leaks zero version, hostname, or pairing state
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json() == {"status": "ok"}
        assert hz.headers["x-content-type-options"] == "nosniff"
        assert hz.headers["x-frame-options"] == "DENY"
        assert "server" not in {k.lower() for k in hz.headers.keys()}

        # Docs / OpenAPI hidden by default
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404

        protected_routes = [
            ("GET", "/v1/status"),
            ("GET", "/v1/settings"),
            ("PATCH", "/v1/settings"),
            ("GET", "/v1/models/catalog"),
            ("POST", "/v1/models/download"),
            ("GET", "/v1/memory/backends"),
            ("GET", "/v1/episodes"),
            ("GET", "/v1/memories"),
            ("POST", "/v1/ask"),
            ("GET", "/v1/todos"),
            ("GET", "/v1/export/json"),
            ("GET", "/v1/export/markdown"),
            ("GET", "/v1/devices"),
            ("POST", "/v1/pair/rotate"),
            ("POST", "/v1/system/clear-all"),
            ("POST", "/v1/sandbox/run"),
            ("POST", "/mcp"),
        ]
        for method, path in protected_routes:
            r = client.request(method, path, json={})
            assert r.status_code == 401, f"{method} {path} returned {r.status_code}, expected 401"
            assert r.headers.get("cache-control") == "no-store"

        # Unauthenticated WebSocket rejected with 4401
        with pytest.raises(Exception):
            with client.websocket_connect("/v1/audio/stream") as ws:
                ws.receive_text()


def test_pairing_one_time_replay_lockout_and_revocation(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        code = app.state.bootstrap_challenge["challenge"].code

        # Valid first claim succeeds
        r1 = client.post("/v1/pair/claim", json={"code": code, "device_name": "Razr"})
        assert r1.status_code == 200
        token = r1.json()["token"]
        token_id = r1.json()["token_id"]

        # Replay of same one-time code fails immediately
        r2 = client.post("/v1/pair/claim", json={"code": code, "device_name": "Attacker"})
        assert r2.status_code == 401

        # Token works while active
        ok = client.get("/v1/status", headers={"Authorization": f"Bearer {token}"})
        assert ok.status_code == 200

        # Revoke token -> immediate 401
        rev = client.delete(f"/v1/devices/{token_id}", headers={"Authorization": f"Bearer {token}"})
        assert rev.status_code == 200
        after = client.get("/v1/status", headers={"Authorization": f"Bearer {token}"})
        assert after.status_code == 401


def test_scope_isolation_and_destructive_confirmation_gate(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        admin_tok = _pair_admin(client, app)
        admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

        # Mint an MCP-only token
        mcp_resp = client.post(
            "/v1/devices/tokens",
            headers=admin_hdr,
            json={"device_name": "Claude Desktop", "scopes": ["mcp"]},
        )
        assert mcp_resp.status_code == 200
        mcp_hdr = {"Authorization": f"Bearer {mcp_resp.json()['token']}"}

        # MCP token can call /mcp, CANNOT mutate settings, list devices, or wipe DB
        assert client.post("/mcp", headers=mcp_hdr, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 200
        assert client.patch("/v1/settings", headers=mcp_hdr, json={"owner_name": "Pwned"}).status_code == 403
        assert client.get("/v1/devices", headers=mcp_hdr).status_code == 403
        assert client.post("/v1/system/clear-all", headers=mcp_hdr).status_code == 403

        # Seed a memory, verify destructive clear-all rejects missing/wrong confirmation header
        client.post("/v1/memories", headers=admin_hdr, json={"content": "Important private note"})
        assert client.post("/v1/system/clear-all", headers=admin_hdr).status_code == 400
        assert client.post(
            "/v1/system/clear-all",
            headers={**admin_hdr, "X-Citta-Confirm": "wrong"},
        ).status_code == 400
        assert len(client.get("/v1/memories", headers=admin_hdr).json()["memories"]) == 1

        # Exact confirmation header succeeds
        wiped = client.post(
            "/v1/system/clear-all",
            headers={**admin_hdr, "X-Citta-Confirm": "CLEAR_ALL_DATA"},
        )
        assert wiped.status_code == 200
        assert len(client.get("/v1/memories", headers=admin_hdr).json()["memories"]) == 0


def test_ssrf_egress_guard_and_secret_redaction(tmp_path: Path) -> None:
    blocked_urls = [
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://127.0.0.1:8095/v1/chat/completions",
        "http://[::1]:8000/v1/status",
        "http://10.0.0.5:8080/",
        "http://192.168.1.10:8000/",
        "http://100.64.0.5:8000/",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "http://admin:secret@example.com/hook",
        "https://example.com/hook\r\nX-Injected: true",
    ]
    for bad in blocked_urls:
        with pytest.raises(EgressBlockedError):
            validate_egress_url(bad, allow_private=False, resolve_dns=False)

    # Even with allow_private=True, cloud metadata remains permanently blocked!
    with pytest.raises(EgressBlockedError):
        validate_egress_url("http://169.254.169.254/latest/meta-data/", allow_private=True, resolve_dns=False)

    # API settings PATCH rejects SSRF URLs and never echoes secrets back
    app = _make_app(tmp_path, allow_private_egress=False)
    with TestClient(app) as client:
        admin_hdr = {"Authorization": f"Bearer {_pair_admin(client, app)}"}
        ssrf = client.patch(
            "/v1/settings",
            headers=admin_hdr,
            json={"webhook_url": "http://169.254.169.254/latest/meta-data/"},
        )
        assert ssrf.status_code == 400

        ok = client.patch(
            "/v1/settings",
            headers=admin_hdr,
            json={
                "llm_mode": "byok",
                "llm_base_url": "https://api.example.com",
                "llm_api_key": "sk-super-secret-value-9876",
                "webhook_secret": "hook_test_secret_1234",
            },
        )
        assert ok.status_code == 200
        body_text = ok.text
        assert "sk-super-secret-value-9876" not in body_text
        assert "hook_test_secret_1234" not in body_text
        settings_json = client.get("/v1/settings", headers=admin_hdr).json()["settings"]
        assert settings_json["llm_api_key"]["configured"] is True
        assert settings_json["llm_api_key"]["hint"] == "sk-...9876"


def test_fts5_injection_and_websocket_frame_cap(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        tok = _pair_admin(client, app)
        hdr = {"Authorization": f"Bearer {tok}"}
        client.post("/v1/memories", headers=hdr, json={"content": "Dentist appointment on Friday at 9 AM"})

        hostile_queries = [
            '" OR 1=1 --',
            "NEAR(dentist friday)",
            "content:* AND NOT *",
            "'; DROP TABLE memories; --",
            '"""""""',
            "dentist\x00injection",
        ]
        for q in hostile_queries:
            r = client.get("/v1/memories", headers=hdr, params={"q": q})
            assert r.status_code == 200, f"Hostile FTS5 query crashed: {q}"

        # WebSocket accepts Bearer header and rejects >64 KB frame
        with client.websocket_connect("/v1/audio/stream", headers={"Authorization": f"Bearer {tok}"}) as ws:
            ws.send_text("ping")
            assert ws.receive_json()["pong"] is True
            ws.send_bytes(b"\x00" * (70 * 1024))
            with pytest.raises(Exception):
                ws.receive_text()


@pytest.mark.asyncio
async def test_model_manager_path_traversal_custom_url_and_sha256_verification(tmp_path: Path) -> None:
    mm = ModelManager(tmp_path / "models", allow_custom_urls=False)

    # Path traversal blocked
    with pytest.raises(ModelSecurityError):
        mm.resolve_safe_path("..", "..", "etc", "passwd")

    # Arbitrary custom model URLs blocked by default
    with pytest.raises(ModelSecurityError):
        mm.validate_custom_download_request("https://evil.example/model.gguf", "model.gguf")

    # Tampered artifact SHA-256 rejected and temp file deleted
    payload = b"corrupted model bytes"
    wrong_sha = hashlib.sha256(b"expected genuine weights").hexdigest()
    art = ModelArtifact(filename="test.onnx", url="https://models.example.com/test.onnx", sha256=wrong_sha)
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=payload))
    async with httpx.AsyncClient(transport=transport) as mock_client:
        dest = mm.resolve_safe_path("asr", "test-model")
        with pytest.raises(ModelSecurityError, match="SHA-256"):
            await mm.download_artifact(art, dest, client=mock_client, resolve_dns=False)
        assert not (dest / "test.onnx").exists()
        assert list(dest.glob("*.part.*")) == []


def test_llm_supervisor_auth_and_path_confinement(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    gguf = models_dir / "llm" / "gemma-4-e2b-q4" / "gemma.gguf"
    gguf.parent.mkdir(parents=True, exist_ok=True)
    gguf.write_bytes(b"GGUF")

    secret = "supervisor-internal-secret-0123456789"
    sup_app = create_supervisor_app(models_dir=models_dir, shared_secret=secret, dry_run=True)
    with TestClient(sup_app) as client:
        # Missing or wrong secret -> 401
        assert client.get("/internal/health").status_code == 401
        assert client.post("/internal/reload", json={"model_relative_path": "llm/gemma-4-e2b-q4/gemma.gguf"}).status_code == 401

        hdr = {"X-Citta-Supervisor-Secret": secret}
        # Path traversal & non-.gguf rejected -> 400
        assert client.post("/internal/reload", headers=hdr, json={"model_relative_path": "../../etc/passwd.gguf"}).status_code == 400
        assert client.post("/internal/reload", headers=hdr, json={"model_relative_path": "llm/gemma-4-e2b-q4/run.sh"}).status_code == 400

        # Valid model inside models_dir hot-reloads cleanly
        ok = client.post("/internal/reload", headers=hdr, json={"model_relative_path": "llm/gemma-4-e2b-q4/gemma.gguf"})
        assert ok.status_code == 200
        assert ok.json()["active_model"] == "llm/gemma-4-e2b-q4/gemma.gguf"


def test_f1_catalog_all_downloadable_artifacts_pinned_and_immutable() -> None:
    """F-1 regression: every downloadable catalog artifact MUST pin a 64-hex SHA-256 and immutable HTTPS URL."""
    downloadable_count = 0
    for model in CATALOG_MODELS:
        for art in model.artifacts:
            downloadable_count += 1
            assert is_valid_sha256(art.sha256), f"{model.id}/{art.filename} missing valid 64-hex SHA-256"
            assert art.url.startswith("https://"), f"{model.id}/{art.filename} must use HTTPS"
            host = httpx.URL(art.url).host
            assert host in CATALOG_DOWNLOAD_HOSTS, f"{model.id}/{art.filename} host '{host}' not in allowlist"
            if host == "huggingface.co":
                assert "/resolve/main/" not in art.url, (
                    f"{model.id}/{art.filename} must pin an immutable HuggingFace commit SHA, not /resolve/main/"
                )
    assert downloadable_count >= 18


@pytest.mark.asyncio
async def test_f1_model_manager_fails_closed_without_valid_sha256(tmp_path: Path) -> None:
    """F-1 regression: ModelManager refuses empty or malformed SHA-256 BEFORE opening any HTTP socket."""
    mm = ModelManager(tmp_path / "models", allow_custom_urls=True, allow_unpinned_models=False)
    dest = mm.resolve_safe_path("asr", "pin-check")
    requests_made = 0

    def _fail_if_called(req: httpx.Request) -> httpx.Response:
        nonlocal requests_made
        requests_made += 1
        return httpx.Response(200, content=b"should-never-be-fetched")

    transport = httpx.MockTransport(_fail_if_called)
    async with httpx.AsyncClient(transport=transport) as mock_client:
        # Empty sha256 fails closed with zero network requests
        with pytest.raises(ModelSecurityError, match="unpinned"):
            await mm.download_artifact(
                ModelArtifact(filename="a.onnx", url="https://huggingface.co/org/repo/resolve/deadbeef/a.onnx", sha256=""),
                dest,
                client=mock_client,
                resolve_dns=False,
            )
        # Malformed sha256 fails closed with zero network requests
        with pytest.raises(ModelSecurityError, match="unpinned"):
            await mm.download_artifact(
                ModelArtifact(filename="a.onnx", url="https://huggingface.co/org/repo/resolve/deadbeef/a.onnx", sha256="short"),
                dest,
                client=mock_client,
                resolve_dns=False,
            )
        assert requests_made == 0

    # Custom URL validator also fails closed without a valid SHA-256
    with pytest.raises(ModelSecurityError, match="SHA-256"):
        mm.validate_custom_download_request("https://models.example.com/custom.gguf", "custom.gguf", sha256="")

    # Valid pinned artifact succeeds cleanly
    good_bytes = b"verified-model-weights-payload"
    good_sha = hashlib.sha256(good_bytes).hexdigest()
    ok_transport = httpx.MockTransport(lambda req: httpx.Response(200, content=good_bytes))
    async with httpx.AsyncClient(transport=ok_transport) as ok_client:
        saved = await mm.download_artifact(
            ModelArtifact(filename="good.onnx", url="https://huggingface.co/org/repo/resolve/deadbeef/good.onnx", sha256=good_sha),
            dest,
            client=ok_client,
            resolve_dns=False,
            enforce_catalog_hosts=True,
        )
        assert saved.read_bytes() == good_bytes


@pytest.mark.asyncio
async def test_f2_model_download_blocks_ssrf_redirects_downgrades_and_loops(tmp_path: Path) -> None:
    """F-2 regression: per-hop redirect validation blocks IMDS, loopback, IPv4-mapped IPv6, HTTP downgrade & loops."""
    mm = ModelManager(tmp_path / "models", allow_private_egress=False)
    dest = mm.resolve_safe_path("asr", "redirect-test")
    payload = b"legit-cdn-blob"
    sha = hashlib.sha256(payload).hexdigest()

    def _public_resolver(host: str, port: int) -> list:
        ip_map = {
            "huggingface.co": "93.184.216.34",
            "cas-bridge.xethub.hf.co": "93.184.216.35",
            "cdn.example.com": "93.184.216.36",
            "loop.example.com": "93.184.216.37",
        }
        return [(2, 1, 6, "", (ip_map.get(host, "93.184.216.34"), port))]

    evil_redirect_targets = [
        "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
        "https://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8096/internal/health",
        "https://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://cdn.example.com/downgraded-cleartext.onnx",
    ]
    for evil_location in evil_redirect_targets:
        seen_hosts: list[str] = []

        def _make_handler(loc: str, hosts: list[str]):
            def _handler(req: httpx.Request) -> httpx.Response:
                hosts.append(req.url.host)
                return httpx.Response(302, headers={"Location": loc})
            return _handler

        # Even if a caller passes a client with follow_redirects=True, safe_egress_stream forces follow_redirects=False
        transport = httpx.MockTransport(_make_handler(evil_location, seen_hosts))
        async with httpx.AsyncClient(transport=transport, follow_redirects=True) as client:
            with pytest.raises(EgressBlockedError):
                await mm.download_artifact(
                    ModelArtifact(filename="m.onnx", url="https://huggingface.co/org/repo/resolve/deadbeef/m.onnx", sha256=sha),
                    dest,
                    client=client,
                    resolve_dns=True,
                    resolver=_public_resolver,
                    enforce_catalog_hosts=True,
                )
        # Only the initial validated public IP was ever touched; never the redirect target!
        assert seen_hosts == ["93.184.216.34"], f"Redirect target {evil_location} was contacted: {seen_hosts}"

    # Excessive redirect loop (>5 hops) rejected
    hop_count = 0

    def _loop_handler(req: httpx.Request) -> httpx.Response:
        nonlocal hop_count
        hop_count += 1
        return httpx.Response(302, headers={"Location": f"https://loop.example.com/hop/{hop_count}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_loop_handler)) as loop_client:
        with pytest.raises(EgressBlockedError, match="maximum redirect"):
            await mm.download_artifact(
                ModelArtifact(filename="loop.onnx", url="https://huggingface.co/org/repo/resolve/deadbeef/loop.onnx", sha256=sha),
                dest,
                client=loop_client,
                resolve_dns=True,
                resolver=_public_resolver,
                enforce_catalog_hosts=True,
            )

    # Legitimate 2-hop HuggingFace relative + CDN HTTPS redirect succeeds with pinned IP + SNI
    seen_hops: list[tuple[str, str, str | None]] = []

    def _hf_cdn_handler(req: httpx.Request) -> httpx.Response:
        seen_hops.append((req.url.host, req.headers.get("host", ""), req.extensions.get("sni_hostname")))
        if req.url.path.startswith("/org/repo/"):
            return httpx.Response(307, headers={"Location": "/api/resolve-cache/m.onnx"})
        if req.url.path == "/api/resolve-cache/m.onnx":
            return httpx.Response(302, headers={"Location": "https://cas-bridge.xethub.hf.co/blob/123"})
        return httpx.Response(200, content=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_hf_cdn_handler)) as cdn_client:
        saved = await mm.download_artifact(
            ModelArtifact(filename="m.onnx", url="https://huggingface.co/org/repo/resolve/deadbeef/m.onnx", sha256=sha),
            dest,
            client=cdn_client,
            resolve_dns=True,
            resolver=_public_resolver,
            enforce_catalog_hosts=True,
        )
        assert saved.read_bytes() == payload
        assert seen_hops == [
            ("93.184.216.34", "huggingface.co", "huggingface.co"),
            ("93.184.216.34", "huggingface.co", "huggingface.co"),
            ("93.184.216.35", "cas-bridge.xethub.hf.co", "cas-bridge.xethub.hf.co"),
        ]


@pytest.mark.asyncio
async def test_f2_dns_rebinding_pinning_multi_record_and_backend_redirect_blocking() -> None:
    """F-2 regression: single-resolution IP pinning prevents DNS rebinding TOCTOU across all egress paths."""
    # 1. Mixed-record DNS response containing any blocked IP is rejected outright
    def _mixed_resolver(host: str, port: int) -> list:
        return [
            (2, 1, 6, "", ("93.184.216.34", port)),
            (2, 1, 6, "", ("169.254.169.254", port)),
        ]

    with pytest.raises(EgressBlockedError):
        resolve_and_validate_egress_url("https://poison.example.com/hook", resolver=_mixed_resolver)

    # 2. DNS rebinding resolver flips from public IP on call 1 to IMDS on call 2; pinned connect uses call 1 only
    resolver_calls = 0

    def _rebinding_resolver(host: str, port: int) -> list:
        nonlocal resolver_calls
        resolver_calls += 1
        ip = "93.184.216.34" if resolver_calls == 1 else "169.254.169.254"
        return [(2, 1, 6, "", (ip, port))]

    captured: list[httpx.Request] = []

    def _capture_ok(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_capture_ok)) as mock_client:
        resp = await safe_egress_request(
            "POST",
            "https://rebind.example.com/v1/hook",
            headers={"Authorization": "Bearer tok"},
            json={"ping": True},
            client=mock_client,
            resolve_dns=True,
            resolver=_rebinding_resolver,
        )
        assert resp.status_code == 200
        assert resolver_calls == 1
        assert len(captured) == 1
        assert captured[0].url.host == "93.184.216.34"
        assert captured[0].headers["host"] == "rebind.example.com"
        assert captured[0].extensions["sni_hostname"] == "rebind.example.com"

    # 3. Cross-origin redirects strip Authorization headers
    auth_seen: list[str | None] = []

    def _cross_origin_redirect(req: httpx.Request) -> httpx.Response:
        auth_seen.append(req.headers.get("authorization"))
        if req.headers.get("host") == "origin-a.example.com":
            return httpx.Response(302, headers={"Location": "https://origin-b.example.com/final"})
        return httpx.Response(200, content=b"ok")

    def _two_host_resolver(host: str, port: int) -> list:
        ip = "93.184.216.40" if host == "origin-a.example.com" else "93.184.216.41"
        return [(2, 1, 6, "", (ip, port))]

    async with httpx.AsyncClient(transport=httpx.MockTransport(_cross_origin_redirect)) as cross_client:
        r = await safe_egress_request(
            "GET",
            "https://origin-a.example.com/start",
            headers={"Authorization": "Bearer super-secret"},
            max_redirects=2,
            client=cross_client,
            resolve_dns=True,
            resolver=_two_host_resolver,
        )
        assert r.status_code == 200
        assert auth_seen == ["Bearer super-secret", None]

    # 4. External memory backends and BYOK LLM reject 302 redirects and pin resolved IP
    def _static_public_resolver(host: str, port: int) -> list:
        return [(2, 1, 6, "", ("93.184.216.50", port))]

    def _redirect_to_imds(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_redirect_to_imds)) as redir_client:
        hs = HindsightBackend(
            "https://memory.example.com",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=redir_client,
        )
        with pytest.raises(EgressBlockedError, match="redirects are disabled"):
            await hs.health()

        qd = QdrantBackend(
            "https://qdrant.example.com",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=redir_client,
        )
        with pytest.raises(EgressBlockedError, match="redirects are disabled"):
            await qd.health()

        wh = SignedWebhookBackend(
            "https://hook.example.com/events",
            secret="test-secret",
            allow_private_egress=False,
            resolver=_static_public_resolver,
            client=redir_client,
        )
        with pytest.raises(EgressBlockedError, match="redirects are disabled"):
            await wh.health()

        # BYOK LLM falls back cleanly to deterministic extraction when upstream attempts SSRF redirect
        cfg = NodeSettings(llm_mode="byok", llm_base_url="https://llm.example.com", llm_api_key="sk-test")
        ext = await extract_with_llm(
            "Hey Citta, remind me to verify the egress guard",
            settings=cfg,
            allow_private_egress=False,
            client=redir_client,
            resolve_dns=True,
            resolver=_static_public_resolver,
        )
        assert ext.used_llm is False
        assert len(ext.todos) == 1


def test_f1_uvicorn_proxy_headers_disabled_blocks_xff_rate_limit_bypass(tmp_path, monkeypatch):
    """F-1 regression (CWE-348 / CWE-307): Uvicorn must disable proxy_headers so loopback peers
    cannot rotate X-Forwarded-For to bypass /v1/pair/claim rate-limiting or lockout."""
    import socket
    import threading
    import time

    import httpx
    import uvicorn

    from citta import llm_supervisor
    from citta.api import server as api_server

    # 1. Verify both shipped entrypoints pass proxy_headers=False and server_header=False
    captured_runs: list[dict] = []

    def fake_uvicorn_run(app, **kwargs):
        captured_runs.append(kwargs)

    monkeypatch.setattr(api_server.uvicorn, "run", fake_uvicorn_run)
    monkeypatch.setattr(llm_supervisor.uvicorn, "run", fake_uvicorn_run)
    monkeypatch.setenv("CITTA_DATA_DIR", str(tmp_path / "entry_gw"))
    monkeypatch.setenv("CITTA_ENABLE_MDNS", "false")
    api_server.main()
    monkeypatch.setenv("CITTA_MODELS_DIR", str(tmp_path / "entry_models"))
    monkeypatch.setenv("CITTA_LLM_SUPERVISOR_SECRET", "test-supervisor-secret-value")
    llm_supervisor.main()

    assert len(captured_runs) == 2

    # 2. Live loopback Uvicorn repro: 8 bad pairing claims with rotated XFF must still hit 429
    app = _make_app(tmp_path / "live_f1")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    gw_kwargs = {k: v for k, v in captured_runs[0].items() if k not in {"host", "port"}}
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", **gw_kwargs)
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5.0
        while not srv.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert srv.started

        statuses: list[int] = []
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3.0, trust_env=False) as client:
            for i in range(8):
                resp = client.post(
                    "/v1/pair/claim",
                    json={"code": f"invalid-code-{i}", "device_name": f"probe-{i}"},
                    headers={"X-Forwarded-For": f"203.0.113.{i + 1}"},
                )
                statuses.append(resp.status_code)
        assert 429 in statuses, f"Rotating X-Forwarded-For bypassed pairing rate limit: {statuses}"
    finally:
        srv.should_exit = True
        thread.join(timeout=3.0)

    for run_kwargs in captured_runs:
        assert run_kwargs.get("proxy_headers") is False, f"proxy_headers must be False: {run_kwargs}"
        assert run_kwargs.get("server_header") is False, f"server_header must be False: {run_kwargs}"


def test_rate_limiter_bounds_hits_and_lockouts_under_active_key_spray():
    from citta.security.guard import SlidingWindowRateLimiter

    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60.0, max_keys=64)
    for i in range(200):
        k = f"198.51.100.{i}"
        assert limiter.allow(k, now=1000.0 + i * 0.01) is True
        limiter.lockout(k, duration_seconds=10.0, now=1000.0 + i * 0.01)
    assert len(limiter._hits) <= 64
    assert len(limiter._lockouts) <= 64

    # Expired lockouts are pruned cleanly on later activity
    assert limiter.allow("fresh-client", now=2000.0) is True
    assert len(limiter._lockouts) == 0


def test_ring_batch_rejects_excessive_sequence_span(tmp_path):
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        token = _pair_admin(client, app)
        resp = client.post(
            "/v1/audio/ring-batch",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "ring_id": 0,
                "start_seq": 0,
                "end_seq": 500_000,
                "records_hex": [],
            },
        )
        assert resp.status_code == 400
        assert "span" in resp.json()["detail"].lower()


def test_settings_partial_update_writes_only_modified_keys(tmp_path):
    import sqlite3
    import time

    from citta.config import SettingsStore

    db_path = tmp_path / "settings.db"
    ss = SettingsStore(db_path, allow_private_egress=True)
    ss.update({"owner_name": "Alice", "node_name": "Node A"}, resolve_dns=False)

    with sqlite3.connect(str(db_path)) as conn:
        owner_ts_before = conn.execute(
            "SELECT updated_at FROM node_settings WHERE key = 'owner_name'"
        ).fetchone()[0]
        row_count_before = conn.execute("SELECT COUNT(*) FROM node_settings").fetchone()[0]

    assert row_count_before == 2, f"Expected only explicitly set keys written, got {row_count_before}"
    time.sleep(0.02)
    ss.update({"node_name": "Node B"}, resolve_dns=False)

    with sqlite3.connect(str(db_path)) as conn:
        owner_ts_after = conn.execute(
            "SELECT updated_at FROM node_settings WHERE key = 'owner_name'"
        ).fetchone()[0]
        node_ts_after = conn.execute(
            "SELECT updated_at FROM node_settings WHERE key = 'node_name'"
        ).fetchone()[0]

    assert owner_ts_after == owner_ts_before
    assert node_ts_after > owner_ts_before
    assert ss.get().node_name == "Node B"
    assert ss.get().owner_name == "Alice"

