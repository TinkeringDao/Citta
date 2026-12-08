"""Optional local mDNS (_citta._tcp.local.) announcer for zero-IP Android app discovery."""

from __future__ import annotations

import logging
import socket
from typing import Any

logger = logging.getLogger(__name__)


class MdnsAnnouncer:
    """Publishes `_citta._tcp.local.` on LAN when zeroconf is enabled."""

    def __init__(self, *, node_name: str, port: int, tailscale_url: str = "") -> None:
        self.node_name = node_name
        self.port = port
        self.tailscale_url = tailscale_url
        self._zc: Any = None
        self._info: Any = None

    def start(self) -> None:
        try:
            from zeroconf import ServiceInfo, Zeroconf

            ip = self._detect_lan_ip()
            if not ip:
                return
            props = {"v": "1", "name": self.node_name}
            if self.tailscale_url:
                props["ts"] = self.tailscale_url
            safe_host = socket.gethostname().split(".")[0]
            self._info = ServiceInfo(
                "_citta._tcp.local.",
                f"{safe_host}._citta._tcp.local.",
                addresses=[socket.inet_aton(ip)],
                port=self.port,
                properties=props,
            )
            self._zc = Zeroconf()
            self._zc.register_service(self._info)
            logger.info("mDNS announced _citta._tcp.local. at %s:%d", ip, self.port)
        except Exception as exc:
            logger.debug("mDNS advertisement skipped: %s", exc)

    def stop(self) -> None:
        if self._zc is not None and self._info is not None:
            try:
                self._zc.unregister_service(self._info)
                self._zc.close()
            except Exception as exc:
                logger.debug("mDNS shutdown error ignored: %s", exc)
        self._zc = None
        self._info = None

    @staticmethod
    def _detect_lan_ip() -> str:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("192.0.2.1", 80))
                return s.getsockname()[0]
        except OSError:
            return ""
