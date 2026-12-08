package dev.tinkeringdao.citta.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.theme.LocalCittaPalette

private data class ExplorerTile(
    val id: String,
    val title: String,
    val tag: String,
    val defaultSample: String,
)

private val EXPLORER_TILES = listOf(
    ExplorerTile(
        id = "wake_command",
        title = "Voice Wake Commands",
        tag = "Hey Citta → Todo",
        defaultSample = "Hey Citta, remind me to renew the passport next Tuesday",
    ),
    ExplorerTile(
        id = "action_items",
        title = "Todos vs Waiting-On",
        tag = "Grounded Extraction",
        defaultSample = "Remind me to send the invoice before Friday. Sam promised to send the final CAD drawing.",
    ),
    ExplorerTile(
        id = "ask_recall",
        title = "Ask Citta Recall",
        tag = "4-Way Hybrid RRF",
        defaultSample = "passport renewal",
    ),
    ExplorerTile(
        id = "ble_custody",
        title = "Omi BLE & SD Custody",
        tag = "Zero-Loss 3-Tier",
        defaultSample = "",
    ),
    ExplorerTile(
        id = "phone_mic",
        title = "Phone-Mic Capture",
        tag = "No Hardware Needed",
        defaultSample = "",
    ),
    ExplorerTile(
        id = "models_memory",
        title = "Models & Memory Stack",
        tag = "Modular Self-Host",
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

    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        OmarchyCard(
            title = "Interactive Feature Explorer",
            subtitle = "Tap any function to see what it does · 100% isolated sandbox (0 DB writes)",
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                EXPLORER_TILES.chunked(2).forEach { pair ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        pair.forEach { tile ->
                            val active = state.activeExplorerFeature == tile.id
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = if (active) palette.surfaceRaised else palette.canvas,
                                border = BorderStroke(1.dp, if (active) palette.accent else palette.border),
                                modifier = Modifier
                                    .weight(1f)
                                    .clickable {
                                        sampleDraft = tile.defaultSample
                                        vm.runExplorerFeature(tile.id, tile.defaultSample)
                                    },
                            ) {
                                Column(modifier = Modifier.padding(11.dp)) {
                                    Text(
                                        text = tile.title,
                                        color = palette.inkPrimary,
                                        fontSize = 13.sp,
                                        fontWeight = FontWeight.SemiBold,
                                    )
                                    Spacer(Modifier.height(3.dp))
                                    Text(
                                        text = tile.tag,
                                        color = if (active) palette.accent else palette.inkMuted,
                                        fontSize = 10.sp,
                                        fontFamily = FontFamily.Monospace,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }

        val supportsTextInput = state.activeExplorerFeature in setOf("wake_command", "action_items", "ask_recall")
        if (supportsTextInput) {
            OmarchyCard(title = "Try Your Own Phrase") {
                CittaTextField(
                    label = "Sample spoken phrase or recall query",
                    value = sampleDraft,
                    onValueChange = { sampleDraft = it },
                )
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = { vm.runExplorerFeature(state.activeExplorerFeature, sampleDraft) },
                        colors = ButtonDefaults.buttonColors(containerColor = palette.accent),
                        shape = RoundedCornerShape(8.dp),
                    ) {
                        Text("Run Sandbox Test", fontWeight = FontWeight.SemiBold)
                    }
                    if (state.activeExplorerFeature == "wake_command") {
                        Surface(
                            shape = RoundedCornerShape(8.dp),
                            color = palette.surfaceRaised,
                            border = BorderStroke(1.dp, palette.border),
                            modifier = Modifier.clickable {
                                val de = "Erinnere mich daran, am Montag die Steuerbelege hochzuladen"
                                sampleDraft = de
                                vm.runExplorerFeature("wake_command", de)
                            },
                        ) {
                            Text(
                                text = "Try German",
                                color = palette.inkSecondary,
                                fontSize = 12.sp,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 10.dp),
                            )
                        }
                    }
                }
            }
        }

        state.explorerResult?.let { res ->
            OmarchyCard(
                title = res.title,
                subtitle = if (res.isLiveNode) "LIVE NODE SANDBOX · ZERO DB WRITES" else "LOCAL PREVIEW · ZERO DB WRITES",
            ) {
                Text(
                    text = res.summary,
                    color = palette.inkPrimary,
                    fontSize = 13.sp,
                    lineHeight = 19.sp,
                )
                Spacer(Modifier.height(10.dp))
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    res.details.forEach { line ->
                        Surface(
                            shape = RoundedCornerShape(6.dp),
                            color = palette.canvas,
                            border = BorderStroke(1.dp, palette.border),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(
                                text = line,
                                color = palette.inkSecondary,
                                fontSize = 12.sp,
                                fontFamily = FontFamily.Monospace,
                                modifier = Modifier.padding(10.dp),
                            )
                        }
                    }
                }
            }
        }
    }
}
