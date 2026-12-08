"""SSRF egress protection, sliding-window rate limiting, and HTTP security headers."""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from collections import deque
from collections.abc import Callable
from urllib.parse import urlparse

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


class EgressBlockedError(ValueError):
    """Raised when an owner-supplied outbound URL violates SSRF egress policy."""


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


def validate_egress_url(
    raw_url: str,
    *,
    allow_private: bool = False,
    resolve_dns: bool = True,
    resolver: Callable[[str, int], list] | None = None,
) -> str:
    """Validate an outbound URL against scheme, hostname, and IP SSRF rules.

    Returns the normalized URL string on success or raises EgressBlockedError.
    """
    url = (raw_url or "").strip()
    if not url or len(url) > 2048:
        raise EgressBlockedError("URL must be non-empty and at most 2048 characters.")
    if any(ch in url for ch in ("\r", "\n", "\x00", " ")):
        raise EgressBlockedError("URL contains disallowed whitespace or control characters.")

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise EgressBlockedError(f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed.")
    if not parsed.hostname:
        raise EgressBlockedError("URL must include a valid hostname.")
    if parsed.username or parsed.password:
        raise EgressBlockedError("Embedded credentials in URLs are forbidden; pass tokens via dedicated headers.")

    host = parsed.hostname.lower().rstrip(".")
    if host in CLOUD_METADATA_HOSTS:
        raise EgressBlockedError(f"Hostname '{host}' is blocked (cloud metadata endpoint).")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not (1 <= port <= 65535):
        raise EgressBlockedError("Invalid port number.")

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        _check_ip(ip_obj, allow_private=allow_private)
        return url

    if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost"):
        if not allow_private:
            raise EgressBlockedError(
                "Loopback hostnames are blocked unless CITTA_ALLOW_PRIVATE_EGRESS=true."
            )
        return url

    if resolve_dns:
        lookup = resolver or (lambda h, p: socket.getaddrinfo(h, p, type=socket.SOCK_STREAM))
        try:
            infos = lookup(host, port)
        except OSError as exc:
            raise EgressBlockedError(f"Could not resolve hostname '{host}': {exc}") from exc
        if not infos:
            raise EgressBlockedError(f"Hostname '{host}' did not resolve to any address.")
        for info in infos:
            sockaddr = info[4]
            resolved_ip = ipaddress.ip_address(sockaddr[0])
            _check_ip(resolved_ip, allow_private=allow_private)

    return url


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter with optional failure lockout."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lockouts: dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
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
            # Prune stale keys periodically to bound memory under spray attacks
            if len(self._hits) > 4096:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
                for k in stale[:2048]:
                    self._hits.pop(k, None)
            return True

    def lockout(self, key: str, duration_seconds: float, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._lockouts[key] = ts + duration_seconds

    def is_locked(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            return ts < self._lockouts.get(key, 0.0)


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
