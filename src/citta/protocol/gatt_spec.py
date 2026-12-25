"""Omi Consumer CV1 (Omi2, nRF5340-CLAA) BLE GATT UUIDs and wire primitives."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

# Primary Services & Characteristics (Spec §4.1)
AUDIO_SERVICE_UUID = "19B10000-E8F2-537E-4F6C-D104768A1214"
AUDIO_DATA_STREAM_UUID = "19B10001-E8F2-537E-4F6C-D104768A1214"
AUDIO_CODEC_UUID = "19B10002-E8F2-537E-4F6C-D104768A1214"

SETTINGS_SERVICE_UUID = "19B10010-E8F2-537E-4F6C-D104768A1214"
LED_DIM_RATIO_UUID = "19B10011-E8F2-537E-4F6C-D104768A1214"
MIC_GAIN_UUID = "19B10012-E8F2-537E-4F6C-D104768A1214"
CHARGING_STATE_UUID = "19B10013-E8F2-537E-4F6C-D104768A1214"
DEVICE_NAME_UUID = "19B10014-E8F2-537E-4F6C-D104768A1214"
CAPTURE_MUTE_UUID = "19B10015-E8F2-537E-4F6C-D104768A1214"
POWER_CONTROL_UUID = "19B10016-E8F2-537E-4F6C-D104768A1214"

FEATURES_SERVICE_UUID = "19B10020-E8F2-537E-4F6C-D104768A1214"
FEATURES_BITMASK_UUID = "19B10021-E8F2-537E-4F6C-D104768A1214"

TIME_SYNC_SERVICE_UUID = "19B10030-E8F2-537E-4F6C-D104768A1214"
TIME_SYNC_WRITE_UUID = "19B10031-E8F2-537E-4F6C-D104768A1214"
TIME_SYNC_READ_UUID = "19B10032-E8F2-537E-4F6C-D104768A1214"

DIAGNOSTICS_SERVICE_UUID = "19B10040-E8F2-537E-4F6C-D104768A1214"
DEVICE_TELEMETRY_UUID = "19B10041-E8F2-537E-4F6C-D104768A1214"
RECOVERY_STATE_UUID = "19B10042-E8F2-537E-4F6C-D104768A1214"
BOOT_IDENTITY_UUID = "19B10043-E8F2-537E-4F6C-D104768A1214"

BUTTON_SERVICE_UUID = "23BA7924-0000-1000-7450-346EAC492E92"
BUTTON_TRIGGER_UUID = "23BA7925-0000-1000-7450-346EAC492E92"

HAPTIC_SERVICE_UUID = "CAB1AB95-2EA5-4F4D-BB56-874B72CFC984"
HAPTIC_PLAY_UUID = "CAB1AB96-2EA5-4F4D-BB56-874B72CFC984"

STORAGE_SERVICE_UUID = "30295780-4301-EABD-2904-2849ADFEAE43"
STORAGE_DATA_CTRL_UUID = "30295781-4301-EABD-2904-2849ADFEAE43"
STORAGE_STATUS_UUID = "30295782-4301-EABD-2904-2849ADFEAE43"

# Citta Custom Firmware v3.0.27+ Services (LSM6DS3TR-C IMU & nRF7002 Wi-Fi 6)
CITTA_IMU_SERVICE_UUID = "32403790-0000-1000-7450-BF445E5829A2"
CITTA_IMU_DATA_UUID = "32403791-0000-1000-7450-BF445E5829A2"

CITTA_WIFI_SERVICE_UUID = "19B10050-E8F2-537E-4F6C-D104768A1214"
CITTA_WIFI_CTRL_UUID = "19B10051-E8F2-537E-4F6C-D104768A1214"
CITTA_WIFI_STATUS_UUID = "19B10052-E8F2-537E-4F6C-D104768A1214"

DIS_FIRMWARE_REV_UUID = "00002A26-0000-1000-8000-00805F9B34FB"
BATTERY_LEVEL_UUID = "00002A19-0000-1000-8000-00805F9B34FB"

# Audio Codec IDs on 19B10002
CODEC_ID_OPUS_160 = 20
CODEC_ID_OPUS_FS320 = 21


class ButtonEvent(IntEnum):
    """Physical button gesture codes emitted on 23BA7925 (button.c)."""

    SINGLE_TAP = 1
    DOUBLE_TAP = 2
    LONG_TAP = 3
    PRESS = 4
    RELEASE = 5


class HapticPulse(IntEnum):
    """LRA haptic pulse durations written to CAB1AB96."""

    SHORT_100MS = 1
    MEDIUM_300MS = 2
    LONG_500MS = 3


def parse_button_event(raw_8b: bytes) -> ButtonEvent:
    """Parse an 8-byte (int32 LE[2]), 4-byte, or 1-byte button notification from 23BA7925."""
    if len(raw_8b) == 8:
        event_code, _ = struct.unpack("<ii", raw_8b)
        if event_code not in (1, 2, 3, 4, 5):
            be_code, _ = struct.unpack(">ii", raw_8b)
            if be_code in (1, 2, 3, 4, 5):
                event_code = be_code
    elif len(raw_8b) == 4:
        (event_code,) = struct.unpack("<i", raw_8b)
        if event_code not in (1, 2, 3, 4, 5):
            (be_code,) = struct.unpack(">i", raw_8b)
            if be_code in (1, 2, 3, 4, 5):
                event_code = be_code
    elif len(raw_8b) == 1:
        event_code = raw_8b[0]
    else:
        raise ValueError(f"Expected 8-byte button event payload, got {len(raw_8b)} bytes")
    return ButtonEvent(event_code)


_PHY_LABELS: dict[int, str] = {
    1: "1M",
    2: "2M",
    4: "Coded",
}

_BOOTSTATE_LABELS: dict[int, str] = {
    0: "unknown",
    1: "SAFE",
    2: "GOOD",
    3: "DFU_TRIAL",
}

_LATCH_REASON_LABELS: dict[int, str] = {
    0: "none",
    1: "crash_loop",
    2: "button",
    3: "sim",
}

_UPDATE_OUTCOME_LABELS: dict[int, str] = {
    0: "unknown",
    1: "unchanged",
    2: "updated",
    3: "not_installed",
}

_BOOT_IDENTITY_STATUS_LABELS: dict[int, str] = {
    0: "unsupported",
    1: "ok",
    2: "unreadable",
    3: "error",
    4: "not_ready",
}

_FEATURE_BITS: tuple[tuple[int, str], ...] = (
    (0, "speaker"),
    (1, "accelerometer"),
    (2, "button"),
    (3, "battery"),
    (4, "usb"),
    (5, "haptic"),
    (6, "offline_storage"),
    (7, "led_dimming"),
    (8, "mic_gain"),
    (9, "device_name"),
    (10, "capture_mute"),
    (11, "power_control"),
    (12, "wifi"),
)

_MOTION_STATE_LABELS: dict[int, str] = {
    0: "on_desk",
    1: "worn",
    2: "walking",
    3: "charging",
}

_WIFI_STATE_LABELS: dict[int, str] = {
    0: "idle_off",
    1: "scanning",
    2: "connecting",
    3: "syncing_sd",
    4: "completed",
    5: "error",
}

_DORMANT_PCB_HARDWARE: tuple[str, ...] = (
    "ST LSM6DS3TR-C 6-axis IMU + temperature sensor (dormant in stock firmware; used only for System OFF RTC clock)",
    "Nordic nRF7002 Wi-Fi 6 transceiver (soldered on PCB; disabled in stock firmware)",
    "2x TDK T5838 PDM microphones with hardware AAD acoustic sleep (<75 dB silence gating)",
)


@dataclass(frozen=True)
class DiagnosticsSnapshot:
    """Decoded 38-byte 19B10041 snapshot matching firmware omi_diagnostics_pack()."""

    version: int
    reset_cause: int
    reset_cause_label: str
    uptime_sec: int
    battery_mv: int | None
    charging: bool | None
    mic_overrun_count: int
    ble_tx_drop_count: int
    storage_error_count: int
    conn_interval_ms: float | None
    conn_latency: int | None
    conn_timeout_ms: int | None
    tx_phy_label: str
    rx_phy_label: str


@dataclass(frozen=True)
class RecoveryDiagnosticsSnapshot:
    """Decoded 96-byte 19B10042 recovery + omi_boot_record snapshot."""

    schema_version: int
    safe_mode_active: bool
    safe_mode_latched: bool
    bootstate_label: str
    safe_boot_count: int
    safe_reset_reason: int
    latch_reason_label: str
    total_boot_count: int
    reset_reason: int
    last_fatal: bool
    safe_reason: int
    nor_read_failures: int
    sd_init_failures: int
    current_fw: str
    previous_fw: str
    update_outcome_label: str
    upload_pending: bool


@dataclass(frozen=True)
class BootIdentitySnapshot:
    """Decoded 44-byte 19B10043 bootloader SHA-256 identity measurement."""

    schema_version: int
    status_label: str
    sha256_hex: str | None


@dataclass(frozen=True)
class ImuTelemetrySnapshot:
    """Decoded 20-byte 32403791 Citta LSM6DS3TR-C motion, pedometer, temp & tap packet."""

    version: int
    motion_state: int
    motion_state_label: str
    step_count: int
    accel_mg_x: int
    accel_mg_y: int
    accel_mg_z: int
    motion_variance_mg: int
    temp_c: float
    tap_count: int
    stationary_sec: int


@dataclass(frozen=True)
class WifiStatusSnapshot:
    """Decoded 32-byte 19B10052 Citta nRF7002 Wi-Fi 6 scan/sync status packet."""

    version: int
    scan_supported: bool
    tcp_sync_supported: bool
    state: int
    state_label: str
    last_err: int
    ap_count: int
    strongest_rssi: int | None
    strongest_channel: int
    strongest_bssid: str | None
    synced_records: int
    strongest_ssid: str


def decode_reset_cause(mask: int) -> str:
    """Translate Zephyr hwinfo_get_reset_cause() RESET_* flags (19B10041 [1..4]) into plain English."""
    if mask == 0xFFFFFFFF:
        return "Unavailable"
    if mask == 0:
        return "Cold power-on / battery boot"
    if mask & 0x10:
        return "Watchdog timeout reset"
    if mask & 0x100:
        return "CPU lockup reset"
    if mask & 0x04:
        return "Low-voltage brownout reset"
    if mask & 0x02:
        return "Software reboot"
    if mask & 0x01:
        return "Hardware pin reset"
    if mask & 0x80:
        return "Woke from System OFF (button or dock)"
    if mask & 0x08:
        return "Power-on reset"
    if mask & 0x20:
        return "Debug interface wake"
    if mask & 0x40:
        return "Security reset"
    return f"Reset flags (0x{mask:x})"


def parse_telemetry_uptime_sec(raw_38b: bytes) -> int:
    """Extract current_uptime_sec (u32 LE at bytes[5..8]) from 19B10041 diagnostics."""
    if len(raw_38b) < 9:
        raise ValueError(f"Expected >=9-byte diagnostics payload, got {len(raw_38b)} bytes")
    (uptime_sec,) = struct.unpack_from("<I", raw_38b, 5)
    return int(uptime_sec)


def parse_diagnostics_snapshot(raw_diag: bytes) -> DiagnosticsSnapshot:
    """Parse append-only 19B10041 diagnostics packet (25B base, 30B battery ext, 38B conn tail)."""
    if len(raw_diag) < 25:
        raise ValueError(f"Expected >=25-byte diagnostics payload, got {len(raw_diag)} bytes")
    version = raw_diag[0]
    (reset_cause,) = struct.unpack_from("<I", raw_diag, 1)
    (uptime_sec,) = struct.unpack_from("<I", raw_diag, 5)
    (raw_mv,) = struct.unpack_from("<H", raw_diag, 9)
    raw_chg = raw_diag[11]
    (mic_overruns,) = struct.unpack_from("<I", raw_diag, 13)
    (ble_drops,) = struct.unpack_from("<I", raw_diag, 17)
    (storage_errs,) = struct.unpack_from("<I", raw_diag, 21)

    conn_interval_ms: float | None = None
    conn_latency: int | None = None
    conn_timeout_ms: int | None = None
    tx_phy_label = "unknown"
    rx_phy_label = "unknown"
    if len(raw_diag) >= 38:
        (raw_ci,) = struct.unpack_from("<H", raw_diag, 30)
        (raw_lat,) = struct.unpack_from("<H", raw_diag, 32)
        (raw_to,) = struct.unpack_from("<H", raw_diag, 34)
        conn_interval_ms = None if raw_ci == 0xFFFF else round(raw_ci * 1.25, 2)
        conn_latency = None if raw_lat == 0xFFFF else int(raw_lat)
        conn_timeout_ms = None if raw_to == 0xFFFF else int(raw_to) * 10
        tx_phy_label = _PHY_LABELS.get(int(raw_diag[36]), "unknown")
        rx_phy_label = _PHY_LABELS.get(int(raw_diag[37]), "unknown")

    battery_mv = None if raw_mv == 0xFFFF else int(raw_mv)
    charging = None if raw_chg == 0xFF else bool(raw_chg != 0)

    return DiagnosticsSnapshot(
        version=int(version),
        reset_cause=int(reset_cause),
        reset_cause_label=decode_reset_cause(int(reset_cause)),
        uptime_sec=int(uptime_sec),
        battery_mv=battery_mv,
        charging=charging,
        mic_overrun_count=int(mic_overruns),
        ble_tx_drop_count=int(ble_drops),
        storage_error_count=int(storage_errs),
        conn_interval_ms=conn_interval_ms,
        conn_latency=conn_latency,
        conn_timeout_ms=conn_timeout_ms,
        tx_phy_label=tx_phy_label,
        rx_phy_label=rx_phy_label,
    )


def parse_recovery_diagnostics(raw_96b: bytes) -> RecoveryDiagnosticsSnapshot:
    """Parse exact 96-byte 19B10042 recovery + omi_boot_record payload."""
    if len(raw_96b) < 96:
        raise ValueError(f"Expected 96-byte recovery payload, got {len(raw_96b)} bytes")
    schema_version = int(raw_96b[0])
    safe_active = bool(raw_96b[1] != 0)
    safe_latched = bool(raw_96b[2] != 0)
    bootstate = int(raw_96b[3])
    (safe_boot_count,) = struct.unpack_from("<I", raw_96b, 4)
    (safe_reset_reason,) = struct.unpack_from("<I", raw_96b, 8)
    (latch_reason,) = struct.unpack_from("<I", raw_96b, 12)

    rec = raw_96b[16:96]
    outcome = int(rec[2])
    (total_boot_count,) = struct.unpack_from("<I", rec, 4)
    (reset_reason,) = struct.unpack_from("<I", rec, 8)
    (last_fatal,) = struct.unpack_from("<I", rec, 12)
    (safe_reason,) = struct.unpack_from("<I", rec, 16)
    (nor_read_failures,) = struct.unpack_from("<I", rec, 20)
    (sd_init_failures,) = struct.unpack_from("<I", rec, 24)
    current_fw = bytes(rec[28:44]).split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
    previous_fw = bytes(rec[52:68]).split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
    upload_pending = bool(rec[76] != 0)

    return RecoveryDiagnosticsSnapshot(
        schema_version=schema_version,
        safe_mode_active=safe_active,
        safe_mode_latched=safe_latched,
        bootstate_label=_BOOTSTATE_LABELS.get(bootstate, "unknown"),
        safe_boot_count=int(safe_boot_count),
        safe_reset_reason=int(safe_reset_reason),
        latch_reason_label=_LATCH_REASON_LABELS.get(int(latch_reason), "unknown"),
        total_boot_count=int(total_boot_count),
        reset_reason=int(reset_reason),
        last_fatal=bool(last_fatal != 0),
        safe_reason=int(safe_reason),
        nor_read_failures=int(nor_read_failures),
        sd_init_failures=int(sd_init_failures),
        current_fw=current_fw,
        previous_fw=previous_fw,
        update_outcome_label=_UPDATE_OUTCOME_LABELS.get(outcome, "unknown"),
        upload_pending=upload_pending,
    )


def parse_boot_identity(raw_44b: bytes) -> BootIdentitySnapshot:
    """Parse exact 44-byte 19B10043 bootloader SHA-256 identity payload."""
    if len(raw_44b) < 44:
        raise ValueError(f"Expected 44-byte boot identity payload, got {len(raw_44b)} bytes")
    schema_version = int(raw_44b[0])
    status = int(raw_44b[1])
    status_label = _BOOT_IDENTITY_STATUS_LABELS.get(status, "error")
    sha256_hex = bytes(raw_44b[12:44]).hex() if status == 1 else None
    return BootIdentitySnapshot(
        schema_version=schema_version,
        status_label=status_label,
        sha256_hex=sha256_hex,
    )


def parse_imu_telemetry(raw_20b: bytes) -> ImuTelemetrySnapshot:
    """Parse exact 20-byte 32403791 Citta LSM6DS3TR-C telemetry packet."""
    if len(raw_20b) < 20:
        raise ValueError(f"Expected 20-byte IMU payload, got {len(raw_20b)} bytes")
    ver, mstate, steps, ax, ay, az, var_mg, temp_cc, taps, stat_sec = struct.unpack_from(
        "<BBIhhhHhHH", raw_20b, 0
    )
    return ImuTelemetrySnapshot(
        version=int(ver),
        motion_state=int(mstate),
        motion_state_label=_MOTION_STATE_LABELS.get(int(mstate), "unknown"),
        step_count=int(steps),
        accel_mg_x=int(ax),
        accel_mg_y=int(ay),
        accel_mg_z=int(az),
        motion_variance_mg=int(var_mg),
        temp_c=round(float(temp_cc) / 100.0, 2),
        tap_count=int(taps),
        stationary_sec=int(stat_sec),
    )


def parse_wifi_status(raw_32b: bytes) -> WifiStatusSnapshot:
    """Parse exact 32-byte 19B10052 Citta nRF7002 Wi-Fi 6 status packet."""
    if len(raw_32b) < 32:
        raise ValueError(f"Expected 32-byte Wi-Fi status payload, got {len(raw_32b)} bytes")
    ver, caps, st, last_err, ap_cnt, rssi, ch, _res = struct.unpack_from("<BBBbBbBB", raw_32b, 0)
    bssid_bytes = bytes(raw_32b[8:14])
    bssid = ":".join(f"{b:02X}" for b in bssid_bytes) if any(bssid_bytes) else None
    (synced_recs,) = struct.unpack_from("<I", raw_32b, 14)
    ssid = bytes(raw_32b[18:32]).split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
    return WifiStatusSnapshot(
        version=int(ver),
        scan_supported=bool(caps & 0x01),
        tcp_sync_supported=bool(caps & 0x02),
        state=int(st),
        state_label=_WIFI_STATE_LABELS.get(int(st), "unknown"),
        last_err=int(last_err),
        ap_count=int(ap_cnt),
        strongest_rssi=None if rssi == 0 else int(rssi),
        strongest_channel=int(ch),
        strongest_bssid=bssid,
        synced_records=int(synced_recs),
        strongest_ssid=ssid,
    )


def decode_features_bitmask(mask: int) -> dict[str, Any]:
    """Decode OMI_FEATURE_* bitmask (19B10021) plus active vs dormant PCB silicon metadata."""
    enabled: list[str] = []
    inactive: list[str] = []
    for bit, name in _FEATURE_BITS:
        if mask & (1 << bit):
            enabled.append(name)
        else:
            inactive.append(name)

    active_citta: list[str] = []
    dormant: list[str] = []
    if mask & (1 << 1):
        active_citta.append("ST LSM6DS3TR-C 6-axis IMU + hardware pedometer + temperature (32403791)")
    else:
        dormant.append(_DORMANT_PCB_HARDWARE[0])

    if mask & (1 << 12):
        active_citta.append("Nordic nRF7002 Wi-Fi 6 power-gated radio (19B10050)")
    else:
        dormant.append(_DORMANT_PCB_HARDWARE[1])

    dormant.append(_DORMANT_PCB_HARDWARE[2])
    return {
        "bitmask": int(mask),
        "enabled": enabled,
        "inactive_in_firmware": inactive,
        "active_citta_silicon": active_citta,
        "dormant_pcb_hardware": dormant,
    }
