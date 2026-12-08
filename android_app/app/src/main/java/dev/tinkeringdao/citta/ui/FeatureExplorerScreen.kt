package dev.tinkeringdao.citta.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.theme.LocalCittaPalette

private data class ExplorerCapability(
    val id: String,
    val title: String,
    val subtitle: String,
    val defaultSample: String,
)

private val CAPABILITIES = listOf(
    ExplorerCapability(
        id = "wake_command",
        title = "Voice wake commands",
        subtitle = "Say \"Hey Citta\" to create a grounded todo",
        defaultSample = "Hey Citta, remind me to renew the passport next Tuesday",
    ),
    ExplorerCapability(
        id = "action_items",
        title = "Todos and waiting on",
        subtitle = "Separate your commitments from others'",
        defaultSample = "Remind me to send the invoice before Friday. Sam promised to send the final CAD drawing.",
    ),
    ExplorerCapability(
        id = "ask_recall",
        title = "Hybrid memory search",
        subtitle = "Keyword, German fold, and multilingual vectors",
        defaultSample = "passport renewal",
    ),
    ExplorerCapability(
        id = "ble_custody",
        title = "Omi BLE and SD custody",
        subtitle = "Zero-loss capture when away from your phone",
        defaultSample = "",
    ),
    ExplorerCapability(
        id = "voiceprint_id",
        title = "Voiceprint speaker ID",
        subtitle = "Isolate your voice and suppress background media",
        defaultSample = "",
    ),
    ExplorerCapability(
        id = "models_memory",
        title = "Modular models and storage",
        subtitle = "SQLite default, optional Hindsight, Qdrant, MCP",
        defaultSample = "",
    ),
)

@Composable
fun FeatureExplorerTab(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current
    var sampleDraft by remember(state.activeExplorerFeature) {
        mutableStateOf(state.explorerSampleInput)
    }

    Column(verticalArrangement = Arrangement.spacedBy(22.dp)) {
        CittaSection(
            title = "Capabilities",
            trailing = {
                Text("Sandbox only", color = palette.inkMuted, fontSize = 12.sp)
            },
        ) {
            CAPABILITIES.forEachIndexed { idx, cap ->
                if (idx > 0) CittaHairline()
                val active = state.activeExplorerFeature == cap.id
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(if (active) palette.surfaceSubtle else palette.surface)
                        .clickable {
                            sampleDraft = cap.defaultSample
                            vm.runExplorerFeature(cap.id, cap.defaultSample)
                        }
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Column(modifier = Modifier.weight(1f).padding(end = 8.dp)) {
                        Text(
                            text = cap.title,
                            color = palette.inkPrimary,
                            fontSize = 14.sp,
                            fontWeight = if (active) FontWeight.SemiBold else FontWeight.Medium,
                        )
                        Spacer(Modifier.height(2.dp))
                        Text(
                            text = cap.subtitle,
                            color = palette.inkMuted,
                            fontSize = 12.sp,
                        )
                    }
                    Icon(
                        imageVector = Icons.Outlined.ChevronRight,
                        contentDescription = null,
                        tint = if (active) palette.inkPrimary else palette.inkMuted,
                        modifier = Modifier.size(18.dp),
                    )
                }
            }
        }

        val supportsTextInput = state.activeExplorerFeature in setOf("wake_command", "action_items", "ask_recall")
        if (supportsTextInput) {
            CittaSection(title = "Try a phrase") {
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    CittaFlatInput(
                        label = "Input",
                        value = sampleDraft,
                        onValueChange = { sampleDraft = it },
                        singleLine = false,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        CittaPrimaryButton(
                            text = "Test in sandbox",
                            onClick = { vm.runExplorerFeature(state.activeExplorerFeature, sampleDraft) },
                            modifier = Modifier.weight(1f),
                        )
                        if (state.activeExplorerFeature == "wake_command") {
                            CittaSecondaryButton(
                                text = "German sample",
                                onClick = {
                                    val de = "Erinnere mich daran, am Montag die Steuerbelege hochzuladen"
                                    sampleDraft = de
                                    vm.runExplorerFeature("wake_command", de)
                                },
                            )
                        }
                    }
                }
            }
        }

        state.explorerResult?.let { res ->
            CittaSection(
                title = res.title,
                trailing = {
                    Text(
                        text = if (res.isLiveNode) "Live node" else "Offline preview",
                        color = palette.inkMuted,
                        fontSize = 12.sp,
                    )
                },
            ) {
                Column(modifier = Modifier.padding(14.dp)) {
                    Text(
                        text = res.summary,
                        color = palette.inkPrimary,
                        fontSize = 14.sp,
                        lineHeight = 20.sp,
                    )
                }
                res.details.forEach { line ->
                    CittaHairline()
                    Text(
                        text = line,
                        color = palette.inkSecondary,
                        fontSize = 13.sp,
                        lineHeight = 19.sp,
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                    )
                }
            }
        }
    }
}
