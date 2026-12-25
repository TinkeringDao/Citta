#!/usr/bin/env python3
"""Idempotently overlay Citta 3.0.27-citta IMU & Wi-Fi 6 sources onto BasedHardware/omi v3.0.26.

Never modifies main.c, pm_static.yml, bootloader/, sysbuild.*, transport_start_safe(), or push_to_gatt().
nRF7002 (wlan0) uses CONFIG_NRF_WIFI_IF_AUTO_START=n (NET_IF_NO_AUTO_START), keeping QSPI & BUCKEN/IOVDD at 0 uA
until an explicit BLE scan request; never add wlan0 to safe_mode_devices.c because NET_DEVICE_DT_INST_DEFINE
does not emit into Zephyr's __deferred_init_list.
"""

from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path


def _patch_once(path: Path, anchor: str, addition: str, sentinel: str) -> None:
    text = path.read_text(encoding="utf-8")
    if sentinel in text:
        return
    if anchor not in text:
        raise RuntimeError(f"Anchor not found in {path}: {anchor!r}")
    path.write_text(text.replace(anchor, anchor + addition, 1), encoding="utf-8")


def apply(omi_dir: Path, wifi_mode: str) -> None:
    src_root = Path(__file__).resolve().parent
    app_src = omi_dir / "src"

    # 1. Copy Citta C modules into omi/src/
    for fname in ("citta_imu.h", "citta_imu.c", "citta_wifi.h", "citta_wifi.c"):
        shutil.copy2(src_root / fname, app_src / fname)

    # 2. omi/Kconfig: add CONFIG_CITTA_ENABLE_IMU and CONFIG_CITTA_ENABLE_WIFI
    kconfig = omi_dir / "Kconfig"
    ktext = kconfig.read_text(encoding="utf-8")
    if "config CITTA_ENABLE_IMU" not in ktext:
        kconfig.write_text(
            ktext.rstrip()
            + """

config CITTA_ENABLE_IMU
    bool "Enable Citta ST LSM6DS3TR-C 6-axis IMU GATT telemetry (32403790)"
    default n

config CITTA_ENABLE_WIFI
    bool "Enable Citta power-gated Nordic nRF7002 Wi-Fi 6 GATT service (19B10050)"
    default n
""",
            encoding="utf-8",
        )

    # 3. omi/CMakeLists.txt: add citta_imu.c and citta_wifi.c under Kconfig guards
    _patch_once(
        omi_dir / "CMakeLists.txt",
        "if(CONFIG_OMI_ENABLE_OFFLINE_STORAGE)\n    list(APPEND core_sources src/lib/core/storage.c)\nendif()\n",
        """
if(CONFIG_CITTA_ENABLE_IMU)
    list(APPEND app_sources src/citta_imu.c)
endif()

if(CONFIG_CITTA_ENABLE_WIFI)
    list(APPEND app_sources src/citta_wifi.c)
endif()
""",
        sentinel="src/citta_imu.c",
    )

    # 4. Safe-mode isolation: ensure wlan0 is NOT placed in app.overlay deferred-init or safe_mode_devices.c
    # (Nordic's NET_DEVICE_DT_INST_DEFINE ignores zephyr,deferred-init, so device_init(wlan0) would return -ENOENT
    # and abort main() before BLE starts; CONFIG_NRF_WIFI_IF_AUTO_START=n already keeps nRF7002 at 0 uA in all modes).
    overlay_path = omi_dir / "app.overlay"
    overlay_text = overlay_path.read_text(encoding="utf-8")
    if "&wlan0 { zephyr,deferred-init; };\n" in overlay_text:
        overlay_path.write_text(
            overlay_text.replace("&wlan0 { zephyr,deferred-init; };\n", ""),
            encoding="utf-8",
        )

    smd_path = app_src / "safe_mode_devices.c"
    smd_text = smd_path.read_text(encoding="utf-8")
    wlan_smd_block = """#if defined(CONFIG_WIFI_NRF70) && DT_NODE_HAS_STATUS(DT_NODELABEL(wlan0), okay)
    DEVICE_DT_GET(DT_NODELABEL(wlan0)),
#endif
"""
    if wlan_smd_block in smd_text:
        smd_path.write_text(smd_text.replace(wlan_smd_block, ""), encoding="utf-8")

    # 4b. Power-down hook in src/lib/core/button.c turnoff_all() so powering off mid-Wi-Fi-scan
    # cleanly drives nRF7002 BUCKEN/IOVDD low before entering System OFF.
    button_c = app_src / "lib/core/button.c"
    _patch_once(
        button_c,
        '#include "transport.h"\n',
        """#ifdef CONFIG_CITTA_ENABLE_WIFI
#include "../../citta_wifi.h"
#endif
""",
        sentinel='citta_wifi.h"',
    )
    _patch_once(
        button_c,
        "    transport_off();\n",
        """#ifdef CONFIG_CITTA_ENABLE_WIFI
    citta_wifi_power_down();
#endif
""",
        sentinel="citta_wifi_power_down();",
    )

    # 5. src/lib/core/features.h: add OMI_FEATURE_WIFI = (1 << 12)
    _patch_once(
        app_src / "lib/core/features.h",
        "    OMI_FEATURE_POWER_CONTROL = (1 << 11),\n",
        "    OMI_FEATURE_WIFI = (1 << 12),\n",
        sentinel="OMI_FEATURE_WIFI",
    )

    # 6. src/lib/core/transport.c: includes, feature bits, and normal-mode GATT registration ONLY
    transport = app_src / "lib/core/transport.c"
    _patch_once(
        transport,
        '#include "features.h"\n',
        """#ifdef CONFIG_CITTA_ENABLE_IMU
#include "citta_imu.h"
#endif
#ifdef CONFIG_CITTA_ENABLE_WIFI
#include "citta_wifi.h"
#endif
""",
        sentinel='#include "citta_imu.h"',
    )
    _patch_once(
        transport,
        "    features |= OMI_FEATURE_POWER_CONTROL;\n",
        """#ifdef CONFIG_CITTA_ENABLE_IMU
    features |= OMI_FEATURE_ACCELEROMETER;
#endif
#ifdef CONFIG_CITTA_ENABLE_WIFI
    features |= OMI_FEATURE_WIFI;
#endif
""",
        sentinel="CONFIG_CITTA_ENABLE_WIFI",
    )
    _patch_once(
        transport,
        "    bt_gatt_service_register(&diagnostics_service);\n",
        """#ifdef CONFIG_CITTA_ENABLE_IMU
    (void) citta_imu_init_and_register();
#endif
#ifdef CONFIG_CITTA_ENABLE_WIFI
    (void) citta_wifi_init_and_register();
#endif
""",
        sentinel="citta_imu_init_and_register",
    )

    # 7. omi/omi.conf: bump version to 3.0.27-citta, enable I2C + Citta IMU + nRF7002 Wi-Fi 6
    omi_conf = omi_dir / "omi.conf"
    ctext = omi_conf.read_text(encoding="utf-8")
    ctext, n1 = re.subn(
        r'CONFIG_BT_DIS_FW_REV_STR="[^"]+"',
        'CONFIG_BT_DIS_FW_REV_STR="3.0.27-citta"',
        ctext,
        count=1,
    )
    # Keep MCUboot sign version at 3.0.26 per BasedHardware dev_ota.py contract:
    # CONFIG_MCUBOOT_DOWNGRADE_PREVENTION=y compares major.minor.rev, so keeping 3.0.26
    # allows 1-tap BLE rollback to official stock 3.0.26 while BLE DIS reports "3.0.27-citta".
    ctext, n2 = re.subn(
        r'CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION="[^"]+"',
        'CONFIG_MCUBOOT_IMGTOOL_SIGN_VERSION="3.0.26"',
        ctext,
        count=1,
    )
    if n1 != 1 or n2 != 1:
        raise RuntimeError(f"Failed to update firmware version strings in {omi_conf} (n1={n1}, n2={n2})")
    ctext = ctext.replace("CONFIG_I2C=n", "CONFIG_I2C=y")

    # Strip previous Citta appendix if re-running with a different wifi_mode
    marker = "# --- CITTA CV1 3.0.27 OVERLAY ---"
    if marker in ctext:
        ctext = ctext.split(marker, 1)[0].rstrip() + "\n"

    if wifi_mode == "scan-only":
        wifi_conf_block = """
# Nordic nRF7002 Wi-Fi 6 (Scan-Only, 0 uA idle power-gated via NRF_WIFI_IF_AUTO_START=n)
CONFIG_CITTA_ENABLE_WIFI=y
CONFIG_WIFI=y
CONFIG_WIFI_NRF70=y
CONFIG_NRF70_SCAN_ONLY=y
CONFIG_NRF_WIFI_IF_AUTO_START=n
CONFIG_NETWORKING=y
CONFIG_NET_L2_ETHERNET=y
CONFIG_NET_L2_WIFI_MGMT=y
CONFIG_NET_NATIVE=n
CONFIG_NET_OFFLOAD=y
CONFIG_NET_BUF_RX_COUNT=2
CONFIG_NET_BUF_TX_COUNT=2
CONFIG_NET_MGMT=y
CONFIG_NET_MGMT_EVENT=y
CONFIG_NET_MGMT_EVENT_INFO=y
CONFIG_NET_MGMT_EVENT_STACK_SIZE=2048
CONFIG_NET_MGMT_EVENT_QUEUE_TIMEOUT=5000
CONFIG_HEAP_MEM_POOL_IGNORE_MIN=y
CONFIG_WIFI_MGMT_RAW_SCAN_RESULTS=n
CONFIG_WIFI_MGMT_RAW_SCAN_RESULTS_ONLY=n
"""
    else:
        wifi_conf_block = """
# Citta Wi-Fi GATT service stub (if nRF7002 exceeds partition limits)
CONFIG_CITTA_ENABLE_WIFI=y
"""

    appendix = f"""
{marker}
CONFIG_SENSOR=y
CONFIG_LSM6DSL=y
CONFIG_CITTA_ENABLE_IMU=y
{wifi_conf_block.strip()}
"""
    omi_conf.write_text(ctext.rstrip() + "\n" + appendix, encoding="utf-8")
    print(f"Applied Citta 3.0.27-citta overlay (wifi_mode={wifi_mode}) to {omi_dir}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--omi-dir", required=True, type=Path)
    parser.add_argument("--wifi-mode", choices=("scan-only", "stub"), default="scan-only")
    args = parser.parse_args()
    apply(args.omi_dir, args.wifi_mode)


if __name__ == "__main__":
    main()
