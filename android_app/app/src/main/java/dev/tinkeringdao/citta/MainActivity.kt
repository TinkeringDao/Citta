package dev.tinkeringdao.citta

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.tinkeringdao.citta.data.TailscaleMagicDns
import dev.tinkeringdao.citta.theme.CittaTheme
import dev.tinkeringdao.citta.ui.CittaMainScreen
import dev.tinkeringdao.citta.ui.CittaViewModel
import dev.tinkeringdao.citta.ui.OnboardingWizard

class MainActivity : ComponentActivity() {
    private val viewModel: CittaViewModel by viewModels()

    private val blePermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { grants ->
        val scanOk = grants[Manifest.permission.BLUETOOTH_SCAN] == true ||
            hasPermission(Manifest.permission.BLUETOOTH_SCAN)
        val connectOk = grants[Manifest.permission.BLUETOOTH_CONNECT] == true ||
            hasPermission(Manifest.permission.BLUETOOTH_CONNECT)
        if (scanOk && connectOk) {
            viewModel.startOmiRelay()
        } else {
            viewModel.onBlePermissionsDenied()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        TailscaleMagicDns.bindContext(applicationContext)
        enableEdgeToEdge()
        handleDeepLink(intent)

        setContent {
            val state by viewModel.state.collectAsStateWithLifecycle()
            CittaTheme(themeId = state.themeId) {
                if (state.showOnboarding) {
                    OnboardingWizard(
                        state = state,
                        vm = viewModel,
                        onToggleOmiClick = { handleToggleOmiClick() },
                    )
                } else {
                    CittaMainScreen(
                        state = state,
                        vm = viewModel,
                        onToggleOmiClick = { handleToggleOmiClick() },
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleDeepLink(intent)
    }

    private fun handleToggleOmiClick() {
        val current = viewModel.state.value
        if (current.omiConnected || current.omiRelayRunning) {
            viewModel.pauseOmiRelay()
            return
        }
        val missing = buildList {
            if (!hasPermission(Manifest.permission.BLUETOOTH_SCAN)) {
                add(Manifest.permission.BLUETOOTH_SCAN)
            }
            if (!hasPermission(Manifest.permission.BLUETOOTH_CONNECT)) {
                add(Manifest.permission.BLUETOOTH_CONNECT)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                !hasPermission(Manifest.permission.POST_NOTIFICATIONS)
            ) {
                add(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
        if (missing.isEmpty()) {
            viewModel.startOmiRelay()
        } else {
            blePermissionLauncher.launch(missing.toTypedArray())
        }
    }

    private fun hasPermission(permission: String): Boolean =
        ContextCompat.checkSelfPermission(this, permission) == PackageManager.PERMISSION_GRANTED

    private fun handleDeepLink(intent: Intent?) {
        val data = intent?.dataString ?: return
        if (data.startsWith("citta://pair")) {
            viewModel.handleIncomingPairingUri(data)
        }
    }
}
