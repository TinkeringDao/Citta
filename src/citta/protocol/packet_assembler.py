"""Omi 19B10001 BLE GATT Opus packet reassembler and 5-minute retroactive RAM ring buffer."""

from __future__ import annotations

import struct
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AssembledOpusFrame:
    """Reassembled Opus frame with originating packet sequence and arrival timestamp."""

    packet_number: int
    payload: bytes
    timestamp_ms: int


class OmiPacketAssembler:
    """Reassembles Omi 19B10001 notifications ([pkt_num:u16 LE][frag_idx:u8][payload...]).

    Supports both single-notification frames (MTU >= 247, frag_idx == 0, len < threshold)
    and multi-fragment frames where firmware increments both packet_number and
    fragment_index on each fragment (transport.c:1607).
    """

    def __init__(self, fragment_size_threshold: int = 160) -> None:
        self._fragment_size_threshold = fragment_size_threshold
        self._pending_pkt_num: int | None = None
        self._pending_ts_ms: int = 0
        self._pending_fragments: list[bytes] = []

    def _is_multi_fragment_start(self, payload: bytes) -> bool:
        return len(payload) >= self._fragment_size_threshold

    def push(self, notification: bytes, now_ms: int) -> list[AssembledOpusFrame]:
        """Push a raw 19B10001 BLE notification and return any completed Opus frames."""
        if len(notification) < 3:
            raise ValueError(f"Audio notification must be >= 3 bytes, got {len(notification)}")

        pkt_num, frag_idx = struct.unpack_from("<HB", notification, 0)
        payload = notification[3:]
        emitted: list[AssembledOpusFrame] = []

        if frag_idx == 0:
            if self._pending_fragments:
                emitted.append(
                    AssembledOpusFrame(
                        packet_number=self._pending_pkt_num if self._pending_pkt_num is not None else pkt_num,
                        payload=b"".join(self._pending_fragments),
                        timestamp_ms=self._pending_ts_ms,
                    )
                )
                self._pending_pkt_num = None
                self._pending_fragments = []

            if self._is_multi_fragment_start(payload):
                self._pending_pkt_num = pkt_num
                self._pending_ts_ms = now_ms
                self._pending_fragments = [payload]
                return emitted

            emitted.append(
                AssembledOpusFrame(
                    packet_number=pkt_num,
                    payload=payload,
                    timestamp_ms=now_ms,
                )
            )
            return emitted

        # Continuation fragment (frag_idx > 0)
        if not self._pending_fragments:
            self._pending_pkt_num = pkt_num
            self._pending_ts_ms = now_ms
        self._pending_fragments.append(payload)
        return []

    def flush(self) -> list[AssembledOpusFrame]:
        """Flush any buffered multi-fragment frame."""
        if not self._pending_fragments or self._pending_pkt_num is None:
            return []
        frame = AssembledOpusFrame(
            packet_number=self._pending_pkt_num,
            payload=b"".join(self._pending_fragments),
            timestamp_ms=self._pending_ts_ms,
        )
        self._pending_pkt_num = None
        self._pending_fragments = []
        return [frame]


class RetroactiveRingBuffer:
    """Rolling 5-minute (300,000 ms) Opus RAM ring buffer for retroactive bookmarking."""

    def __init__(self, max_duration_ms: int = 300_000) -> None:
        self.max_duration_ms = max_duration_ms
        self._frames: deque[AssembledOpusFrame] = deque()

    def append(self, frame: AssembledOpusFrame) -> None:
        """Append an Opus frame and evict frames older than max_duration_ms."""
        self._frames.append(frame)
        cutoff_ms = frame.timestamp_ms - self.max_duration_ms
        while self._frames and self._frames[0].timestamp_ms <= cutoff_ms:
            self._frames.popleft()

    def slice_window(
        self,
        center_ms: int,
        pre_ms: int = 120_000,
        post_ms: int = 60_000,
    ) -> list[AssembledOpusFrame]:
        """Slice frames within [center_ms - pre_ms, center_ms + post_ms] inclusive."""
        start_ms = center_ms - pre_ms
        end_ms = center_ms + post_ms
        return [f for f in self._frames if start_ms <= f.timestamp_ms <= end_ms]

    def __len__(self) -> int:
        return len(self._frames)
