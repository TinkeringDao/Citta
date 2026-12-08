"""Omi Consumer CV1 (Omi2, nRF5340-CLAA) BLE GATT UUIDs and wire primitives."""

from __future__ import annotations

import struct
from enum import IntEnum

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

BUTTON_SERVICE_UUID = "23BA7924-0000-1000-7450-346EAC492E92"
BUTTON_TRIGGER_UUID = "23BA7925-0000-1000-7450-346EAC492E92"

HAPTIC_SERVICE_UUID = "CAB1AB95-2EA5-4F4D-BB56-874B72CFC984"
HAPTIC_PLAY_UUID = "CAB1AB96-2EA5-4F4D-BB56-874B72CFC984"

STORAGE_SERVICE_UUID = "30295780-4301-EABD-2904-2849ADFEAE43"
STORAGE_DATA_CTRL_UUID = "30295781-4301-EABD-2904-2849ADFEAE43"
STORAGE_STATUS_UUID = "30295782-4301-EABD-2904-2849ADFEAE43"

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


def parse_telemetry_uptime_sec(raw_38b: bytes) -> int:
    """Extract current_uptime_sec (u32 LE at bytes[14..17]) from 19B10041 telemetry."""
    if len(raw_38b) < 18:
        raise ValueError(f"Expected >=18-byte telemetry payload, got {len(raw_38b)} bytes")
    (uptime_sec,) = struct.unpack_from("<I", raw_38b, 14)
    return uptime_sec
