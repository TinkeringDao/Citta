"""Deep module for Omi CV1 24-hour hardware, acoustic, and overnight telemetry."""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime
from typing import Any

from citta.memory.store import CittaStore
from citta.protocol.gatt_spec import (
    decode_features_bitmask,
    decode_reset_cause,
    parse_boot_identity,
    parse_diagnostics_snapshot,
    parse_imu_telemetry,
    parse_recovery_diagnostics,
    parse_wifi_status,
)

logger = logging.getLogger(__name__)

STEADY_SAMPLE_INTERVAL_SEC = 60
PRUNE_INTERVAL_SEC = 3600
AAD_SLEEP_MIN_GAP_SEC = 300
SPEECH_RMS_THRESHOLD = 0.012
LOW_BATTERY_PCT = 15
CHARGING_FULL_PCT = 99
RSSI_OUT_OF_RANGE_DBM = -83


def _fmt_duration(seconds: int) -> str:
    mins = max(1, int(round(seconds / 60)))
    if mins < 60:
        return f"{mins}m"
    hours, rem = divmod(mins, 60)
    return f"{hours}h {rem}m" if rem else f"{hours}h"


def _proximity_label(rssi: int | None) -> str:
    if rssi is None:
        return "Unknown"
    if rssi >= -62:
        return "Near (<2m)"
    if rssi >= -78:
        return "Same room"
    if rssi >= -86:
        return "Far room"
    return "Edge of range"


def _is_overnight_hour(ts_utc: int) -> bool:
    hour = datetime.fromtimestamp(ts_utc).hour
    return hour >= 22 or hour < 8


def _merge_intervals(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return sorted, non-overlapping union of half-open [start, end) intervals."""
    cleaned = sorted((int(s), int(e)) for s, e in spans if int(e) > int(s))
    if not cleaned:
        return []
    merged: list[tuple[int, int]] = [cleaned[0]]
    for s, e in cleaned[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _subtract_intervals(
    base: list[tuple[int, int]],
    exclusions: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Return sorted half-open intervals in `base` after removing any overlap with `exclusions`."""
    merged_base = _merge_intervals(base)
    merged_excl = _merge_intervals(exclusions)
    if not merged_base or not merged_excl:
        return merged_base

    result: list[tuple[int, int]] = []
    ex_idx = 0
    n_ex = len(merged_excl)
    for b_start, b_end in merged_base:
        cur = b_start
        while ex_idx < n_ex and merged_excl[ex_idx][1] <= cur:
            ex_idx += 1
        j = ex_idx
        while j < n_ex and merged_excl[j][0] < b_end:
            ex_s, ex_e = merged_excl[j]
            if ex_s > cur:
                result.append((cur, min(b_end, ex_s)))
            cur = max(cur, ex_e)
            if cur >= b_end:
                break
            j += 1
        if cur < b_end:
            result.append((cur, b_end))
    return result


def _overnight_overlap_sec(start_utc: int, end_utc: int) -> int:
    """Count exact seconds within [start_utc, end_utc) in local overnight hours (22:00..08:00)."""
    if end_utc <= start_utc:
        return 0
    capped_end = min(int(end_utc), int(start_utc) + 7 * 86400)
    cur = int(start_utc)
    overlap = 0
    while cur < capped_end:
        dt = datetime.fromtimestamp(cur)
        sec_into_hour = dt.minute * 60 + dt.second
        next_hour_boundary = cur - sec_into_hour + 3600
        if next_hour_boundary <= cur:
            next_hour_boundary = cur + 60
        nxt = min(capped_end, next_hour_boundary)
        if dt.hour >= 22 or dt.hour < 8:
            overlap += nxt - cur
        cur = nxt
    return overlap


def _round_bounded_minutes(
    buckets_sec: dict[str, float],
    max_total_min: int,
) -> dict[str, int]:
    """Round disjoint second buckets to integer minutes while guaranteeing sum <= max_total_min."""
    exact_mins = {k: max(0.0, float(v)) / 60.0 for k, v in buckets_sec.items()}
    rounded = {k: int(round(m)) for k, m in exact_mins.items()}
    excess = sum(rounded.values()) - max(0, int(max_total_min))
    if excess > 0:
        # Trim the buckets that received the largest upward rounding delta first
        candidates = sorted(
            rounded.keys(),
            key=lambda k: (rounded[k] - exact_mins[k], rounded[k]),
            reverse=True,
        )
        for k in candidates:
            while excess > 0 and rounded[k] > 0:
                rounded[k] -= 1
                excess -= 1
                break
    return rounded


class TelemetryLedger:
    """Tracks pendant power, proximity, acoustic sleep, and Tier 2 diagnostics."""

    def __init__(self, db: CittaStore) -> None:
        self._db = db
        self._last_sample_ts: int = 0
        self._last_prune_ts: int = 0

        # Live rolling acoustic accumulator (flushed into each persisted sample)
        self._pending_speech_sec: float = 0.0
        self._pending_silence_sec: float = 0.0
        self._pending_rms_sq_sum: float = 0.0
        self._pending_rms_count: int = 0

        # Stateful shadow for transition detection & preserving last_known across disconnects
        self._connected: bool = False
        self._charging: bool = False
        self._charging_full_emitted: bool = False
        self._low_battery_emitted: bool = False
        self._battery_level: int | None = None
        self._battery_mv: int | None = None
        self._rssi: int | None = None
        self._last_seen_utc: int | None = None
        self._firmware_revision: str = "3.0.21"
        self._hardware_revision: str = "5.0"
        self._serial_number: str | None = None
        self._features_bitmask: int = 492
        self._disconnect_reason: str | None = None
        self._rtc_drift_sec: int | None = None
        self._uptime_sec: int | None = None
        self._reset_cause: int | None = None
        self._reset_cause_label: str | None = None
        self._mic_overrun_count: int | None = None
        self._ble_tx_drop_count: int | None = None
        self._storage_error_count: int | None = None
        self._conn_interval_ms: float | None = None
        self._tx_phy: str | None = None
        self._rx_phy: str | None = None
        self._boot_count: int | None = None
        self._safe_mode_active: bool | None = None
        self._last_fatal: bool | None = None
        self._boot_identity_sha256: str | None = None
        self._ring_unread_records: int | None = None
        self._ring_write_seq: int | None = None
        self._ring_capacity_packets: int | None = None
        self._ring_dropped_packets: int | None = None
        self._tier2_supported: bool = False

        # Citta Custom Firmware (3.0.27-citta+) LSM6DS3TR-C IMU, nRF7002 Wi-Fi 6 & BLE OTA state
        self._imu_supported: bool = False
        self._motion_state: int | None = None
        self._motion_state_label: str | None = None
        self._step_count: int | None = None
        self._accel_mg: tuple[int, int, int] | None = None
        self._motion_variance_mg: int | None = None
        self._temp_c: float | None = None
        self._tap_count: int | None = None
        self._stationary_sec: int | None = None

        self._wifi_supported: bool = False
        self._wifi_scan_supported: bool = False
        self._wifi_tcp_sync_supported: bool = False
        self._wifi_state: int | None = None
        self._wifi_state_label: str | None = None
        self._wifi_last_err: int = 0
        self._wifi_ap_count: int = 0
        self._wifi_strongest_rssi: int | None = None
        self._wifi_strongest_channel: int = 0
        self._wifi_strongest_bssid: str | None = None
        self._wifi_synced_records: int = 0
        self._wifi_strongest_ssid: str | None = None

        self._ota_state: str = "idle"
        self._ota_progress_pct: int = 0
        self._ota_target_fw: str | None = None
        self._ota_detail: str | None = None

        self._restore_from_db()

    def _restore_from_db(self) -> None:
        latest = self._db.get_latest_telemetry_sample()
        if latest is None:
            return
        self._last_sample_ts = int(latest.get("ts_utc") or 0)
        self._last_seen_utc = self._last_sample_ts or None
        self._connected = bool(latest.get("ble_connected"))
        self._charging = bool(latest.get("is_charging"))
        if latest.get("battery_level") is not None:
            self._battery_level = int(latest["battery_level"])
        if latest.get("battery_mv") is not None:
            self._battery_mv = int(latest["battery_mv"])
            self._tier2_supported = True
        if latest.get("rssi") is not None:
            self._rssi = int(latest["rssi"])
        if latest.get("firmware_revision"):
            self._firmware_revision = str(latest["firmware_revision"])
        if latest.get("rtc_drift_sec") is not None:
            self._rtc_drift_sec = int(latest["rtc_drift_sec"])
        if latest.get("uptime_sec") is not None:
            self._uptime_sec = int(latest["uptime_sec"])
            self._tier2_supported = True
        if latest.get("reset_cause") is not None:
            self._reset_cause = int(latest["reset_cause"])
            self._reset_cause_label = decode_reset_cause(self._reset_cause)
            self._tier2_supported = True
        for attr in (
            "mic_overrun_count",
            "ble_tx_drop_count",
            "storage_error_count",
            "boot_count",
            "ring_unread_records",
            "ring_write_seq",
            "ring_capacity_packets",
            "ring_dropped_packets",
        ):
            if latest.get(attr) is not None:
                setattr(self, f"_{attr}", int(latest[attr]))
        if latest.get("conn_interval_ms") is not None:
            self._conn_interval_ms = float(latest["conn_interval_ms"])
        if latest.get("tx_phy"):
            self._tx_phy = str(latest["tx_phy"])
        if latest.get("safe_mode_active") is not None:
            self._safe_mode_active = bool(latest["safe_mode_active"])
        if latest.get("last_fatal") is not None:
            self._last_fatal = bool(latest["last_fatal"])

        recent_events = self._db.list_lifecycle_events(since_utc=max(0, self._last_sample_ts - 86400), limit=20)
        for ev in recent_events:
            if ev.get("event_type") == "BLE_DISCONNECTED" and ev.get("detail"):
                self._disconnect_reason = str(ev["detail"])
                break

    def backfill_from_conversations_if_empty(self) -> int:
        """Seed initial 24h timeline events from existing recent conversations when empty."""
        now_utc = int(time.time())
        since_utc = now_utc - 86400
        if self._db.list_lifecycle_events(since_utc=since_utc, limit=1):
            return 0
        if hasattr(self._db, "list_conversations"):
            convs = self._db.list_conversations(limit=50)
        elif hasattr(self._db, "list_episodes"):
            convs = self._db.list_episodes(limit=50)
        else:
            return 0
        created = 0
        ring_windows: list[tuple[int, int, int]] = []
        for conv in convs:
            cid = str(conv.get("conversation_id") or conv.get("id") or "")
            src = str(conv.get("source") or "")
            start_utc = int(conv.get("start_utc") or conv.get("started_at") or 0)
            end_utc = int(conv.get("end_utc") or conv.get("ended_at") or start_utc)
            if start_utc < since_utc:
                continue
            if cid.startswith("ring_") or src == "omi_sd":
                ring_windows.append((start_utc, max(start_utc + 15, end_utc), 1))
            elif cid.startswith(("ws_", "ble_", "webbt_")) or src == "omi_ble":
                dur_sec = max(15, end_utc - start_utc)
                self._db.insert_lifecycle_event(
                    ts_utc=start_utc,
                    end_utc=max(start_utc + 15, end_utc),
                    event_type="LIVE_AUDIO_SESSION",
                    severity="ok",
                    title=f"Live audio capture · {_fmt_duration(dur_sec)}",
                    detail=str(conv.get("title") or conv.get("summary") or "Recorded over live Bluetooth"),
                    meta={"episode_id": cid},
                )
                created += 1
        if ring_windows:
            ring_windows.sort(key=lambda w: w[0])
            created += self.record_sd_drain(
                windows=ring_windows,
                total_records=0,
                connect_utc=now_utc,
                emit_sync_summary=False,
            )
        return created

    def _persist_sample(self, *, ts_utc: int, source: str, ble_connected: bool) -> None:
        speech_sec, silence_sec, audio_rms_dbfs = self._consume_audio_accumulator()
        self._db.insert_telemetry_sample(
            {
                "ts_utc": ts_utc,
                "source": source,
                "ble_connected": ble_connected,
                "is_charging": self._charging,
                "battery_level": self._battery_level,
                "battery_mv": self._battery_mv,
                "rssi": self._rssi,
                "rtc_drift_sec": self._rtc_drift_sec,
                "ring_unread_records": self._ring_unread_records,
                "ring_write_seq": self._ring_write_seq,
                "ring_capacity_packets": self._ring_capacity_packets,
                "ring_dropped_packets": self._ring_dropped_packets,
                "audio_rms_dbfs": audio_rms_dbfs,
                "speech_sec": speech_sec,
                "silence_sec": silence_sec,
                "uptime_sec": self._uptime_sec,
                "reset_cause": self._reset_cause,
                "mic_overrun_count": self._mic_overrun_count,
                "ble_tx_drop_count": self._ble_tx_drop_count,
                "storage_error_count": self._storage_error_count,
                "conn_interval_ms": self._conn_interval_ms,
                "tx_phy": self._tx_phy,
                "boot_count": self._boot_count,
                "safe_mode_active": self._safe_mode_active,
                "last_fatal": self._last_fatal,
                "firmware_revision": self._firmware_revision,
            }
        )
        self._last_sample_ts = ts_utc

    def get_diagnostics_state(self) -> dict[str, Any]:
        """Expose latest decoded Tier 2 hardware diagnostics for syncing onto ble_daemon.status."""
        return {
            "uptime_sec": self._uptime_sec,
            "reset_cause": self._reset_cause,
            "reset_cause_label": self._reset_cause_label,
            "mic_overrun_count": self._mic_overrun_count,
            "ble_tx_drop_count": self._ble_tx_drop_count,
            "storage_error_count": self._storage_error_count,
            "conn_interval_ms": self._conn_interval_ms,
            "tx_phy": self._tx_phy,
            "boot_count": self._boot_count,
            "safe_mode_active": self._safe_mode_active,
            "last_fatal": self._last_fatal,
            "boot_identity_sha256": self._boot_identity_sha256,
            "imu_supported": self._imu_supported,
            "motion_state_label": self._motion_state_label,
            "step_count": self._step_count,
            "temp_c": self._temp_c,
            "motion_variance_mg": self._motion_variance_mg,
            "stationary_sec": self._stationary_sec,
            "wifi_supported": self._wifi_supported,
            "wifi_scan_supported": self._wifi_scan_supported,
            "wifi_tcp_sync_supported": self._wifi_tcp_sync_supported,
            "wifi_state_label": self._wifi_state_label,
            "wifi_ap_count": self._wifi_ap_count,
            "wifi_strongest_ssid": self._wifi_strongest_ssid,
            "wifi_strongest_rssi": self._wifi_strongest_rssi,
            "wifi_synced_records": self._wifi_synced_records,
            "ota_state": self._ota_state,
            "ota_progress_pct": self._ota_progress_pct,
            "ota_target_fw": self._ota_target_fw,
            "ota_detail": self._ota_detail,
        }

    def get_last_known(self) -> dict[str, Any]:
        return {
            "ble_connected": self._connected,
            "battery_level": self._battery_level,
            "battery_mv": self._battery_mv,
            "is_charging": self._charging,
            "rssi": self._rssi,
            "proximity_label": _proximity_label(self._rssi),
            "last_seen_utc": self._last_seen_utc,
            "firmware_revision": self._firmware_revision,
            "hardware_revision": self._hardware_revision,
            "serial_number": self._serial_number,
            "disconnect_reason": self._disconnect_reason,
        }

    def note_audio_frames(self, rms_values: list[float], ts_utc: int | None = None) -> None:
        """Accumulate 20ms live Opus frame RMS values into speaking vs quiet buckets."""
        if not rms_values:
            return
        for raw_val in rms_values:
            val = max(0.0, float(raw_val))
            if val >= SPEECH_RMS_THRESHOLD:
                self._pending_speech_sec += 0.02
            else:
                self._pending_silence_sec += 0.02
            self._pending_rms_sq_sum += val * val
            self._pending_rms_count += 1
        if ts_utc is not None:
            self._last_seen_utc = max(self._last_seen_utc or 0, int(ts_utc))

    def _consume_audio_accumulator(self) -> tuple[float, float, float | None]:
        speech = round(self._pending_speech_sec, 2)
        silence = round(self._pending_silence_sec, 2)
        dbfs: float | None = None
        if self._pending_rms_count > 0:
            mean_rms = math.sqrt(self._pending_rms_sq_sum / self._pending_rms_count)
            dbfs = round(20.0 * math.log10(max(mean_rms, 1e-5)), 1)
        self._pending_speech_sec = 0.0
        self._pending_silence_sec = 0.0
        self._pending_rms_sq_sum = 0.0
        self._pending_rms_count = 0
        return speech, silence, dbfs

    def _maybe_prune(self, now_utc: int) -> None:
        if now_utc - self._last_prune_ts >= PRUNE_INTERVAL_SEC:
            self._last_prune_ts = now_utc
            try:
                self._db.prune_old_telemetry(older_than_days=30)
            except Exception as exc:
                logger.warning("Telemetry prune skipped: %s", exc)

    def _infer_disconnect_reason(
        self,
        *,
        rssi: int | None,
        battery_level: int | None,
        battery_mv: int | None,
        is_charging: bool,
        disconnect_status: int | None = None,
    ) -> tuple[str, str]:
        if (battery_level is not None and battery_level <= 5) or (
            battery_mv is not None and battery_mv < 3550
        ):
            return ("warn", "Low battery shutdown — place pendant on magnetic charger")
        if rssi is not None and rssi <= RSSI_OUT_OF_RANGE_DBM:
            return (
                "info",
                f"Out of Bluetooth range ({rssi} dBm) — recording offline to 512 MB SD",
            )
        if is_charging:
            return ("info", "Disconnected on charger (docked standby / System OFF)")
        rssi_note = f" ({rssi} dBm)" if rssi is not None else ""
        status_note = f" [status {disconnect_status}]" if disconnect_status not in (None, 0) else ""
        return (
            "info",
            f"Disconnected nearby{rssi_note} — powered off or phone Bluetooth paused{status_note}",
        )

    def ingest_snapshot(
        self,
        payload: dict[str, Any],
        *,
        ts_utc: int | None = None,
        source: str = "phone_relay",
    ) -> dict[str, Any]:
        """Process one live or HTTP telemetry payload, emitting lifecycle events on state changes."""
        now_utc = int(ts_utc if ts_utc is not None else time.time())
        self._maybe_prune(now_utc)

        prev_connected = self._connected
        prev_charging = self._charging
        prev_battery = self._battery_level
        prev_mic_overruns = self._mic_overrun_count
        prev_ble_drops = self._ble_tx_drop_count
        prev_storage_errs = self._storage_error_count
        prev_ring_dropped = self._ring_dropped_packets
        prev_boot_count = self._boot_count
        prev_motion_state = self._motion_state
        prev_wifi_state = self._wifi_state

        # Optional Citta 3.0.27+ IMU (20B -> 40 hex) and Wi-Fi 6 (32B -> 64 hex) payloads
        imu_hex = payload.get("imu_hex")
        if isinstance(imu_hex, str) and len(imu_hex) >= 40:
            try:
                imu = parse_imu_telemetry(bytes.fromhex(imu_hex))
                self._imu_supported = True
                self._motion_state = imu.motion_state
                self._motion_state_label = imu.motion_state_label
                self._step_count = imu.step_count
                self._accel_mg = (imu.accel_mg_x, imu.accel_mg_y, imu.accel_mg_z)
                self._motion_variance_mg = imu.motion_variance_mg
                self._temp_c = imu.temp_c
                self._tap_count = imu.tap_count
                self._stationary_sec = imu.stationary_sec
            except (ValueError, TypeError) as exc:
                logger.debug("Ignoring malformed imu_hex: %s", exc)

        wifi_hex = payload.get("wifi_hex")
        if isinstance(wifi_hex, str) and len(wifi_hex) >= 64:
            try:
                wf = parse_wifi_status(bytes.fromhex(wifi_hex))
                self._wifi_supported = True
                self._wifi_scan_supported = wf.scan_supported
                self._wifi_tcp_sync_supported = wf.tcp_sync_supported
                self._wifi_state = wf.state
                self._wifi_state_label = wf.state_label
                self._wifi_last_err = wf.last_err
                self._wifi_ap_count = wf.ap_count
                self._wifi_strongest_rssi = wf.strongest_rssi
                self._wifi_strongest_channel = wf.strongest_channel
                self._wifi_strongest_bssid = wf.strongest_bssid
                self._wifi_synced_records = wf.synced_records
                self._wifi_strongest_ssid = wf.strongest_ssid or None
            except (ValueError, TypeError) as exc:
                logger.debug("Ignoring malformed wifi_hex: %s", exc)

        if payload.get("ota_state") is not None:
            self._ota_state = str(payload["ota_state"])
        if payload.get("ota_progress_pct") is not None:
            self._ota_progress_pct = max(0, min(100, int(payload["ota_progress_pct"])))
        if payload.get("ota_target_fw") is not None:
            self._ota_target_fw = str(payload["ota_target_fw"])
        if payload.get("ota_detail") is not None:
            self._ota_detail = str(payload["ota_detail"])

        ota_event = payload.get("ota_event")
        if isinstance(ota_event, str) and ota_event in {
            "FIRMWARE_OTA_STARTED",
            "FIRMWARE_OTA_COMPLETED",
            "FIRMWARE_OTA_HELD_BOOTLOADER",
            "FIRMWARE_OTA_FAILED",
        }:
            if not self._db.has_lifecycle_event_in_span(ota_event, now_utc, tolerance_sec=10):
                sev = (
                    "ok"
                    if ota_event == "FIRMWARE_OTA_COMPLETED"
                    else ("warn" if ota_event == "FIRMWARE_OTA_HELD_BOOTLOADER" else ("alert" if ota_event == "FIRMWARE_OTA_FAILED" else "info"))
                )
                title_map = {
                    "FIRMWARE_OTA_STARTED": f"Firmware OTA started ({self._ota_target_fw or 'update'})",
                    "FIRMWARE_OTA_COMPLETED": f"Firmware updated to {self._ota_target_fw or self._firmware_revision}",
                    "FIRMWARE_OTA_HELD_BOOTLOADER": "OTA held by stock MCUboot (pendant unchanged)",
                    "FIRMWARE_OTA_FAILED": f"Firmware OTA failed ({self._ota_target_fw or 'update'})",
                }
                self._db.insert_lifecycle_event(
                    ts_utc=now_utc,
                    event_type=ota_event,
                    severity=sev,
                    title=title_map[ota_event],
                    detail=self._ota_detail or "BLE MCUmgr DFU update",
                    meta={
                        "target_fw": self._ota_target_fw,
                        "progress_pct": self._ota_progress_pct,
                        "firmware_revision": self._firmware_revision,
                    },
                )

        # Optional raw hex Tier 2 payloads from Android relay (25B base -> 50 hex chars, 38B full -> 76 hex chars)
        diag_hex = payload.get("diagnostics_hex")
        if isinstance(diag_hex, str) and len(diag_hex) >= 50:
            try:
                diag = parse_diagnostics_snapshot(bytes.fromhex(diag_hex))
                self._tier2_supported = True
                self._uptime_sec = diag.uptime_sec
                self._reset_cause = diag.reset_cause
                self._reset_cause_label = diag.reset_cause_label
                if diag.battery_mv is not None:
                    self._battery_mv = diag.battery_mv
                if diag.charging is not None and "is_charging" not in payload:
                    payload = {**payload, "is_charging": diag.charging}
                self._mic_overrun_count = diag.mic_overrun_count
                self._ble_tx_drop_count = diag.ble_tx_drop_count
                self._storage_error_count = diag.storage_error_count
                self._conn_interval_ms = diag.conn_interval_ms
                self._tx_phy = diag.tx_phy_label
                self._rx_phy = diag.rx_phy_label
            except (ValueError, TypeError) as exc:
                logger.debug("Ignoring malformed diagnostics_hex: %s", exc)

        rec_hex = payload.get("recovery_hex")
        if isinstance(rec_hex, str) and len(rec_hex) >= 192:
            try:
                rec = parse_recovery_diagnostics(bytes.fromhex(rec_hex))
                self._tier2_supported = True
                self._boot_count = rec.total_boot_count
                self._safe_mode_active = rec.safe_mode_active
                self._last_fatal = rec.last_fatal
                if rec.current_fw:
                    self._firmware_revision = rec.current_fw
            except (ValueError, TypeError) as exc:
                logger.debug("Ignoring malformed recovery_hex: %s", exc)

        boot_id_hex = payload.get("boot_identity_hex")
        if isinstance(boot_id_hex, str) and len(boot_id_hex) >= 88:
            try:
                ident = parse_boot_identity(bytes.fromhex(boot_id_hex))
                self._boot_identity_sha256 = ident.sha256_hex
            except (ValueError, TypeError) as exc:
                logger.debug("Ignoring malformed boot_identity_hex: %s", exc)

        # Direct scalar overrides
        ble_connected = bool(payload.get("ble_connected", True))
        is_charging = bool(payload.get("is_charging", self._charging))
        if payload.get("battery_level") is not None:
            self._battery_level = max(0, min(100, int(payload["battery_level"])))
        if payload.get("battery_mv") is not None:
            mv_val = int(payload["battery_mv"])
            if 2500 <= mv_val <= 4600:
                self._battery_mv = mv_val
                self._tier2_supported = True
        if payload.get("rssi") is not None:
            self._rssi = int(payload["rssi"])
        if payload.get("firmware_revision"):
            self._firmware_revision = str(payload["firmware_revision"])
        if payload.get("hardware_revision"):
            self._hardware_revision = str(payload["hardware_revision"])
        if payload.get("serial_number"):
            self._serial_number = str(payload["serial_number"])
        if payload.get("features_bitmask") is not None:
            self._features_bitmask = int(payload["features_bitmask"])
        if payload.get("uptime_sec") is not None:
            self._uptime_sec = int(payload["uptime_sec"])
        if payload.get("ring_unread_records") is not None:
            self._ring_unread_records = int(payload["ring_unread_records"])
        if payload.get("ring_write_seq") is not None:
            self._ring_write_seq = int(payload["ring_write_seq"])
        if payload.get("ring_capacity_packets") is not None:
            self._ring_capacity_packets = int(payload["ring_capacity_packets"])
        if payload.get("ring_dropped_packets") is not None:
            self._ring_dropped_packets = int(payload["ring_dropped_packets"])

        # Handle explicit disconnect payload via HTTP or WS
        if not ble_connected:
            if prev_connected or payload.get("disconnect_status") is not None:
                return self.record_disconnect(
                    ts_utc=now_utc,
                    source=source,
                    rssi=self._rssi,
                    battery_level=self._battery_level,
                    battery_mv=self._battery_mv,
                    is_charging=is_charging,
                    disconnect_status=(
                        int(payload["disconnect_status"])
                        if payload.get("disconnect_status") is not None
                        else None
                    ),
                )
            self._connected = False
            return self.get_last_known()

        self._connected = True
        self._charging = is_charging
        self._last_seen_utc = now_utc

        transition = False

        # 1. Connection established
        if not prev_connected:
            transition = True
            self._disconnect_reason = None
            prox = _proximity_label(self._rssi)
            rssi_txt = f"{self._rssi} dBm ({prox})" if self._rssi is not None else prox
            bat_txt = f" · {self._battery_level}%" if self._battery_level is not None else ""
            wake_txt = f" · {self._reset_cause_label}" if self._reset_cause_label else ""
            self._db.insert_lifecycle_event(
                ts_utc=now_utc,
                event_type="BLE_CONNECTED",
                severity="ok",
                title=f"Pendant connected{bat_txt}",
                detail=f"Signal {rssi_txt}{wake_txt}",
                meta={"rssi": self._rssi, "battery_level": self._battery_level},
            )

        # 2. Cold boot & RTC clock drift measured via 19B10032 prior to 19B10031 sync
        if payload.get("pendant_rtc_was_zero"):
            transition = True
            if not self._db.has_lifecycle_event_in_span("COLD_BOOT_DETECTED", now_utc, tolerance_sec=120):
                self._db.insert_lifecycle_event(
                    ts_utc=now_utc,
                    event_type="COLD_BOOT_DETECTED",
                    severity="info",
                    title="Cold wake / reboot detected",
                    detail="Pendant internal clock was unset before sync — woke from full power-off or reboot.",
                    meta={"firmware_revision": self._firmware_revision},
                )
        if payload.get("rtc_drift_sec") is not None:
            drift = int(payload["rtc_drift_sec"])
            self._rtc_drift_sec = drift
            if abs(drift) >= 30 and not self._db.has_lifecycle_event_in_span(
                "RTC_DRIFT_OBSERVED", now_utc, tolerance_sec=300
            ):
                transition = True
                sign = "+" if drift > 0 else ""
                self._db.insert_lifecycle_event(
                    ts_utc=now_utc,
                    event_type="RTC_DRIFT_OBSERVED",
                    severity="warn" if abs(drift) >= 120 else "info",
                    title=f"Clock drift corrected ({sign}{drift}s)",
                    detail="Pendant RTC drifted while offline and was re-synced to Orbital UTC.",
                    meta={"rtc_drift_sec": drift},
                )

        # 3. Charging transitions
        if is_charging and not prev_charging:
            transition = True
            self._charging_full_emitted = False
            bat_txt = f" at {self._battery_level}%" if self._battery_level is not None else ""
            self._db.insert_lifecycle_event(
                ts_utc=now_utc,
                event_type="CHARGING_STARTED",
                severity="ok",
                title=f"Placed on charger{bat_txt}",
                detail="Magnetic dock power detected.",
                meta={"battery_level": self._battery_level, "battery_mv": self._battery_mv},
            )
        elif not is_charging and prev_charging:
            transition = True
            self._charging_full_emitted = False
            bat_txt = f" at {self._battery_level}%" if self._battery_level is not None else ""
            self._db.insert_lifecycle_event(
                ts_utc=now_utc,
                event_type="CHARGING_STOPPED",
                severity="info",
                title=f"Taken off charger{bat_txt}",
                detail="Running on internal 150 mAh LiPo.",
                meta={"battery_level": self._battery_level, "battery_mv": self._battery_mv},
            )

        if (
            is_charging
            and self._battery_level is not None
            and self._battery_level >= CHARGING_FULL_PCT
            and not self._charging_full_emitted
        ):
            transition = True
            self._charging_full_emitted = True
            mv_txt = f" ({self._battery_mv} mV)" if self._battery_mv is not None else ""
            self._db.insert_lifecycle_event(
                ts_utc=now_utc,
                event_type="CHARGING_FULL",
                severity="ok",
                title=f"Charged to {self._battery_level}%{mv_txt}",
                detail="Ready to wear for the day.",
                meta={"battery_level": self._battery_level, "battery_mv": self._battery_mv},
            )

        # 4. Low battery alert
        if (
            not is_charging
            and self._battery_level is not None
            and self._battery_level <= LOW_BATTERY_PCT
            and not self._low_battery_emitted
        ):
            transition = True
            self._low_battery_emitted = True
            mv_txt = f" ({self._battery_mv} mV)" if self._battery_mv is not None else ""
            self._db.insert_lifecycle_event(
                ts_utc=now_utc,
                event_type="LOW_BATTERY",
                severity="warn",
                title=f"Battery low · {self._battery_level}%{mv_txt}",
                detail="Place pendant on magnetic charger before 3500 mV critical cutoff.",
                meta={"battery_level": self._battery_level, "battery_mv": self._battery_mv},
            )
        elif self._battery_level is not None and self._battery_level >= LOW_BATTERY_PCT + 5:
            self._low_battery_emitted = False

        # 5b. Citta IMU worn-vs-on-desk & Wi-Fi 6 transitions
        if self._imu_supported and self._motion_state is not None and self._motion_state != prev_motion_state:
            if self._motion_state in (1, 2) and prev_motion_state == 0:
                transition = True
                self._db.insert_lifecycle_event(
                    ts_utc=now_utc,
                    event_type="PENDANT_WORN",
                    severity="ok",
                    title="Pendant picked up / worn",
                    detail=f"Motion state: {self._motion_state_label} ({self._step_count or 0} steps, {self._temp_c if self._temp_c is not None else '--'} °C)",
                    meta={"motion_state": self._motion_state, "step_count": self._step_count, "temp_c": self._temp_c},
                )
            elif self._motion_state == 0 and prev_motion_state in (1, 2):
                transition = True
                self._db.insert_lifecycle_event(
                    ts_utc=now_utc,
                    event_type="PENDANT_ON_DESK",
                    severity="info",
                    title="Pendant resting on desk",
                    detail=f"Stationary for {self._stationary_sec or 0}s (variance {self._motion_variance_mg or 0} mg).",
                    meta={"stationary_sec": self._stationary_sec, "variance_mg": self._motion_variance_mg},
                )

        if self._wifi_supported and self._wifi_state == 4 and prev_wifi_state in (1, 3):
            transition = True
            if prev_wifi_state == 1:
                ssid_txt = f" · strongest {self._wifi_strongest_ssid} ({self._wifi_strongest_rssi} dBm)" if self._wifi_strongest_ssid else ""
                self._db.insert_lifecycle_event(
                    ts_utc=now_utc,
                    event_type="WIFI_SCAN_COMPLETED",
                    severity="ok",
                    title=f"Wi-Fi 6 scan found {self._wifi_ap_count} network(s)",
                    detail=f"nRF7002 powered down after scan{ssid_txt}.",
                    meta={"ap_count": self._wifi_ap_count, "strongest_ssid": self._wifi_strongest_ssid, "rssi": self._wifi_strongest_rssi},
                )
            elif prev_wifi_state == 3:
                self._db.insert_lifecycle_event(
                    ts_utc=now_utc,
                    event_type="WIFI_SYNC_COMPLETED",
                    severity="ok",
                    title=f"Wi-Fi 6 synced {self._wifi_synced_records} SD records",
                    detail="nRF7002 fast dock sync finished and returned to 0 uA idle.",
                    meta={"synced_records": self._wifi_synced_records},
                )

        # 5. Hardware anomaly counters
        anomalies_triggered: list[str] = []
        if self._mic_overrun_count and self._mic_overrun_count > (prev_mic_overruns or 0):
            anomalies_triggered.append(f"mic overruns={self._mic_overrun_count}")
        if self._ble_tx_drop_count and self._ble_tx_drop_count > (prev_ble_drops or 0):
            anomalies_triggered.append(f"BLE TX drops={self._ble_tx_drop_count}")
        if self._storage_error_count and self._storage_error_count > (prev_storage_errs or 0):
            anomalies_triggered.append(f"SD storage errors={self._storage_error_count}")
        if self._ring_dropped_packets and self._ring_dropped_packets > (prev_ring_dropped or 0):
            anomalies_triggered.append(f"SD ring dropped={self._ring_dropped_packets}")
        if self._last_fatal and (prev_boot_count is None or self._boot_count != prev_boot_count):
            anomalies_triggered.append("fatal firmware fault recorded")
        if anomalies_triggered:
            transition = True
            self._db.insert_lifecycle_event(
                ts_utc=now_utc,
                event_type="HARDWARE_ANOMALY",
                severity="alert",
                title="Hardware diagnostic counter increased",
                detail=", ".join(anomalies_triggered),
                meta={"counters": anomalies_triggered},
            )

        battery_changed = (
            self._battery_level is not None
            and prev_battery is not None
            and abs(self._battery_level - prev_battery) >= 1
        )
        should_persist = (
            transition
            or battery_changed
            or self._last_sample_ts == 0
            or (now_utc - self._last_sample_ts) >= STEADY_SAMPLE_INTERVAL_SEC
        )
        if should_persist:
            self._persist_sample(ts_utc=now_utc, source=source, ble_connected=True)

        return self.get_last_known()

    def record_disconnect(
        self,
        ts_utc: int | None = None,
        *,
        source: str = "phone_relay",
        rssi: int | None = None,
        battery_level: int | None = None,
        battery_mv: int | None = None,
        is_charging: bool | None = None,
        disconnect_status: int | None = None,
    ) -> dict[str, Any]:
        """Record BLE disconnect while preserving last_known battery, charging, and RSSI."""
        now_utc = int(ts_utc if ts_utc is not None else time.time())
        if rssi is not None:
            self._rssi = int(rssi)
        if battery_level is not None:
            self._battery_level = max(0, min(100, int(battery_level)))
        if battery_mv is not None:
            self._battery_mv = int(battery_mv)
        if is_charging is not None:
            self._charging = bool(is_charging)

        severity, reason = self._infer_disconnect_reason(
            rssi=self._rssi,
            battery_level=self._battery_level,
            battery_mv=self._battery_mv,
            is_charging=self._charging,
            disconnect_status=disconnect_status,
        )
        was_connected = self._connected
        self._connected = False
        if self._last_seen_utc is None:
            self._last_seen_utc = now_utc

        recent_exists = self._db.has_lifecycle_event_in_span(
            "BLE_DISCONNECTED", now_utc, tolerance_sec=15
        )
        if recent_exists and not was_connected:
            # HTTP POST arrived after WS close (or vice versa): upgrade detail only when richer GATT status is present
            if disconnect_status not in (None, 0):
                self._disconnect_reason = reason
                self._db.update_recent_lifecycle_event_detail(
                    "BLE_DISCONNECTED", now_utc, reason, severity, tolerance_sec=15
                )
            elif self._disconnect_reason is None:
                self._disconnect_reason = reason
            return self.get_last_known()

        self._disconnect_reason = reason
        if was_connected or not recent_exists:
            bat_txt = f" · last {self._battery_level}%" if self._battery_level is not None else ""
            self._db.insert_lifecycle_event(
                ts_utc=now_utc,
                event_type="BLE_DISCONNECTED",
                severity=severity,
                title=f"Pendant disconnected{bat_txt}",
                detail=reason,
                meta={
                    "rssi": self._rssi,
                    "battery_level": self._battery_level,
                    "battery_mv": self._battery_mv,
                    "is_charging": self._charging,
                    "disconnect_status": disconnect_status,
                },
            )
            self._persist_sample(ts_utc=now_utc, source=source, ble_connected=False)

        return self.get_last_known()

    def record_sd_drain(
        self,
        *,
        windows: list[tuple[int, int, int]],
        total_records: int,
        connect_utc: int,
        emit_sync_summary: bool = True,
    ) -> int:
        """Reconstruct offline SD capture intervals and T5838 AAD acoustic-sleep gaps idempotently."""
        created = 0
        max_valid_ts = int(connect_utc) + 300
        valid_windows = sorted(
            [
                (int(s), max(int(s) + 15, min(int(e), max_valid_ts)), int(cnt))
                for s, e, cnt in windows
                if 1_700_000_000 <= int(s) <= max_valid_ts
            ],
            key=lambda w: w[0],
        )
        # Seed prev_end from the last persisted OFFLINE_SD_CAPTURE so cross-batch overnight AAD gaps are detected
        prev_end: int | None = None
        if valid_windows:
            prior_ev = self._db.get_latest_lifecycle_event_by_type("OFFLINE_SD_CAPTURE", before_utc=valid_windows[0][0])
            if prior_ev is not None:
                prior_end_val = int(prior_ev.get("end_utc") or prior_ev.get("ts_utc") or 0)
                if 0 < (valid_windows[0][0] - prior_end_val) <= 24 * 3600:
                    prev_end = prior_end_val
        # Preload active BLE-connected / charging sample spans so cross-session gaps never
        # fabricate AAD_ACOUSTIC_SLEEP across daytime connected or docked intervals.
        active_online_spans: list[tuple[int, int]] = []
        if valid_windows:
            earliest_start = prev_end if prev_end is not None else valid_windows[0][0]
            latest_end = valid_windows[-1][1]
            online_samples = self._db.list_telemetry_samples(
                since_utc=max(0, earliest_start - 1800),
                limit=12000,
            )
            for idx, s in enumerate(online_samples):
                s_ts = int(s["ts_utc"])
                if s_ts >= latest_end:
                    break
                if not (s.get("ble_connected") or s.get("is_charging")):
                    continue
                if idx + 1 < len(online_samples):
                    next_ts = int(online_samples[idx + 1]["ts_utc"])
                    s_end = min(latest_end, s_ts + max(0, min(1800, next_ts - s_ts)))
                else:
                    s_end = min(latest_end, s_ts + 90)
                if s_end > s_ts:
                    active_online_spans.append((s_ts, s_end))
            active_online_spans = _merge_intervals(active_online_spans)

        for start_utc, end_utc, rec_count in valid_windows:
            if prev_end is not None and (start_utc - prev_end) >= AAD_SLEEP_MIN_GAP_SEC:
                offline_quiet_gaps = _subtract_intervals([(prev_end, start_utc)], active_online_spans)
                for gap_s, gap_e in offline_quiet_gaps:
                    gap_sec = gap_e - gap_s
                    if gap_sec < AAD_SLEEP_MIN_GAP_SEC:
                        continue
                    if not self._db.has_lifecycle_event_in_span(
                        "AAD_ACOUSTIC_SLEEP", gap_s, end_utc=gap_e, tolerance_sec=180
                    ):
                        overnight_sec = _overnight_overlap_sec(gap_s, gap_e)
                        overnight = overnight_sec >= 1800
                        label = "Overnight acoustic sleep" if overnight else "Hardware acoustic sleep"
                        self._db.insert_lifecycle_event(
                            ts_utc=gap_s,
                            end_utc=gap_e,
                            event_type="AAD_ACOUSTIC_SLEEP",
                            severity="info",
                            title=f"{label} · {_fmt_duration(gap_sec)}",
                            detail="TDK T5838 AAD paused SD recording during quiet room period (<75 dB).",
                            meta={"duration_sec": gap_sec, "overnight": overnight, "overnight_sec": overnight_sec},
                        )
                        created += 1

            if not self._db.has_lifecycle_event_in_span(
                "OFFLINE_SD_CAPTURE", start_utc, end_utc=end_utc, tolerance_sec=120
            ):
                dur_sec = max(15, end_utc - start_utc)
                rec_note = f"{rec_count} SD records" if rec_count > 1 else "offline capture"
                self._db.insert_lifecycle_event(
                    ts_utc=start_utc,
                    end_utc=end_utc,
                    event_type="OFFLINE_SD_CAPTURE",
                    severity="ok",
                    title=f"Offline SD capture · {_fmt_duration(dur_sec)}",
                    detail=f"Recorded locally to 512 MB SD NAND ({rec_note}).",
                    meta={"record_count": rec_count, "duration_sec": dur_sec},
                )
                created += 1
            prev_end = max(prev_end or 0, end_utc)

        if emit_sync_summary and total_records > 0:
            if not self._db.has_lifecycle_event_in_span("SD_SYNC_COMPLETED", connect_utc, tolerance_sec=20):
                self._db.insert_lifecycle_event(
                    ts_utc=int(connect_utc),
                    event_type="SD_SYNC_COMPLETED",
                    severity="ok",
                    title=f"Synced {total_records:,} offline SD records",
                    detail=f"Recovered {len(valid_windows)} offline audio window(s) from pendant SD NAND.",
                    meta={"total_records": total_records, "windows": len(valid_windows)},
                )
                created += 1

        return created

    def get_summary(self, hours: int = 24) -> dict[str, Any]:
        """Compute complete 24h power, acoustic, proximity, diagnostics, and event rollup."""
        now_utc = int(time.time())
        window_hours = max(1, min(168, int(hours)))
        since_utc = now_utc - window_hours * 3600

        samples = self._db.list_telemetry_samples(since_utc=since_utc, limit=12000)
        events = self._db.list_lifecycle_events(since_utc=since_utc, limit=500)

        # 1. Activity breakdown (strictly disjoint half-open intervals within [since_utc, now_utc))
        charging_spans: list[tuple[int, int]] = []
        connected_spans: list[tuple[int, int]] = []
        disconnected_spans: list[tuple[int, int]] = []
        speech_total_sec = 0.0
        silence_total_sec = 0.0
        noise_dbfs_vals: list[float] = []

        for idx, s in enumerate(samples):
            speech_total_sec += float(s.get("speech_sec") or 0.0)
            silence_total_sec += float(s.get("silence_sec") or 0.0)
            if s.get("audio_rms_dbfs") is not None:
                noise_dbfs_vals.append(float(s["audio_rms_dbfs"]))
            s_ts = max(since_utc, int(s["ts_utc"]))
            if idx + 1 < len(samples):
                dt = max(0, min(1800, int(samples[idx + 1]["ts_utc"]) - int(s["ts_utc"])))
            else:
                dt = max(0, min(300, now_utc - int(s["ts_utc"])))
            e_ts = min(now_utc, int(s["ts_utc"]) + dt)
            if e_ts <= s_ts:
                continue
            if s.get("is_charging"):
                charging_spans.append((s_ts, e_ts))
            elif s.get("ble_connected"):
                connected_spans.append((s_ts, e_ts))
            else:
                disconnected_spans.append((s_ts, e_ts))

        offline_sd_spans: list[tuple[int, int]] = []
        raw_offline_wakes: list[tuple[int, int]] = []
        acoustic_sleep_spans: list[tuple[int, int]] = []
        live_audio_spans: list[tuple[int, int]] = []
        cold_boots_window = 0

        for ev in events:
            et = ev.get("event_type")
            raw_start = int(ev.get("ts_utc") or since_utc)
            raw_end = int(ev.get("end_utc") or raw_start)
            start_ts = max(since_utc, raw_start)
            end_ts = min(now_utc, raw_end)
            if et == "OFFLINE_SD_CAPTURE":
                if end_ts > start_ts:
                    offline_sd_spans.append((start_ts, end_ts))
                if raw_start >= since_utc:
                    raw_offline_wakes.append((raw_start, max(raw_start + 1, raw_end)))
            elif et == "AAD_ACOUSTIC_SLEEP":
                if end_ts > start_ts:
                    acoustic_sleep_spans.append((start_ts, end_ts))
            elif et == "LIVE_AUDIO_SESSION":
                if end_ts > start_ts:
                    live_audio_spans.append((start_ts, end_ts))
            elif et == "COLD_BOOT_DETECTED":
                cold_boots_window += 1

        # Partition wall-clock time strictly in priority order:
        # charging > live_ble > offline_sd > acoustic_sleep > disconnected_standby
        merged_charging = _merge_intervals(charging_spans)
        occupied = list(merged_charging)

        merged_live = _subtract_intervals(_merge_intervals(connected_spans + live_audio_spans), occupied)
        occupied = _merge_intervals(occupied + merged_live)

        merged_offline = _subtract_intervals(_merge_intervals(offline_sd_spans), occupied)
        occupied = _merge_intervals(occupied + merged_offline)

        merged_sleep = _subtract_intervals(_merge_intervals(acoustic_sleep_spans), occupied)
        occupied = _merge_intervals(occupied + merged_sleep)

        merged_disconnected = _subtract_intervals(_merge_intervals(disconnected_spans), occupied)

        overnight_wake_events = sum(
            1 for wake_s, _ in _merge_intervals(raw_offline_wakes) if _is_overnight_hour(wake_s)
        )

        charging_sec = float(sum(e - s for s, e in merged_charging))
        live_ble_sec = float(sum(e - s for s, e in merged_live))
        offline_sd_sec = float(sum(e - s for s, e in merged_offline))
        acoustic_sleep_sec = float(sum(e - s for s, e in merged_sleep))
        overnight_sleep_sec = float(sum(_overnight_overlap_sec(s, e) for s, e in merged_sleep))
        disconnected_sec = float(sum(e - s for s, e in merged_disconnected))

        activity_breakdown_min = _round_bounded_minutes(
            {
                "charging_min": charging_sec,
                "live_ble_min": live_ble_sec,
                "offline_sd_min": offline_sd_sec,
                "acoustic_sleep_min": acoustic_sleep_sec,
                "disconnected_standby_min": disconnected_sec,
            },
            max_total_min=window_hours * 60,
        )
        overnight_sleep_min = min(
            activity_breakdown_min["acoustic_sleep_min"],
            int(round(overnight_sleep_sec / 60.0)),
        )

        # 2. Battery health & drain rate (%/hr across non-charging intervals)
        bat_vals = [int(s["battery_level"]) for s in samples if s.get("battery_level") is not None]
        drain_drop_pct = 0.0
        drain_hours = 0.0
        for idx in range(len(samples) - 1):
            a, b = samples[idx], samples[idx + 1]
            if a.get("is_charging") or b.get("is_charging"):
                continue
            ba, bb = a.get("battery_level"), b.get("battery_level")
            if ba is None or bb is None:
                continue
            dt_h = (int(b["ts_utc"]) - int(a["ts_utc"])) / 3600.0
            if 0.05 <= dt_h <= 12.0 and ba >= bb:
                drain_drop_pct += float(ba - bb)
                drain_hours += dt_h

        drain_pct_per_hour = (
            round(drain_drop_pct / drain_hours, 2)
            if drain_hours >= 0.1 and drain_drop_pct > 0
            else None
        )
        est_hours_remaining = (
            round(self._battery_level / drain_pct_per_hour, 1)
            if (self._battery_level is not None and drain_pct_per_hour and drain_pct_per_hour > 0.1)
            else None
        )
        charge_sessions = sum(1 for e in events if e.get("event_type") == "CHARGING_STARTED")

        def _point_dict(s: dict[str, Any]) -> dict[str, Any]:
            return {
                "ts_utc": int(s["ts_utc"]),
                "battery_level": s.get("battery_level"),
                "battery_mv": s.get("battery_mv"),
                "is_charging": bool(s.get("is_charging")),
                "ble_connected": bool(s.get("ble_connected")),
                "rssi": s.get("rssi"),
                "audio_rms_dbfs": s.get("audio_rms_dbfs"),
            }

        step = max(1, len(samples) // 72)
        points = [_point_dict(s) for s in samples[::step]]
        if samples and points and points[-1]["ts_utc"] != int(samples[-1]["ts_utc"]):
            points.append(_point_dict(samples[-1]))

        # 3. Ring capacity percentage
        ring_capacity_pct: float | None = None
        if self._ring_capacity_packets and self._ring_capacity_packets > 0:
            unread = max(0, int(self._ring_unread_records or 0))
            ring_capacity_pct = round(min(100.0, (unread / self._ring_capacity_packets) * 100.0), 2)

        # 4. Actionable plain-English anomalies (for clickable UI drawers)
        anomalies: list[dict[str, str]] = []
        if self._battery_level is not None and self._battery_level <= LOW_BATTERY_PCT and not self._charging:
            anomalies.append(
                {
                    "id": "low_battery",
                    "severity": "warn",
                    "title": f"Battery low ({self._battery_level}%)",
                    "why": "Below 3500 mV (3 consecutive samples), the pendant powers off to protect its 150 mAh LiPo cell.",
                    "action": "Place Omi on the magnetic charging dock for ~45 minutes.",
                }
            )
        if self._ring_dropped_packets and self._ring_dropped_packets > 0:
            anomalies.append(
                {
                    "id": "ring_dropped",
                    "severity": "alert",
                    "title": f"{self._ring_dropped_packets} SD ring packets overwritten",
                    "why": "The 512 MB SD NAND ring wrapped before unread audio was synced to your phone.",
                    "action": "Tap Sync SD Card in the app and verify auto-sync stays enabled.",
                }
            )
        if self._mic_overrun_count and self._mic_overrun_count > 0:
            anomalies.append(
                {
                    "id": "mic_overruns",
                    "severity": "warn",
                    "title": f"{self._mic_overrun_count} microphone DMA overrun(s)",
                    "why": "The pendant audio pipeline briefly fell behind capturing 16 kHz PDM frames.",
                    "action": "Usually transient during heavy SD drains; reboot pendant if count keeps climbing.",
                }
            )
        if self._ble_tx_drop_count and self._ble_tx_drop_count > 0:
            anomalies.append(
                {
                    "id": "ble_tx_drops",
                    "severity": "warn",
                    "title": f"{self._ble_tx_drop_count} live Bluetooth packet drop(s)",
                    "why": "Weak Bluetooth signal or phone interference dropped live Opus notifications (offline SD ring acts as backup).",
                    "action": "Keep phone in the same room or let the SD ring backfill catch up.",
                }
            )
        if self._storage_error_count and self._storage_error_count > 0:
            anomalies.append(
                {
                    "id": "sd_storage_errors",
                    "severity": "alert",
                    "title": f"{self._storage_error_count} SD NAND read/write fault(s)",
                    "why": "Hardware SPI storage reported errors while writing or reading offline records.",
                    "action": "Update to official FW 3.0.26 (includes the SD SPI CMD12 stability fix) and drain unread audio.",
                }
            )
        if self._last_fatal:
            anomalies.append(
                {
                    "id": "last_fatal",
                    "severity": "alert",
                    "title": "Previous firmware crash detected",
                    "why": "The pendant boot record flagged a fatal fault or watchdog reset on an earlier boot.",
                    "action": "Check safe-mode status and keep firmware updated to official v3.0.26+.",
                }
            )
        if self._rtc_drift_sec is not None and abs(self._rtc_drift_sec) >= 60:
            anomalies.append(
                {
                    "id": "rtc_drift",
                    "severity": "info",
                    "title": f"Offline clock drift ({self._rtc_drift_sec:+d}s)",
                    "why": "While powered off or disconnected, the pendant estimates elapsed time using its 12.5 Hz IMU timer, which can drift a few minutes overnight.",
                    "action": "Already re-synced automatically on connect; official FW 3.0.26 improves clock recovery.",
                }
            )

        return {
            "window_hours": window_hours,
            "generated_utc": now_utc,
            "last_known": self.get_last_known(),
            "battery_health": {
                "latest_pct": self._battery_level,
                "latest_mv": self._battery_mv,
                "min_pct": min(bat_vals) if bat_vals else self._battery_level,
                "max_pct": max(bat_vals) if bat_vals else self._battery_level,
                "drain_pct_per_hour": drain_pct_per_hour,
                "estimated_hours_remaining": est_hours_remaining,
                "charge_sessions_count": charge_sessions,
                "points": points,
            },
            "activity_breakdown_min": activity_breakdown_min,
            "acoustic_summary": {
                "speaking_min": round(speech_total_sec / 60.0, 1),
                "quiet_min": round(silence_total_sec / 60.0, 1),
                "avg_noise_dbfs": (
                    round(sum(noise_dbfs_vals) / len(noise_dbfs_vals), 1)
                    if noise_dbfs_vals
                    else None
                ),
                "overnight_sleep_min": overnight_sleep_min,
                "overnight_wake_events": overnight_wake_events,
            },
            "diagnostics": {
                "tier2_supported": self._tier2_supported,
                "tier2_upgrade_note": (
                    None
                    if self._tier2_supported
                    else "Flash 3.0.27-citta (or official 3.0.26) via BLE OTA to unlock exact mV voltage, hardware reset cause, IMU motion, and Wi-Fi 6."
                ),
                "uptime_sec": self._uptime_sec,
                "reset_cause": self._reset_cause,
                "reset_cause_label": self._reset_cause_label,
                "rtc_drift_sec": self._rtc_drift_sec,
                "cold_boots_24h": cold_boots_window,
                "mic_overrun_count": self._mic_overrun_count,
                "ble_tx_drop_count": self._ble_tx_drop_count,
                "storage_error_count": self._storage_error_count,
                "ring_capacity_pct": ring_capacity_pct,
                "ring_capacity_packets": self._ring_capacity_packets,
                "ring_unread_records": self._ring_unread_records or 0,
                "ring_dropped_packets": self._ring_dropped_packets or 0,
                "conn_interval_ms": self._conn_interval_ms,
                "tx_phy": self._tx_phy,
                "rx_phy": self._rx_phy,
                "boot_count": self._boot_count,
                "safe_mode_active": self._safe_mode_active,
                "last_fatal": self._last_fatal,
                "boot_identity_sha256": self._boot_identity_sha256,
                "capabilities": decode_features_bitmask(self._features_bitmask),
            },
            "motion": {
                "supported": self._imu_supported,
                "motion_state": self._motion_state,
                "motion_state_label": self._motion_state_label,
                "step_count": self._step_count,
                "accel_mg": list(self._accel_mg) if self._accel_mg is not None else None,
                "motion_variance_mg": self._motion_variance_mg,
                "temp_c": self._temp_c,
                "tap_count": self._tap_count,
                "stationary_sec": self._stationary_sec,
            },
            "wifi": {
                "supported": self._wifi_supported,
                "scan_supported": self._wifi_scan_supported,
                "tcp_sync_supported": self._wifi_tcp_sync_supported,
                "state": self._wifi_state,
                "state_label": self._wifi_state_label or ("idle_off" if self._wifi_supported else None),
                "last_err": self._wifi_last_err,
                "ap_count": self._wifi_ap_count,
                "strongest_rssi": self._wifi_strongest_rssi,
                "strongest_channel": self._wifi_strongest_channel,
                "strongest_bssid": self._wifi_strongest_bssid,
                "strongest_ssid": self._wifi_strongest_ssid,
                "synced_records": self._wifi_synced_records,
            },
            "ota": {
                "state": self._ota_state,
                "progress_pct": self._ota_progress_pct,
                "target_fw": self._ota_target_fw,
                "detail": self._ota_detail,
            },
            "anomalies": anomalies,
            "events": events[:40],
        }
