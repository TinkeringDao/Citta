package dev.tinkeringdao.citta.ble

import android.companion.AssociationInfo
import android.companion.CompanionDeviceService
import android.content.Intent
import android.os.Build

/**
 * Android CompanionDeviceService binding for Based Hardware Omi CV1.
 *
 * The OS wakes this service when a companion-associated pendant enters BLE advertising range,
 * allowing [OmiRelayService] to resume capture and SD ring catch-up reliably under Doze.
 */
class OmiCompanionService : CompanionDeviceService() {

    override fun onDeviceAppeared(associationInfo: AssociationInfo) {
        val mac = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            associationInfo.deviceMacAddress?.toString()?.uppercase()
        } else {
            null
        }
        startRelay(mac)
    }

    @Deprecated("Deprecated in API 33")
    override fun onDeviceAppeared(address: String) {
        startRelay(address.uppercase())
    }

    override fun onDeviceDisappeared(associationInfo: AssociationInfo) {
        // OmiRelayService manages reconnect backoff and local SQLite custody flushing
    }

    private fun startRelay(mac: String?) {
        val intent = Intent(this, OmiRelayService::class.java).apply {
            action = OmiRelayService.ACTION_START_RELAY
            if (!mac.isNullOrBlank()) {
                putExtra(OmiRelayService.EXTRA_DEVICE_MAC, mac)
            }
        }
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
        }
    }
}
