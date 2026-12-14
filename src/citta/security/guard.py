"""SSRF egress protection (DNS-pinned + per-hop redirect validation), rate limiting, and security headers."""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import httpx
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

CLOUD_METADATA_HOSTS = {
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
}

ALWAYS_BLOCKED_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # AWS/GCP/Azure link-local & metadata
    ipaddress.ip_network("224.0.0.0/4"),     # multicast
    ipaddress.ip_network("240.0.0.0/4"),     # reserved
    ipaddress.ip_network("255.255.255.255/32"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("fe80::/10"),       # IPv6 link-local
    ipaddress.ip_network("ff00::/8"),        # IPv6 multicast
    ipaddress.ip_network("fd00:ec2::/32"),   # AWS IPv6 IMDS
)

PRIVATE_OR_LOOPBACK_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),   # CGNAT / Tailscale
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),        # IPv6 ULA
)

REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
CROSS_ORIGIN_STRIP_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "api-key",
        "x-api-key",
        "x-citta-signature",
        "x-citta-supervisor-secret",
    }
)


class EgressBlockedError(ValueError):
    """Raised when an outbound URL or redirect hop violates SSRF egress policy."""


@dataclass(frozen=True)
class ValidatedEgressTarget:
    """Normalized outbound target pinned to a validated resolved IP address."""

    url: str
    scheme: str
    host: str
    port: int
    pinned_ip: str | None = None

    @property
    def origin(self) -> tuple[str, str, int]:
        return (self.scheme, self.host, self.port)

    @property
    def host_header(self) -> str:
        formatted = f"[{self.host}]" if ":" in self.host else self.host
        default_port = 443 if self.scheme == "https" else 80
        return formatted if self.port == default_port else f"{formatted}:{self.port}"


def _is_in_nets(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    nets: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return any(addr in net for net in nets if addr.version == net.version)


def _check_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_private: bool,
) -> None:
    if _is_in_nets(addr, ALWAYS_BLOCKED_NETS):
        raise EgressBlockedError(f"Destination IP {addr} is permanently blocked (metadata/link-local/reserved).")
    if not allow_private and _is_in_nets(addr, PRIVATE_OR_LOOPBACK_NETS):
        raise EgressBlockedError(
            f"Destination IP {addr} is in a private or loopback range. "
            "Enable CITTA_ALLOW_PRIVATE_EGRESS=true to allow local/LAN/Tailscale backends."
        )


def _host_matches_allowlist(host: str, allowed_hosts: Iterable[str]) -> bool:
    for pattern in allowed_hosts:
        clean = pattern.strip().lower().rstrip(".")
        if not clean:
            continue
        if clean.startswith("."):
            suffix = clean[1:]
            if host == suffix or host.endswith(f".{suffix}"):
                return True
        elif host == clean:
            return True
    return False


def resolve_and_validate_egress_url(
    raw_url: str,
    *,
    allow_private: bool = False,
    require_https: bool = False,
    allowed_hosts: Iterable[str] | None = None,
    resolve_dns: bool = True,
    resolver: Callable[[str, int], list] | None = None,
) -> ValidatedEgressTarget:
    """Validate an outbound URL and return a DNS-pinned target for safe HTTP egress.

    When `resolve_dns=True`, resolves DNS once, checks EVERY returned IP against the
    SSRF policy (rejecting the whole host if any record points to a blocked range), and
    returns a `ValidatedEgressTarget` carrying the validated `pinned_ip` so callers can
    connect directly without a second TOCTOU DNS lookup.
    """
    url = (raw_url or "").strip()
    if not url or len(url) > 2048:
        raise EgressBlockedError("URL must be non-empty and at most 2048 characters.")
    if any(ch in url for ch in ("\r", "\n", "\x00", " ")):
        raise EgressBlockedError("URL contains disallowed whitespace or control characters.")

    parsed = urlparse(url)
    allowed_schemes = ("https",) if require_https else ("http", "https")
    if parsed.scheme not in allowed_schemes:
        raise EgressBlockedError(
            f"Unsupported URL scheme '{parsed.scheme}'. Allowed: {', '.join(allowed_schemes)}."
        )
    if not parsed.hostname:
        raise EgressBlockedError("URL must include a valid hostname.")
    if parsed.username or parsed.password:
        raise EgressBlockedError("Embedded credentials in URLs are forbidden; pass tokens via dedicated headers.")

    host = parsed.hostname.lower().rstrip(".")
    if host in CLOUD_METADATA_HOSTS:
        raise EgressBlockedError(f"Hostname '{host}' is blocked (cloud metadata endpoint).")

    if allowed_hosts is not None and not _host_matches_allowlist(host, allowed_hosts):
        raise EgressBlockedError(f"Hostname '{host}' is not in the permitted egress allowlist.")

    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise EgressBlockedError("Invalid port number.") from exc
    if not (1 <= port <= 65535):
        raise EgressBlockedError("Invalid port number.")

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        _check_ip(ip_obj, allow_private=allow_private)
        canonical_ip = str(ip_obj.ipv4_mapped or ip_obj) if isinstance(ip_obj, ipaddress.IPv6Address) else str(ip_obj)
        return ValidatedEgressTarget(
            url=url,
            scheme=parsed.scheme,
            host=host,
            port=port,
            pinned_ip=canonical_ip,
        )

    is_localhost = host in ("localhost", "localhost.localdomain") or host.endswith(".localhost")
    if is_localhost and not allow_private:
        raise EgressBlockedError(
            "Loopback hostnames are blocked unless CITTA_ALLOW_PRIVATE_EGRESS=true."
        )

    pinned_ip: str | None = None
    if resolve_dns:
        lookup = resolver or (lambda h, p: socket.getaddrinfo(h, p, type=socket.SOCK_STREAM))
        try:
            infos = lookup(host, port)
        except OSError as exc:
            raise EgressBlockedError(f"Could not resolve hostname '{host}': {exc}") from exc
        if not infos:
            raise EgressBlockedError(f"Hostname '{host}' did not resolve to any address.")

        validated_v4: list[str] = []
        validated_v6: list[str] = []
        for info in infos:
            sockaddr = info[4]
            resolved_ip = ipaddress.ip_address(sockaddr[0])
            _check_ip(resolved_ip, allow_private=allow_private)
            if isinstance(resolved_ip, ipaddress.IPv4Address):
                validated_v4.append(str(resolved_ip))
            elif resolved_ip.ipv4_mapped is not None:
                validated_v4.append(str(resolved_ip.ipv4_mapped))
            else:
                validated_v6.append(str(resolved_ip))

        # Prefer validated IPv4 when available for IPv4-only Docker bridge compatibility
        pinned_ip = validated_v4[0] if validated_v4 else validated_v6[0]

    return ValidatedEgressTarget(
        url=url,
        scheme=parsed.scheme,
        host=host,
        port=port,
        pinned_ip=pinned_ip,
    )


def validate_egress_url(
    raw_url: str,
    *,
    allow_private: bool = False,
    require_https: bool = False,
    allowed_hosts: Iterable[str] | None = None,
    resolve_dns: bool = True,
    resolver: Callable[[str, int], list] | None = None,
) -> str:
    """Validate an outbound URL against scheme, hostname, and IP SSRF rules.

    Returns the normalized URL string on success or raises EgressBlockedError.
    """
    return resolve_and_validate_egress_url(
        raw_url,
        allow_private=allow_private,
        require_https=require_https,
        allowed_hosts=allowed_hosts,
        resolve_dns=resolve_dns,
        resolver=resolver,
    ).url


def _build_pinned_request(
    client: httpx.AsyncClient,
    method: str,
    target: ValidatedEgressTarget,
    *,
    headers: Mapping[str, str] | None = None,
    json: Any = None,
    content: bytes | str | None = None,
) -> httpx.Request:
    """Build an httpx.Request targeting `target.pinned_ip` with preserved Host header and TLS SNI."""
    req_headers: dict[str, str] = {}
    if headers:
        for k, v in headers.items():
            if k.lower() != "host":
                req_headers[k] = v

    extensions: dict[str, Any] = {}
    connect_url = target.url
    if target.pinned_ip is not None:
        parsed = urlparse(target.url)
        ip_netloc = f"[{target.pinned_ip}]" if ":" in target.pinned_ip else target.pinned_ip
        connect_url = urlunparse(
            (
                target.scheme,
                f"{ip_netloc}:{target.port}",
                parsed.path or "/",
                parsed.params,
                parsed.query,
                "",
            )
        )
        req_headers["Host"] = target.host_header
        if target.scheme == "https":
            extensions["sni_hostname"] = target.host

    return client.build_request(
        method,
        connect_url,
        headers=req_headers,
        json=json,
        content=content,
        extensions=extensions,
    )


def _strip_cross_origin_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    if not headers:
        return {}
    return {k: v for k, v in headers.items() if k.lower() not in CROSS_ORIGIN_STRIP_HEADERS}


@asynccontextmanager
async def safe_egress_stream(
    method: str,
    url: str,
    *,
    allow_private: bool = False,
    require_https: bool = False,
    allowed_hosts: Iterable[str] | None = None,
    max_redirects: int = 0,
    headers: Mapping[str, str] | None = None,
    json: Any = None,
    content: bytes | str | None = None,
    timeout: float | httpx.Timeout = 15.0,
    client: httpx.AsyncClient | None = None,
    resolve_dns: bool = True,
    resolver: Callable[[str, int], list] | None = None,
) -> AsyncIterator[httpx.Response]:
    """Execute an SSRF-guarded streaming HTTP request with DNS pinning and per-hop redirect validation.

    - Always sends with `follow_redirects=False` and `trust_env=False` (when managing its own client).
    - Re-resolves and validates every `3xx` `Location` hop against SSRF rules before following.
    - Blocks HTTPS -> HTTP protocol downgrades on redirect hops.
    - Strips sensitive credentials/signatures when a redirect crosses origins.
    - Pins TCP connections directly to the validated IP while preserving `Host` and TLS `sni_hostname`.
    """
    close_client = client is None
    http = client or httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False)

    current_method = method.upper()
    current_url = url
    current_headers: dict[str, str] = dict(headers) if headers else {}
    current_json = json
    current_content = content
    enforce_https = require_https
    active_resp: httpx.Response | None = None

    try:
        for hop in range(max_redirects + 1):
            hop_allowed_hosts = allowed_hosts if hop == 0 else None
            target = resolve_and_validate_egress_url(
                current_url,
                allow_private=allow_private,
                require_https=enforce_https,
                allowed_hosts=hop_allowed_hosts,
                resolve_dns=resolve_dns,
                resolver=resolver,
            )
            if target.scheme == "https":
                # Never allow a redirect chain starting on HTTPS to downgrade to cleartext HTTP
                enforce_https = True

            req = _build_pinned_request(
                http,
                current_method,
                target,
                headers=current_headers,
                json=current_json,
                content=current_content,
            )
            resp = await http.send(req, stream=True, follow_redirects=False)

            if resp.status_code in REDIRECT_STATUS_CODES and "location" in resp.headers:
                location = resp.headers["location"].strip()
                await resp.aclose()
                if max_redirects == 0:
                    raise EgressBlockedError(
                        f"Outbound redirects are disabled for this endpoint (received HTTP {resp.status_code})."
                    )
                if hop >= max_redirects:
                    raise EgressBlockedError(f"Exceeded maximum redirect hops ({max_redirects}).")
                if not location:
                    raise EgressBlockedError("Redirect response had an empty Location header.")

                next_url = urljoin(target.url, location)
                next_parsed = urlparse(next_url)
                next_host = (next_parsed.hostname or "").lower().rstrip(".")
                try:
                    next_port = next_parsed.port or (443 if next_parsed.scheme == "https" else 80)
                except ValueError as exc:
                    raise EgressBlockedError("Redirect target has an invalid port.") from exc

                if (next_parsed.scheme, next_host, next_port) != target.origin:
                    current_headers = _strip_cross_origin_headers(current_headers)

                if resp.status_code == 303 or (
                    resp.status_code in (301, 302) and current_method not in ("GET", "HEAD")
                ):
                    current_method = "GET"
                    current_json = None
                    current_content = None

                current_url = next_url
                continue

            active_resp = resp
            break

        if active_resp is None:
            raise EgressBlockedError("Outbound request did not produce a final response.")

        yield active_resp
    finally:
        if active_resp is not None:
            await active_resp.aclose()
        if close_client:
            await http.aclose()


async def safe_egress_request(
    method: str,
    url: str,
    *,
    allow_private: bool = False,
    require_https: bool = False,
    allowed_hosts: Iterable[str] | None = None,
    max_redirects: int = 0,
    headers: Mapping[str, str] | None = None,
    json: Any = None,
    content: bytes | str | None = None,
    timeout: float | httpx.Timeout = 15.0,
    client: httpx.AsyncClient | None = None,
    resolve_dns: bool = True,
    resolver: Callable[[str, int], list] | None = None,
) -> httpx.Response:
    """Execute an SSRF-guarded buffered HTTP request using DNS pinning and `follow_redirects=False`."""
    async with safe_egress_stream(
        method,
        url,
        allow_private=allow_private,
        require_https=require_https,
        allowed_hosts=allowed_hosts,
        max_redirects=max_redirects,
        headers=headers,
        json=json,
        content=content,
        timeout=timeout,
        client=client,
        resolve_dns=resolve_dns,
        resolver=resolver,
    ) as resp:
        await resp.aread()
        return resp


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter with bounded key storage and failure lockout."""

    def __init__(self, max_requests: int, window_seconds: float, max_keys: int = 4096) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_keys = max(1, int(max_keys))
        self._hits: dict[str, deque[float]] = {}
        self._lockouts: dict[str, float] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, ts: float) -> None:
        cutoff = ts - self.window_seconds
        expired_locks = [k for k, until in self._lockouts.items() if until <= ts]
        for k in expired_locks:
            self._lockouts.pop(k, None)
        if len(self._lockouts) > self.max_keys:
            overflow = len(self._lockouts) - self.max_keys
            for k in sorted(self._lockouts, key=lambda item: self._lockouts[item])[:overflow]:
                self._lockouts.pop(k, None)

        if len(self._hits) > self.max_keys:
            stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
            for k in stale:
                self._hits.pop(k, None)
        if len(self._hits) > self.max_keys:
            overflow = len(self._hits) - self.max_keys
            oldest = sorted(self._hits, key=lambda item: self._hits[item][-1] if self._hits[item] else 0.0)
            for k in oldest[:overflow]:
                self._hits.pop(k, None)

    def allow(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._prune_locked(ts)
            locked_until = self._lockouts.get(key, 0.0)
            if ts < locked_until:
                return False
            bucket = self._hits.setdefault(key, deque())
            cutoff = ts - self.window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(ts)
            self._prune_locked(ts)
            return True

    def lockout(self, key: str, duration_seconds: float, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._lockouts[key] = ts + duration_seconds
            self._prune_locked(ts)

    def is_locked(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            until = self._lockouts.get(key, 0.0)
            if until and until <= ts:
                self._lockouts.pop(key, None)
                return False
            return ts < until


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Attach restrictive security headers and suppress server version banners."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        if request.url.path.startswith(("/v1/", "/v2/", "/mcp")):
            response.headers["Cache-Control"] = "no-store"
        if "server" in response.headers:
            del response.headers["server"]
        return response
