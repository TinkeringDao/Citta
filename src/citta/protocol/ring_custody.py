"""Omi CV1 Generation-3 Raw-Sector Ring Buffer & Custody v1 (30295781) wire protocol."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from citta.protocol.gatt_spec import ButtonEvent

# Storage Control Commands (30295781)
CMD_STOP_SYNC = 0x03
CMD_RING_INFO = 0x10
CMD_RING_READ = 0x11
CMD_RING_ADVANCE = 0x12
CMD_RING_CLEAR = 0x13
CMD_CUSTODY_ENABLE = 0x14
CMD_RING_ADVANCE_ID = 0x15

# Storage Notifications (30295781)
NOTIFY_ACK = 0x01
NOTIFY_INFO = 0x02
NOTIFY_DATA = 0x03
NOTIFY_DONE = 0x04
NOTIFY_READ_BEGIN = 0x05
NOTIFY_LIVE_MARK = 0x06

RING_RECORD_BYTES = 444
RING_PAYLOAD_BYTES = 440
BUTTON_MARKER_SENTINEL = 0xFE
MIN_RING_CUSTODY_FW = (3, 0, 20)
BIT31_UPTIME_MASK = 0x80000000
BIT31_VALUE_MASK = 0x7FFFFFFF


class ProtocolVersionError(ValueError):
    """Raised when attempting Gen-3 Ring Custody commands on firmware < 3.0.20."""


@dataclass(frozen=True, slots=True)
class RingInfo:
    """Parsed 41-byte NOTIFY_INFO (0x02) response from 30295781."""

    read_seq: int
    write_seq: int
    capacity_packets: int
    dropped_packets: int
    packet_size: int
    caps: int
    version: int
    ring_id: int


@dataclass(frozen=True, slots=True)
class UnpackedRingRecord:
    """Unpacked 444-byte SD NAND ring record with reconciled UTC timestamp."""

    timestamp_utc: int
    opus_frames: list[bytes]
    button_markers: list[int]


def _parse_semver(firmware_rev: str) -> tuple[int, int, int]:
    cleaned = firmware_rev.strip().lstrip("vV").split("-")[0]
    parts = cleaned.split(".")
    if len(parts) < 3:
        raise ProtocolVersionError(f"Invalid firmware revision string: {firmware_rev!r}")
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError as exc:
        raise ProtocolVersionError(f"Invalid firmware revision string: {firmware_rev!r}") from exc


def parse_ring_info(raw_41b: bytes) -> RingInfo:
    """Parse 31-byte (FW 3.0.20..3.0.23) or 41-byte (FW 3.0.24+) Big-Endian NOTIFY_INFO (0x02) payload."""
    if len(raw_41b) >= 41:
        (
            notify_code,
            read_seq,
            write_seq,
            capacity_packets,
            dropped_packets,
            packet_size,
            caps,
            version,
            ring_id,
        ) = struct.unpack(">BQQIQHBBQ", raw_41b[:41])
    elif len(raw_41b) == 31:
        (
            notify_code,
            read_seq,
            write_seq,
            capacity_packets,
            dropped_packets,
            packet_size,
        ) = struct.unpack(">BQQIQH", raw_41b)
        caps = 0
        version = 0
        ring_id = 0
    else:
        raise ValueError(f"Expected 31- or 41-byte NOTIFY_INFO payload, got {len(raw_41b)} bytes")
    if notify_code != NOTIFY_INFO:
        raise ValueError(f"Expected NOTIFY_INFO opcode 0x02, got 0x{notify_code:02X}")
    return RingInfo(
        read_seq=read_seq,
        write_seq=write_seq,
        capacity_packets=capacity_packets,
        dropped_packets=dropped_packets,
        packet_size=packet_size,
        caps=caps,
        version=version,
        ring_id=ring_id,
    )


def build_ring_info_cmd() -> bytes:
    """Build 1-byte CMD_RING_INFO (0x10) request."""
    return struct.pack(">B", CMD_RING_INFO)


def build_custody_enable_cmd(version: int = 1, caps_mask: int = 0x0F) -> bytes:
    """Build 3-byte CMD_CUSTODY_ENABLE (0x14) request."""
    return struct.pack(">BBB", CMD_CUSTODY_ENABLE, version, caps_mask)


def build_ring_read_cmd(start_seq: int, max_packets: int = 200) -> bytes:
    """Build 13-byte Big-Endian CMD_RING_READ (0x11) command (or 9-byte if max_packets <= 0)."""
    if max_packets <= 0:
        return struct.pack(">BQ", CMD_RING_READ, start_seq)
    return struct.pack(">BQI", CMD_RING_READ, start_seq, max_packets)


def build_ring_advance_cmd(firmware_rev: str, new_read_seq: int) -> bytes:
    """Build 9-byte Big-Endian CMD_RING_ADVANCE (0x12) command for FW 3.0.20..3.0.23."""
    if _parse_semver(firmware_rev) < MIN_RING_CUSTODY_FW:
        raise ProtocolVersionError(
            f"Firmware {firmware_rev} < 3.0.20: refusing ring advance (0x12/0x15 hazard)"
        )
    return struct.pack(">BQ", CMD_RING_ADVANCE, new_read_seq)


def build_ring_advance_id_cmd(firmware_rev: str, ring_id: int, new_read_seq: int) -> bytes:
    """Build 17-byte Big-Endian CMD_RING_ADVANCE_ID (0x15) command, gated on FW >= 3.0.20."""
    if _parse_semver(firmware_rev) < MIN_RING_CUSTODY_FW:
        raise ProtocolVersionError(
            f"Firmware {firmware_rev} < 3.0.20: refusing ring advance (0x12/0x15 hazard)"
        )
    return struct.pack(">BQQ", CMD_RING_ADVANCE_ID, ring_id, new_read_seq)


def reconcile_record_timestamp(
    raw_be_ts: int,
    connect_utc: int,
    current_uptime_sec: int,
    fallback_anchor_utc: int = 0,
) -> int:
    """Reconcile a 444B record header timestamp against 19B10041 uptime telemetry.

    If bit 31 is 0, raw_be_ts is already a valid UTC epoch timestamp.
    If bit 31 is 1, bits 0..30 store monotonic uptime seconds recorded prior to RTC sync.
    """
    if (raw_be_ts & BIT31_UPTIME_MASK) == 0:
        return raw_be_ts

    record_uptime_sec = raw_be_ts & BIT31_VALUE_MASK
    if record_uptime_sec <= current_uptime_sec:
        return connect_utc - current_uptime_sec + record_uptime_sec

    # Intervening reboot: record_uptime_sec > current_uptime_sec
    if fallback_anchor_utc > 0:
        return min(fallback_anchor_utc + record_uptime_sec, connect_utc)
    return max(0, connect_utc - current_uptime_sec)


def _reaches_zero_padding_tail(payload: bytes | memoryview, pos: int) -> bool:
    """Return True if unpacking frames from pos cleanly reaches the zero-padded record tail."""
    n = len(payload)
    if pos > n:
        return False
    p = pos
    while p < n:
        fl = payload[p]
        if fl == 0x00:
            return all(b == 0 for b in payload[p:])
        if fl == BUTTON_MARKER_SENTINEL:
            return _reaches_zero_padding_tail(payload, p + 6) or _reaches_zero_padding_tail(payload, p + 2)
        if fl > 240 or p + 1 + fl > n:
            return False
        p += 1 + fl
    return True


def _is_6byte_button_marker(payload: bytes | memoryview, offset: int) -> bool:
    """Check if a 0xFE marker at offset is the 6-byte [0xFE, code:u8, ts_sec:u32 BE] format."""
    if offset + 6 > len(payload):
        return False
    b2 = payload[offset + 2]
    ts_bytes = bytes(payload[offset + 2 : offset + 6])
    if b2 == 0x00:
        return ts_bytes != b"\x00\x00\x00\x00" or any(b != 0 for b in payload[offset + 6 :])
    if b2 > 240 and b2 != BUTTON_MARKER_SENTINEL:
        return True
    (ts_val,) = struct.unpack(">I", ts_bytes)
    return bool(ts_val >= 1_000_000_000 and _reaches_zero_padding_tail(payload, offset + 6))


def unpack_ring_record(
    raw_444b: bytes,
    connect_utc: int = 0,
    current_uptime_sec: int = 0,
    fallback_anchor_utc: int = 0,
) -> UnpackedRingRecord:
    """Unpack a 444-byte Gen-3 SD NAND ring record (or 445-byte NOTIFY_DATA packet)."""
    if len(raw_444b) == RING_RECORD_BYTES + 1 and raw_444b[0] == NOTIFY_DATA:
        record = raw_444b[1:]
    elif len(raw_444b) == RING_RECORD_BYTES:
        record = raw_444b
    else:
        raise ValueError(f"Expected 444-byte ring record, got {len(raw_444b)} bytes")

    (raw_be_ts,) = struct.unpack_from(">I", record, 0)
    timestamp_utc = reconcile_record_timestamp(
        raw_be_ts=raw_be_ts,
        connect_utc=connect_utc,
        current_uptime_sec=current_uptime_sec,
        fallback_anchor_utc=fallback_anchor_utc,
    )

    payload = record[4:]
    opus_frames: list[bytes] = []
    button_markers: list[int] = []
    offset = 0

    while offset < RING_PAYLOAD_BYTES:
        frame_len = payload[offset]
        if frame_len == 0x00:
            break
        if frame_len == BUTTON_MARKER_SENTINEL:
            if offset + 1 >= RING_PAYLOAD_BYTES:
                break
            raw_code = payload[offset + 1]
            try:
                marker: int = ButtonEvent(raw_code)
            except ValueError:
                marker = raw_code
            button_markers.append(marker)
            if _is_6byte_button_marker(payload, offset):
                offset += 6
            else:
                offset += 2
            continue
        if frame_len > 240 or offset + 1 + frame_len > RING_PAYLOAD_BYTES:
            break
        opus_frames.append(bytes(payload[offset + 1 : offset + 1 + frame_len]))
        offset += 1 + frame_len

    return UnpackedRingRecord(
        timestamp_utc=timestamp_utc,
        opus_frames=opus_frames,
        button_markers=button_markers,
    )


class RingCustodySession:
    """Stateful Gen-3 Ring Custody v1 session helper for 30295781 sync and advance."""

    def __init__(self, firmware_rev: str = "3.0.24", ring_id: int = 0) -> None:
        self.firmware_rev = firmware_rev
        self.ring_id = ring_id

    def build_advance_id_cmd(self, new_read_seq: int) -> bytes:
        """Build 17-byte Big-Endian CMD_RING_ADVANCE_ID (0x15) command."""
        return build_ring_advance_id_cmd(self.firmware_rev, self.ring_id, new_read_seq)

    def unpack_record(
        self,
        raw_444b: bytes,
        connect_utc: int = 0,
        current_uptime_sec: int = 0,
        fallback_anchor_utc: int = 0,
    ) -> UnpackedRingRecord:
        return unpack_ring_record(
            raw_444b=raw_444b,
            connect_utc=connect_utc,
            current_uptime_sec=current_uptime_sec,
            fallback_anchor_utc=fallback_anchor_utc,
        )


unpack_444b_record = unpack_ring_record
