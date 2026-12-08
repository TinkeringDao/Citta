package dev.tinkeringdao.citta

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.tinkeringdao.citta.theme.CittaTheme
import dev.tinkeringdao.citta.ui.CittaMainScreen
import dev.tinkeringdao.citta.ui.CittaViewModel
import dev.tinkeringdao.citta.ui.OnboardingWizard

class MainActivity : ComponentActivity() {
    private val viewModel: CittaViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        handleDeepLink(intent)

        setContent {
            val state by viewModel.state.collectAsStateWithLifecycle()
            CittaTheme(themeId = state.themeId) {
                if (state.showOnboarding) {
                    OnboardingWizard(state = state, vm = viewModel)
                } else {
                    CittaMainScreen(state = state, vm = viewModel)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleDeepLink(intent)
    }

    private fun handleDeepLink(intent: Intent?) {
        val data = intent?.dataString ?: return
        if (data.startsWith("citta://pair")) {
            viewModel.handleIncomingPairingUri(data)
        }
    }
}
