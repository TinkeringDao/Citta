/*
 * Citta CV1 Power-Gated Nordic nRF7002 Wi-Fi 6 Service (0 uA idle).
 *
 * GATT Service: 19B10050-E8F2-537E-4F6C-D104768A1214
 *   CTRL   19B10051 (WRITE | WRITE_WITHOUT_RESPONSE):
 *     0x01: Config [len][ssid][len][pass][len][url]
 *     0x02: Start Wi-Fi 6 SD sync (returns -ENOTSUP in scan-only build)
 *     0x03: Start 2.4/5 GHz Wi-Fi 6 scan (powers up nRF7002, scans, immediately powers down)
 *     0x04: Abort & power-gate off
 *   STATUS 19B10052 (READ | NOTIFY): 32-byte packed LE snapshot matching parse_wifi_status()
 */

#include "citta_wifi.h"

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/util.h>

#if defined(CONFIG_WIFI) && defined(CONFIG_NET_L2_WIFI_MGMT)
#include <zephyr/net/net_event.h>
#include <zephyr/net/net_if.h>
#include <zephyr/net/net_mgmt.h>
#include <zephyr/net/wifi_mgmt.h>
#define CITTA_HAS_WIFI_MGMT 1
#else
#define CITTA_HAS_WIFI_MGMT 0
#endif

LOG_MODULE_REGISTER(citta_wifi, CONFIG_LOG_DEFAULT_LEVEL);

#define WIFI_OP_CONFIG      0x01
#define WIFI_OP_START_SYNC  0x02
#define WIFI_OP_SCAN        0x03
#define WIFI_OP_ABORT       0x04

#define WIFI_STATE_IDLE_OFF   0
#define WIFI_STATE_SCANNING   1
#define WIFI_STATE_CONNECTING 2
#define WIFI_STATE_SYNCING_SD 3
#define WIFI_STATE_COMPLETED  4
#define WIFI_STATE_ERROR      5

#define WIFI_SCAN_TIMEOUT_MS  15000

extern bool is_connected;
extern bool is_off;

#if DT_NODE_HAS_STATUS(DT_NODELABEL(rfsw_en_pin), okay)
static const struct gpio_dt_spec s_rfsw_en = GPIO_DT_SPEC_GET(DT_NODELABEL(rfsw_en_pin), gpios);
#endif

struct __packed citta_wifi_status_pkt {
    uint8_t version;
    uint8_t caps;              /* bit0=scan, bit1=tcp_sync */
    uint8_t state;
    int8_t last_err;
    uint8_t ap_count;
    int8_t strongest_rssi;
    uint8_t strongest_channel;
    uint8_t reserved;
    uint8_t strongest_bssid[6];
    uint32_t synced_records;
    char strongest_ssid[14];
};

BUILD_ASSERT(sizeof(struct citta_wifi_status_pkt) == 32, "citta_wifi_status_pkt must be 32 bytes");

static K_MUTEX_DEFINE(s_wifi_mutex);

static struct citta_wifi_status_pkt s_status = {
    .version = 1,
    .caps =
#if CITTA_HAS_WIFI_MGMT
        0x01, /* Scan-only verified capability */
#else
        0x00,
#endif
    .state = WIFI_STATE_IDLE_OFF,
};

static bool s_notify_enabled = false;
static bool s_wifi_initialized = false;
static char s_cfg_ssid[33];
static char s_cfg_pass[65];
static char s_cfg_url[97];

static struct k_work s_wifi_action_work;
static struct k_work_delayable s_wifi_timeout_work;
static atomic_t s_pending_op = ATOMIC_INIT(0);

/* Service UUID: 19B10050-E8F2-537E-4F6C-D104768A1214 */
static struct bt_uuid_128 citta_wifi_svc_uuid = BT_UUID_INIT_128(
    BT_UUID_128_ENCODE(0x19B10050, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

/* CTRL UUID: 19B10051-E8F2-537E-4F6C-D104768A1214 */
static struct bt_uuid_128 citta_wifi_ctrl_uuid = BT_UUID_INIT_128(
    BT_UUID_128_ENCODE(0x19B10051, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

/* STATUS UUID: 19B10052-E8F2-537E-4F6C-D104768A1214 */
static struct bt_uuid_128 citta_wifi_status_uuid = BT_UUID_INIT_128(
    BT_UUID_128_ENCODE(0x19B10052, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214));

static struct bt_gatt_service citta_wifi_service;

static inline int8_t clamp_wifi_err(int err)
{
    if (err == 0) {
        return 0;
    }
    if (err < 0) {
        return (int8_t) CLAMP(err, -127, -1);
    }
    return (int8_t) CLAMP(err, 1, 127);
}

static void notify_wifi_status_copy(const struct citta_wifi_status_pkt *pkt)
{
    if (s_notify_enabled && is_connected && !is_off) {
        /* Attr layout: [0]=Primary, [1]=CTRL Decl, [2]=CTRL Val, [3]=STATUS Decl, [4]=STATUS Val, [5]=CCC */
        (void) bt_gatt_notify(NULL, &citta_wifi_service.attrs[4], pkt, sizeof(*pkt));
    }
}

static void restore_ble_rf_switch(void)
{
    if (is_off) {
        return;
    }
#if DT_NODE_HAS_STATUS(DT_NODELABEL(rfsw_en_pin), okay)
    if (device_is_ready(s_rfsw_en.port)) {
        (void) gpio_pin_set_dt(&s_rfsw_en, 1);
    }
#endif
}

#if CITTA_HAS_WIFI_MGMT
static struct net_mgmt_event_callback s_wifi_mgmt_cb;

static struct net_if *get_wifi_iface(void)
{
    return net_if_get_first_wifi();
}

static void wifi_power_down_iface_locked(void)
{
    k_work_cancel_delayable(&s_wifi_timeout_work);
    struct net_if *iface = get_wifi_iface();
    if (iface != NULL && net_if_is_up(iface)) {
        (void) net_if_down(iface);
    }
    restore_ble_rf_switch();
}

static void wifi_mgmt_event_handler(struct net_mgmt_event_callback *cb,
                                    uint32_t mgmt_event,
                                    struct net_if *iface)
{
    ARG_UNUSED(iface);

    if (mgmt_event == NET_EVENT_WIFI_SCAN_RESULT) {
        const struct wifi_scan_result *res = (const struct wifi_scan_result *) cb->info;
        if (res == NULL) {
            return;
        }
        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
        if (s_status.state == WIFI_STATE_SCANNING) {
            if (s_status.ap_count < 255) {
                s_status.ap_count++;
            }
            if (s_status.strongest_rssi == 0 || res->rssi > s_status.strongest_rssi) {
                s_status.strongest_rssi = res->rssi;
                s_status.strongest_channel = (uint8_t) res->channel;
                memset(s_status.strongest_bssid, 0, sizeof(s_status.strongest_bssid));
                memcpy(s_status.strongest_bssid,
                       res->mac,
                       MIN(sizeof(s_status.strongest_bssid), (size_t) res->mac_length));
                memset(s_status.strongest_ssid, 0, sizeof(s_status.strongest_ssid));
                if (res->ssid_length > 0) {
                    size_t copy_len = MIN((size_t) res->ssid_length, sizeof(s_status.strongest_ssid) - 1);
                    memcpy(s_status.strongest_ssid, res->ssid, copy_len);
                }
            }
        }
        k_mutex_unlock(&s_wifi_mutex);
    } else if (mgmt_event == NET_EVENT_WIFI_SCAN_DONE) {
        const struct wifi_status *st = (const struct wifi_status *) cb->info;
        int err = (st != NULL) ? st->status : 0;
        struct citta_wifi_status_pkt snapshot;

        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
        wifi_power_down_iface_locked();
        s_status.last_err = clamp_wifi_err(err);
        s_status.state = (err == 0) ? WIFI_STATE_COMPLETED : WIFI_STATE_ERROR;
        snapshot = s_status;
        k_mutex_unlock(&s_wifi_mutex);

        printk("citta_wifi: scan done err=%d aps=%u strongest=%s (%d dBm)\n",
               err,
               snapshot.ap_count,
               snapshot.strongest_ssid,
               snapshot.strongest_rssi);
        notify_wifi_status_copy(&snapshot);
    }
}
#endif /* CITTA_HAS_WIFI_MGMT */

static void wifi_timeout_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    struct citta_wifi_status_pkt snapshot;
    bool notify = false;

    k_mutex_lock(&s_wifi_mutex, K_FOREVER);
#if CITTA_HAS_WIFI_MGMT
    wifi_power_down_iface_locked();
#endif
    if (s_status.state == WIFI_STATE_SCANNING || s_status.state == WIFI_STATE_CONNECTING ||
        s_status.state == WIFI_STATE_SYNCING_SD) {
        s_status.state = WIFI_STATE_ERROR;
        s_status.last_err = clamp_wifi_err(-ETIMEDOUT);
        snapshot = s_status;
        notify = true;
    }
    k_mutex_unlock(&s_wifi_mutex);

    if (notify) {
        notify_wifi_status_copy(&snapshot);
    }
}

static void wifi_action_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    uint8_t op = (uint8_t) atomic_set(&s_pending_op, 0);
    struct citta_wifi_status_pkt snapshot;

    if (op == 0 || is_off) {
        return;
    }

    if (op == WIFI_OP_ABORT) {
        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
#if CITTA_HAS_WIFI_MGMT
        wifi_power_down_iface_locked();
#endif
        s_status.state = WIFI_STATE_IDLE_OFF;
        s_status.last_err = 0;
        snapshot = s_status;
        k_mutex_unlock(&s_wifi_mutex);
        notify_wifi_status_copy(&snapshot);
        return;
    }

    if (op == WIFI_OP_SCAN) {
#if CITTA_HAS_WIFI_MGMT
        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
        if (s_status.state == WIFI_STATE_SCANNING) {
            k_mutex_unlock(&s_wifi_mutex);
            return;
        }
        struct net_if *iface = get_wifi_iface();
        if (iface == NULL) {
            s_status.state = WIFI_STATE_ERROR;
            s_status.last_err = clamp_wifi_err(-ENODEV);
            snapshot = s_status;
            k_mutex_unlock(&s_wifi_mutex);
            notify_wifi_status_copy(&snapshot);
            return;
        }
        s_status.ap_count = 0;
        s_status.strongest_rssi = 0;
        s_status.strongest_channel = 0;
        memset(s_status.strongest_bssid, 0, sizeof(s_status.strongest_bssid));
        memset(s_status.strongest_ssid, 0, sizeof(s_status.strongest_ssid));
        s_status.last_err = 0;
        s_status.state = WIFI_STATE_SCANNING;
        snapshot = s_status;
        k_mutex_unlock(&s_wifi_mutex);
        notify_wifi_status_copy(&snapshot);

        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
        int err = net_if_up(iface);
        if (err != 0 && err != -EALREADY) {
            wifi_power_down_iface_locked();
            s_status.state = WIFI_STATE_ERROR;
            s_status.last_err = clamp_wifi_err(err);
            snapshot = s_status;
            k_mutex_unlock(&s_wifi_mutex);
            notify_wifi_status_copy(&snapshot);
            return;
        }

        k_work_reschedule(&s_wifi_timeout_work, K_MSEC(WIFI_SCAN_TIMEOUT_MS));
        err = net_mgmt(NET_REQUEST_WIFI_SCAN, iface, NULL, 0);
        if (err != 0) {
            wifi_power_down_iface_locked();
            s_status.state = WIFI_STATE_ERROR;
            s_status.last_err = clamp_wifi_err(err);
            snapshot = s_status;
            k_mutex_unlock(&s_wifi_mutex);
            notify_wifi_status_copy(&snapshot);
            return;
        }
        k_mutex_unlock(&s_wifi_mutex);
#else
        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
        s_status.state = WIFI_STATE_ERROR;
        s_status.last_err = clamp_wifi_err(-ENOTSUP);
        snapshot = s_status;
        k_mutex_unlock(&s_wifi_mutex);
        notify_wifi_status_copy(&snapshot);
#endif
        return;
    }

    if (op == WIFI_OP_START_SYNC) {
        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
        s_status.state = WIFI_STATE_ERROR;
        s_status.last_err = clamp_wifi_err(-ENOTSUP);
        snapshot = s_status;
        k_mutex_unlock(&s_wifi_mutex);
        notify_wifi_status_copy(&snapshot);
    }
}

static void wifi_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);
    s_notify_enabled = (value == BT_GATT_CCC_NOTIFY);
}

static ssize_t wifi_status_read_cb(struct bt_conn *conn,
                                   const struct bt_gatt_attr *attr,
                                   void *buf,
                                   uint16_t len,
                                   uint16_t offset)
{
    struct citta_wifi_status_pkt copy;
    k_mutex_lock(&s_wifi_mutex, K_FOREVER);
    copy = s_status;
    k_mutex_unlock(&s_wifi_mutex);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &copy, sizeof(copy));
}

static ssize_t wifi_ctrl_write_cb(struct bt_conn *conn,
                                  const struct bt_gatt_attr *attr,
                                  const void *buf,
                                  uint16_t len,
                                  uint16_t offset,
                                  uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(flags);

    if (offset != 0 || len < 1) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    const uint8_t *data = (const uint8_t *) buf;
    uint8_t op = data[0];

    if (op == WIFI_OP_CONFIG) {
        size_t pos = 1;
        if (pos >= len) {
            return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
        }
        uint8_t ssid_len = data[pos++];
        if (pos + ssid_len > len || ssid_len >= sizeof(s_cfg_ssid)) {
            return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
        }
        k_mutex_lock(&s_wifi_mutex, K_FOREVER);
        memset(s_cfg_ssid, 0, sizeof(s_cfg_ssid));
        memset(s_cfg_pass, 0, sizeof(s_cfg_pass));
        memset(s_cfg_url, 0, sizeof(s_cfg_url));
        memcpy(s_cfg_ssid, &data[pos], ssid_len);
        pos += ssid_len;

        if (pos < len) {
            uint8_t pass_len = data[pos++];
            if (pos + pass_len > len || pass_len >= sizeof(s_cfg_pass)) {
                k_mutex_unlock(&s_wifi_mutex);
                return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
            }
            memcpy(s_cfg_pass, &data[pos], pass_len);
            pos += pass_len;
        }
        if (pos < len) {
            uint8_t url_len = data[pos++];
            if (pos + url_len > len || url_len >= sizeof(s_cfg_url)) {
                k_mutex_unlock(&s_wifi_mutex);
                return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
            }
            memcpy(s_cfg_url, &data[pos], url_len);
        }
        k_mutex_unlock(&s_wifi_mutex);
        return len;
    }

    if (op == WIFI_OP_SCAN || op == WIFI_OP_START_SYNC || op == WIFI_OP_ABORT) {
        atomic_set(&s_pending_op, (atomic_val_t) op);
        k_work_submit(&s_wifi_action_work);
        return len;
    }

    return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
}

/* Attr layout: [0]=Primary, [1]=CTRL Decl, [2]=CTRL Val, [3]=STATUS Decl, [4]=STATUS Val, [5]=CCC */
static struct bt_gatt_attr citta_wifi_attrs[] = {
    BT_GATT_PRIMARY_SERVICE(&citta_wifi_svc_uuid),
    BT_GATT_CHARACTERISTIC(&citta_wifi_ctrl_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
                           BT_GATT_PERM_WRITE,
                           NULL,
                           wifi_ctrl_write_cb,
                           NULL),
    BT_GATT_CHARACTERISTIC(&citta_wifi_status_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ,
                           wifi_status_read_cb,
                           NULL,
                           NULL),
    BT_GATT_CCC(wifi_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
};

static struct bt_gatt_service citta_wifi_service = BT_GATT_SERVICE(citta_wifi_attrs);

void citta_wifi_power_down(void)
{
    atomic_set(&s_pending_op, 0);
#if CITTA_HAS_WIFI_MGMT
    k_mutex_lock(&s_wifi_mutex, K_FOREVER);
    if (s_wifi_initialized) {
        wifi_power_down_iface_locked();
    } else {
        struct net_if *iface = get_wifi_iface();
        if (iface != NULL && net_if_is_up(iface)) {
            (void) net_if_down(iface);
        }
    }
    s_status.state = WIFI_STATE_IDLE_OFF;
    k_mutex_unlock(&s_wifi_mutex);
#endif
}

int citta_wifi_init_and_register(void)
{
    k_work_init(&s_wifi_action_work, wifi_action_work_handler);
    k_work_init_delayable(&s_wifi_timeout_work, wifi_timeout_handler);
    s_wifi_initialized = true;

#if CITTA_HAS_WIFI_MGMT
    net_mgmt_init_event_callback(&s_wifi_mgmt_cb,
                                 wifi_mgmt_event_handler,
                                 NET_EVENT_WIFI_SCAN_RESULT | NET_EVENT_WIFI_SCAN_DONE);
    net_mgmt_add_event_callback(&s_wifi_mgmt_cb);
    /* Guarantee 0 uA power-gated idle at boot */
    k_mutex_lock(&s_wifi_mutex, K_FOREVER);
    wifi_power_down_iface_locked();
    k_mutex_unlock(&s_wifi_mutex);
#endif

    int err = bt_gatt_service_register(&citta_wifi_service);
    if (err) {
        LOG_ERR("Failed to register Citta Wi-Fi GATT service (err %d)", err);
        return err;
    }

    printk("citta_wifi: nRF7002 GATT service ready (caps=0x%02x, 0 uA idle)\n", s_status.caps);
    return 0;
}
