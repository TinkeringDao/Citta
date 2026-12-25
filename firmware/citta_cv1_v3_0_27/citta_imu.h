#ifndef CITTA_IMU_H_
#define CITTA_IMU_H_

/**
 * Initialize ST LSM6DS3TR-C 6-axis IMU motion/pedometer/temp/tap telemetry
 * and register GATT service 32403790-0000-1000-7450-BF445E5829A2 (normal mode only).
 */
int citta_imu_init_and_register(void);

#endif /* CITTA_IMU_H_ */
