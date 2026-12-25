"""Public-seam tests for Omi CV1 diagnostics parsers, 24h TelemetryLedger, and /v1/ble/telemetry."""

from __future__ import annotations

import struct
import time
from datetime import datetime

from fastapi.testclient import TestClient

from citta.api.server import create_app
from citta.config import RuntimePaths
from citta.memory.store import CittaStore
from citta.protocol import (
    decode_features_bitmask,
    decode_reset_cause,
    parse_boot_identity,
    parse_diagnostics_snapshot,
    parse_imu_telemetry,
    parse_recovery_diagnostics,
    parse_telemetry_uptime_sec,
    parse_wifi_status,
)
from citta.telemetry import TelemetryLedger, _overnight_overlap_sec


def _make_diag_bytes(
    *,
    reset_cause: int = 0x10,
    uptime_sec: int = 3600,
    battery_mv: int = 4020,
    charging: int = 0,
    mic_overruns: int = 2,
    ble_drops: int = 1,
    storage_errs: int = 0,
) -> bytes:
    buf = bytearray(38)
    buf[0] = 1
    struct.pack_into("<I", buf, 1, reset_cause)
    struct.pack_into("<I", buf, 5, uptime_sec)
    struct.pack_into("<H", buf, 9, battery_mv)
    buf[11] = charging
    struct.pack_into("<I", buf, 13, mic_overruns)
    struct.pack_into("<I", buf, 17, ble_drops)
    struct.pack_into("<I", buf, 21, storage_errs)
    buf[25:30] = b"\xff" * 5
    struct.pack_into("<H", buf, 30, 12)   # 15.0 ms
    struct.pack_into("<H", buf, 32, 0)
    struct.pack_into("<H", buf, 34, 600)  # 6000 ms
    buf[36] = 2  # 2M PHY
    buf[37] = 2
    return bytes(buf)


def test_gatt_diagnostics_imu_and_wifi_parsers():
    raw_diag = _make_diag_bytes()
    assert parse_telemetry_uptime_sec(raw_diag) == 3600
    snap = parse_diagnostics_snapshot(raw_diag)
    assert snap.reset_cause_label == "Watchdog timeout reset"
    assert snap.battery_mv == 4020
    assert snap.charging is False
    assert snap.conn_interval_ms == 15.0
    assert snap.tx_phy_label == "2M"
    assert decode_reset_cause(0x04) == "Low-voltage brownout reset"

    # 96-byte recovery snapshot
    rec_buf = bytearray(96)
    rec_buf[0] = 1
    rec_buf[1] = 1  # safe_mode_active
    rec_buf[3] = 1  # SAFE
    struct.pack_into("<I", rec_buf, 16 + 4, 7)  # total_boot_count
    rec_buf[16 + 28 : 16 + 28 + 12] = b"3.0.27-citta"
    rec = parse_recovery_diagnostics(bytes(rec_buf))
    assert rec.safe_mode_active is True
    assert rec.bootstate_label == "SAFE"
    assert rec.total_boot_count == 7
    assert rec.current_fw == "3.0.27-citta"

    # 44-byte boot identity
    boot_buf = bytearray(44)
    boot_buf[0] = 1
    boot_buf[1] = 1
    boot_buf[12:44] = bytes(range(32))
    boot_id = parse_boot_identity(bytes(boot_buf))
    assert boot_id.status_label == "ok"
    assert boot_id.sha256_hex == bytes(range(32)).hex()

    # 20-byte IMU telemetry
    imu_raw = struct.pack("<BBIhhhHhHH", 1, 2, 1234, 10, -20, 995, 45, 2950, 3, 120)
    imu = parse_imu_telemetry(imu_raw)
    assert imu.motion_state_label == "walking"
    assert imu.step_count == 1234
    assert imu.temp_c == 29.5
    assert imu.tap_count == 3

    # 32-byte Wi-Fi status
    wifi_buf = bytearray(32)
    struct.pack_into("<BBBbBbBB", wifi_buf, 0, 1, 0x03, 4, 0, 5, -52, 6, 0)
    wifi_buf[8:14] = bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF])
    struct.pack_into("<I", wifi_buf, 14, 42)
    wifi_buf[18:27] = b"StudioNet"
    wifi = parse_wifi_status(bytes(wifi_buf))
    assert wifi.scan_supported is True
    assert wifi.tcp_sync_supported is True
    assert wifi.state_label == "completed"
    assert wifi.strongest_rssi == -52
    assert wifi.strongest_bssid == "AA:BB:CC:DD:EE:FF"
    assert wifi.synced_records == 42
    assert wifi.strongest_ssid == "StudioNet"

    feats = decode_features_bitmask((1 << 1) | (1 << 12))
    assert "accelerometer" in feats["enabled"]
    assert "wifi" in feats["enabled"]
    assert len(feats["active_citta_silicon"]) == 2


def test_telemetry_ledger_lifecycle_and_exact_overnight_sleep_overlap(tmp_path):
    store = CittaStore(tmp_path / "citta.db")
    ledger = TelemetryLedger(store)
    t0 = int(time.time()) - 7200

    ledger.ingest_snapshot(
        {
            "ble_connected": True,
            "is_charging": False,
            "battery_level": 80,
            "rssi": -58,
            "firmware_revision": "3.0.21",
            "pendant_rtc_was_zero": True,
            "diagnostics_hex": _make_diag_bytes().hex(),
            "ring_write_seq": 1000,
            "ring_capacity_packets": 100000,
            "ring_dropped_packets": 0,
        },
        ts_utc=t0,
        source="phone_relay",
    )
    # 10s later steady sample is rate-limited
    ledger.note_audio_frames([0.03, 0.04, 0.002, 0.001], ts_utc=t0 + 5)
    ledger.ingest_snapshot(
        {"ble_connected": True, "is_charging": False, "battery_level": 80, "rssi": -60},
        ts_utc=t0 + 10,
        source="phone_relay",
    )
    assert len(store.list_telemetry_samples(since_utc=t0 - 10)) == 1

    # 70s later persists accumulated audio metrics
    ledger.ingest_snapshot(
        {"ble_connected": True, "is_charging": False, "battery_level": 78, "rssi": -61},
        ts_utc=t0 + 70,
        source="phone_relay",
    )
    assert len(store.list_telemetry_samples(since_utc=t0 - 10)) == 2

    # Exact overnight overlap across midnight boundary: 21:00 -> 09:00 = 10h overnight (22:00..08:00)
    day_start = int(datetime(2026, 12, 24, 21, 0, 0).timestamp())
    day_end = int(datetime(2026, 12, 25, 9, 0, 0).timestamp())
    assert _overnight_overlap_sec(day_start, day_end) == 10 * 3600

    summary = ledger.get_summary(hours=24)
    assert summary["last_known"]["battery_level"] == 78
    assert summary["diagnostics"]["uptime_sec"] == 3600
    assert any(ev["event_type"] == "COLD_BOOT_DETECTED" for ev in summary["events"])


def test_ble_telemetry_api_requires_auth_and_persists_snapshots(tmp_path):
    paths = RuntimePaths(data_dir=tmp_path, db_path=tmp_path / "citta.db", models_dir=tmp_path / "models")
    app = create_app(paths=paths, enable_mdns=False, resolve_egress_dns=False)
    with TestClient(app) as client:
        assert client.get("/v1/ble/telemetry").status_code == 401
        assert client.post("/v1/ble/telemetry", json={"battery_level": 50}).status_code == 401

        code = app.state.bootstrap_challenge["challenge"].code
        claim = client.post("/v1/pair/claim", json={"code": code, "device_name": "Pixel"})
        assert claim.status_code == 200
        headers = {"Authorization": f"Bearer {claim.json()['token']}"}

        now_ts = int(time.time())
        r_post = client.post(
            "/v1/ble/telemetry",
            headers=headers,
            json={
                "ts_utc": now_ts,
                "ble_connected": True,
                "battery_level": 84,
                "is_charging": False,
                "rssi": -55,
                "firmware_revision": "3.0.27-citta",
            },
        )
        assert r_post.status_code == 200
        assert r_post.json()["last_known"]["battery_level"] == 84

        r_get = client.get("/v1/ble/telemetry?hours=24", headers=headers)
        assert r_get.status_code == 200
        data = r_get.json()
        assert data["last_known"]["battery_level"] == 84
        assert data["last_known"]["firmware_revision"] == "3.0.27-citta"
