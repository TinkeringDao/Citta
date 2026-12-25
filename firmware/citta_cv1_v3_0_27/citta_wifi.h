#ifndef CITTA_WIFI_H_
#define CITTA_WIFI_H_

/**
 * Initialize power-gated Nordic nRF7002 Wi-Fi 6 GATT control/status service
 * (19B10050-E8F2-537E-4F6C-D104768A1214). Keeps radio powered off (0 uA) at boot.
 */
int citta_wifi_init_and_register(void);

/**
 * Immediately power down nRF7002 (IOVDD=0, BUCKEN=0, QSPI uninit) before System OFF.
 * Safe to call even if Wi-Fi is already idle or was never started.
 */
void citta_wifi_power_down(void);

#endif /* CITTA_WIFI_H_ */
