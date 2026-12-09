package dev.tinkeringdao.citta.ble

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import dev.tinkeringdao.citta.data.SecurePrefs

/**
 * Resumes [OmiRelayService] after device reboot or app update whenever the user has
 * enabled Omi CV1 BLE capture.
 */
class BootAndUpdateReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val action = intent?.action ?: return
        if (action != Intent.ACTION_BOOT_COMPLETED && action != Intent.ACTION_MY_PACKAGE_REPLACED) {
            return
        }
        val prefs = SecurePrefs(context.applicationContext)
        if (!prefs.isBleRelayEnabled()) return

        val pairedMac = prefs.pairedOmiMac()
        val svcIntent = Intent(context.applicationContext, OmiRelayService::class.java).apply {
            this.action = OmiRelayService.ACTION_START_RELAY
            if (pairedMac.isNotBlank()) {
                putExtra(OmiRelayService.EXTRA_DEVICE_MAC, pairedMac)
            }
        }
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.applicationContext.startForegroundService(svcIntent)
            } else {
                context.applicationContext.startService(svcIntent)
            }
            Log.i("CittaBootReceiver", "Resumed OmiRelayService on $action")
        }.onFailure { err ->
            Log.w("CittaBootReceiver", "Deferred FGS start on $action: ${err.message}")
        }
    }
}
