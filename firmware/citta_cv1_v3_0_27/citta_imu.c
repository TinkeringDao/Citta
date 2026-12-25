/*
 * Citta CV1 ST LSM6DS3TR-C 6-axis IMU, Hardware Pedometer, Tap & Temperature Service.
 *
 * GATT Service: 32403790-0000-1000-7450-BF445E5829A2
 * Characteristic: 32403791-0000-1000-7450-BF445E5829A2 (READ | NOTIFY, 20-byte LE packet)
 *
 * Preserves CTRL10_C bit 5 (TIMER_EN) so imu.c System OFF RTC timestamping remains untouched.
 */

#include "citta_imu.h"

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/drivers/i2c.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/util.h>

LOG_MODULE_REGISTER(citta_imu, CONFIG_LOG_DEFAULT_LEVEL);

/* ST LSM6DS3TR-C Register Map (verified against ST lsm6ds3tr-c_reg.h) */
#define LSM6DS_REG_CTRL1_XL      0x10
#define LSM6DS_REG_CTRL2_G       0x11
#define LSM6DS_REG_CTRL3_C       0x12
#define LSM6DS_REG_CTRL6_C       0x15
#define LSM6DS_REG_CTRL10_C      0x19
#define LSM6DS_REG_TAP_SRC       0x1C
#define LSM6DS_REG_OUT_TEMP_L    0x20
#define LSM6DS_REG_OUTX_L_XL     0x28
#define LSM6DS_REG_STEP_CNT_L    0x4B
#define LSM6DS_REG_TAP_CFG       0x58
#define LSM6DS_REG_TAP_THS_6D    0x59
#define LSM6DS_REG_INT_DUR2      0x5A
#define LSM6DS_REG_WAKE_UP_THS   0x5B

#define LSM6DS_CTRL1_XL_26HZ_2G   0x20 /* ODR=26Hz (0010), FS=+-2g (00) */
#define LSM6DS_CTRL6_XL_HM_OFF    BIT(4) /* Low-power mode (~24 uA) */
#define LSM6DS_CTRL10_TIMER_EN    BIT(5)
#define LSM6DS_CTRL10_PEDO_EN     BIT(4) /* LSM6DS3TR-C hardware pedometer enable */
#define LSM6DS_CTRL10_FUNC_EN     BIT(2) /* Embedded functions enable */
#define LSM6DS_TAP_CFG_INT_EN     BIT(7) /* INTERRUPTS_ENABLE */
#define LSM6DS_TAP_CFG_INACT_MASK (BIT(6) | BIT(5)) /* Clear inactivity auto-sleep */
#define LSM6DS_TAP_CFG_XYZ_EN     (BIT(3) | BIT(2) | BIT(1))
#define LSM6DS_TAP_CFG_LIR        BIT(0) /* Latch interrupt until TAP_SRC read */
#define LSM6DS_TAP_SRC_IA         BIT(6)

#define CITTA_IMU_SAMPLE_MS       2000
#define CITTA_IMU_IDLE_SAMPLE_MS  30000
#define CITTA_IMU_RING_LEN        8

/* Defined in src/main.c */
extern bool is_connected;
extern bool is_charging;
extern bool is_off;

static const struct i2c_dt_spec imu_i2c = I2C_DT_SPEC_GET(DT_ALIAS(lsm6dsl));
static const struct gpio_dt_spec imu_en = GPIO_DT_SPEC_GET(DT_NODELABEL(lsm6dsl_en_pin), enable_gpios);

/* 20-byte packed little-endian telemetry matching Python/Kotlin parse_imu_telemetry() */
struct __packed citta_imu_packet {
    uint8_t version;
    uint8_t motion_state;      /* 0=on_desk, 1=worn, 2=walking, 3=charging */
    uint32_t step_count;       /* cumulative pedometer steps */
    int16_t accel_mg_x;
    int16_t accel_mg_y;
    int16_t accel_mg_z;
    uint16_t motion_variance_mg;
    int16_t temp_centi_c;      /* 2500 = 25.00 C */
    uint16_t tap_count;
    uint16_t stationary_sec;
};

BUILD_ASSERT(sizeof(struct citta_imu_packet) == 20, "citta_imu_packet must be exactly 20 bytes");

static K_MUTEX_DEFINE(s_imu_mutex);

static struct citta_imu_packet s_pkt = {
    .version = 1,
    .motion_state = 0,
    .temp_centi_c = 2500,
};

static bool s_notify_enabled = false;
static bool s_imu_initialized = false;
static bool s_hw_ready = false;
static uint32_t s_last_sample_ms = CITTA_IMU_SAMPLE_MS;
static uint16_t s_last_hw_steps = 0;
static bool s_steps_initialized = false;
static uint32_t s_total_steps = 0;
static uint16_t s_tap_count = 0;
static uint16_t s_stationary_sec = 0;
static uint8_t s_walk_hold_ticks = 0;

static int32_t s_mag_ring[CITTA_IMU_RING_LEN];
static uint8_t s_mag_idx = 0;
static uint8_t s_mag_count = 0;

static struct k_work_delayable s_imu_work;

/* Service UUID: 32403790-0000-1000-7450-BF445E5829A2 */
static struct bt_uuid_128 citta_imu_svc_uuid = BT_UUID_INIT_128(
    BT_UUID_128_ENCODE(0x32403790, 0x0000, 0x1000, 0x7450, 0xBF445E5829A2));

/* Data Char UUID: 32403791-0000-1000-7450-BF445E5829A2 */
static struct bt_uuid_128 citta_imu_data_uuid = BT_UUID_INIT_128(
    BT_UUID_128_ENCODE(0x32403791, 0x0000, 0x1000, 0x7450, 0xBF445E5829A2));

static void imu_ccc_changed(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);
    bool enabled = (value == BT_GATT_CCC_NOTIFY);
    s_notify_enabled = enabled;
    if (enabled && s_imu_initialized && !is_off) {
        k_work_reschedule(&s_imu_work, K_MSEC(50));
    }
}

static ssize_t imu_read_cb(struct bt_conn *conn,
                           const struct bt_gatt_attr *attr,
                           void *buf,
                           uint16_t len,
                           uint16_t offset)
{
    struct citta_imu_packet copy;
    k_mutex_lock(&s_imu_mutex, K_FOREVER);
    copy = s_pkt;
    k_mutex_unlock(&s_imu_mutex);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &copy, sizeof(copy));
}

/* Attr layout: [0]=Primary Service, [1]=Chrc Decl, [2]=Chrc Value, [3]=CCC */
static struct bt_gatt_attr citta_imu_attrs[] = {
    BT_GATT_PRIMARY_SERVICE(&citta_imu_svc_uuid),
    BT_GATT_CHARACTERISTIC(&citta_imu_data_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ,
                           imu_read_cb,
                           NULL,
                           NULL),
    BT_GATT_CCC(imu_ccc_changed, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
};

static struct bt_gatt_service citta_imu_service = BT_GATT_SERVICE(citta_imu_attrs);

static uint32_t isqrt_u32(uint32_t n)
{
    uint32_t res = 0;
    uint32_t bit = 1U << 30;
    while (bit > n) {
        bit >>= 2;
    }
    while (bit != 0) {
        if (n >= res + bit) {
            n -= res + bit;
            res = (res >> 1) + bit;
        } else {
            res >>= 1;
        }
        bit >>= 2;
    }
    return res;
}

static int imu_configure_hardware(void)
{
    if (device_is_ready(imu_en.port)) {
        (void) gpio_pin_configure_dt(&imu_en, GPIO_OUTPUT_ACTIVE);
        (void) gpio_pin_set_dt(&imu_en, 1);
        k_msleep(35);
    }

    if (!device_is_ready(imu_i2c.bus)) {
        LOG_WRN("LSM6DS3TR-C I2C bus not ready");
        return -ENODEV;
    }

    int err = 0;
    uint8_t reg = 0;

    /* Ensure BDU=1 and IF_INC=1 in CTRL3_C */
    if (i2c_reg_read_byte_dt(&imu_i2c, LSM6DS_REG_CTRL3_C, &reg) == 0) {
        reg |= BIT(6) | BIT(2);
        (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_CTRL3_C, reg);
    }

    /* Low-power mode for accelerometer (~24 uA at 26 Hz) */
    if (i2c_reg_read_byte_dt(&imu_i2c, LSM6DS_REG_CTRL6_C, &reg) == 0) {
        reg |= LSM6DS_CTRL6_XL_HM_OFF;
        (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_CTRL6_C, reg);
    }

    /* 26 Hz +-2g accelerometer, gyroscope powered down */
    err = i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_CTRL1_XL, LSM6DS_CTRL1_XL_26HZ_2G);
    if (err) {
        return err;
    }
    (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_CTRL2_G, 0x00);

    /* Read-modify-write CTRL10_C preserving TIMER_EN (bit 5) + enabling PEDO_EN (bit 4) & FUNC_EN (bit 2) */
    if (i2c_reg_read_byte_dt(&imu_i2c, LSM6DS_REG_CTRL10_C, &reg) == 0) {
        reg |= (LSM6DS_CTRL10_TIMER_EN | LSM6DS_CTRL10_PEDO_EN | LSM6DS_CTRL10_FUNC_EN);
        (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_CTRL10_C, reg);
    }

    /* Enable latched XYZ tap interrupts without enabling inactivity auto-sleep */
    if (i2c_reg_read_byte_dt(&imu_i2c, LSM6DS_REG_TAP_CFG, &reg) == 0) {
        reg &= (uint8_t) ~LSM6DS_TAP_CFG_INACT_MASK;
        reg |= (LSM6DS_TAP_CFG_INT_EN | LSM6DS_TAP_CFG_XYZ_EN | LSM6DS_TAP_CFG_LIR);
        (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_TAP_CFG, reg);
    }
    (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_TAP_THS_6D, 0x0C);
    (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_INT_DUR2, 0x06);
    if (i2c_reg_read_byte_dt(&imu_i2c, LSM6DS_REG_WAKE_UP_THS, &reg) == 0) {
        reg |= BIT(7); /* SINGLE_DOUBLE_TAP */
        (void) i2c_reg_write_byte_dt(&imu_i2c, LSM6DS_REG_WAKE_UP_THS, reg);
    }

    return 0;
}

static void imu_sample_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);

    /* Stop touching I2C immediately when System OFF shutdown begins */
    if (is_off) {
        return;
    }

    if (!s_hw_ready) {
        if (imu_configure_hardware() == 0) {
            s_hw_ready = true;
        } else {
            k_work_schedule(&s_imu_work, K_MSEC(5000));
            return;
        }
    }

    uint8_t temp_buf[2] = {0};
    uint8_t xl_buf[6] = {0};
    uint8_t step_buf[2] = {0};
    uint8_t tap_src = 0;

    int err_xl = i2c_burst_read_dt(&imu_i2c, LSM6DS_REG_OUTX_L_XL, xl_buf, sizeof(xl_buf));
    int err_t = i2c_burst_read_dt(&imu_i2c, LSM6DS_REG_OUT_TEMP_L, temp_buf, sizeof(temp_buf));
    int err_s = i2c_burst_read_dt(&imu_i2c, LSM6DS_REG_STEP_CNT_L, step_buf, sizeof(step_buf));
    (void) i2c_reg_read_byte_dt(&imu_i2c, LSM6DS_REG_TAP_SRC, &tap_src);

    if (err_xl == 0) {
        int16_t rx = (int16_t) sys_get_le16(&xl_buf[0]);
        int16_t ry = (int16_t) sys_get_le16(&xl_buf[2]);
        int16_t rz = (int16_t) sys_get_le16(&xl_buf[4]);

        /* +-2g sensitivity: 0.061 mg/LSB */
        int32_t ax_mg = ((int32_t) rx * 61) / 1000;
        int32_t ay_mg = ((int32_t) ry * 61) / 1000;
        int32_t az_mg = ((int32_t) rz * 61) / 1000;

        uint32_t mag_sq = (uint32_t) (ax_mg * ax_mg + ay_mg * ay_mg + az_mg * az_mg);
        int32_t mag_mg = (int32_t) isqrt_u32(mag_sq);

        s_mag_ring[s_mag_idx] = mag_mg;
        s_mag_idx = (uint8_t) ((s_mag_idx + 1) % CITTA_IMU_RING_LEN);
        if (s_mag_count < CITTA_IMU_RING_LEN) {
            s_mag_count++;
        }

        int32_t sum = 0;
        for (uint8_t i = 0; i < s_mag_count; i++) {
            sum += s_mag_ring[i];
        }
        int32_t mean = (s_mag_count > 0) ? (sum / (int32_t) s_mag_count) : 1000;
        uint32_t dev_sum = 0;
        for (uint8_t i = 0; i < s_mag_count; i++) {
            int32_t d = s_mag_ring[i] - mean;
            dev_sum += (uint32_t) (d < 0 ? -d : d);
        }
        uint16_t var_mg = (uint16_t) MIN(65535U, (s_mag_count > 0) ? (dev_sum / s_mag_count) : 0U);

        uint16_t step_delta = 0;
        if (err_s == 0) {
            uint16_t hw_steps = sys_get_le16(step_buf);
            if (!s_steps_initialized) {
                s_last_hw_steps = hw_steps;
                s_steps_initialized = true;
            } else {
                step_delta = (uint16_t) (hw_steps - s_last_hw_steps);
                s_last_hw_steps = hw_steps;
                s_total_steps += step_delta;
            }
        }

        if (tap_src & LSM6DS_TAP_SRC_IA) {
            s_tap_count++;
        }

        int16_t temp_cc = 2500;
        if (err_t == 0) {
            int16_t raw_t = (int16_t) sys_get_le16(temp_buf);
            /* LSM6DS3TR-C temperature: 256 LSB/degC, 0 = 25.00 C */
            temp_cc = (int16_t) (2500 + ((int32_t) raw_t * 100) / 256);
        } else {
            k_mutex_lock(&s_imu_mutex, K_FOREVER);
            temp_cc = (int16_t) sys_get_le16((const uint8_t *) &s_pkt.temp_centi_c);
            k_mutex_unlock(&s_imu_mutex);
        }

        uint16_t elapsed_sec = (uint16_t) MAX(1U, s_last_sample_ms / 1000U);
        if (var_mg < 18 && step_delta == 0) {
            uint32_t next_stat = (uint32_t) s_stationary_sec + elapsed_sec;
            s_stationary_sec = (uint16_t) MIN(65535U, next_stat);
        } else {
            s_stationary_sec = 0;
        }

        if (step_delta > 0) {
            s_walk_hold_ticks = 3; /* Hold walking state for 6s after last step */
        } else if (s_walk_hold_ticks > 0) {
            s_walk_hold_ticks--;
        }

        uint8_t mstate = 1; /* worn */
        if (is_charging) {
            mstate = 3;
        } else if (s_walk_hold_ticks > 0 || var_mg >= 140) {
            mstate = 2; /* walking */
        } else if (s_stationary_sec >= 20) {
            mstate = 0; /* on_desk */
        }

        struct citta_imu_packet next_pkt;
        next_pkt.version = 1;
        next_pkt.motion_state = mstate;
        sys_put_le32(s_total_steps, (uint8_t *) &next_pkt.step_count);
        sys_put_le16((uint16_t) (int16_t) CLAMP(ax_mg, -32768, 32767), (uint8_t *) &next_pkt.accel_mg_x);
        sys_put_le16((uint16_t) (int16_t) CLAMP(ay_mg, -32768, 32767), (uint8_t *) &next_pkt.accel_mg_y);
        sys_put_le16((uint16_t) (int16_t) CLAMP(az_mg, -32768, 32767), (uint8_t *) &next_pkt.accel_mg_z);
        sys_put_le16(var_mg, (uint8_t *) &next_pkt.motion_variance_mg);
        sys_put_le16((uint16_t) temp_cc, (uint8_t *) &next_pkt.temp_centi_c);
        sys_put_le16(s_tap_count, (uint8_t *) &next_pkt.tap_count);
        sys_put_le16(s_stationary_sec, (uint8_t *) &next_pkt.stationary_sec);

        k_mutex_lock(&s_imu_mutex, K_FOREVER);
        s_pkt = next_pkt;
        k_mutex_unlock(&s_imu_mutex);

        if (s_notify_enabled && is_connected && !is_off) {
            /* Pass attrs[2] (characteristic value attribute) directly */
            (void) bt_gatt_notify(NULL, &citta_imu_service.attrs[2], &next_pkt, sizeof(next_pkt));
        }
    }

    if (!is_off) {
        uint32_t next_ms = (s_notify_enabled && is_connected) ? CITTA_IMU_SAMPLE_MS : CITTA_IMU_IDLE_SAMPLE_MS;
        s_last_sample_ms = next_ms;
        k_work_schedule(&s_imu_work, K_MSEC(next_ms));
    }
}

int citta_imu_init_and_register(void)
{
    int err = bt_gatt_service_register(&citta_imu_service);
    if (err) {
        LOG_ERR("Failed to register Citta IMU GATT service (err %d)", err);
        return err;
    }

    if (imu_configure_hardware() == 0) {
        s_hw_ready = true;
        printk("citta_imu: LSM6DS3TR-C active (26Hz LP, pedometer, temp, latched tap)\n");
    } else {
        printk("citta_imu: deferred init pending I2C readiness\n");
    }

    k_work_init_delayable(&s_imu_work, imu_sample_work_handler);
    s_imu_initialized = true;
    s_last_sample_ms = CITTA_IMU_SAMPLE_MS;
    k_work_schedule(&s_imu_work, K_MSEC(500));
    return 0;
}
