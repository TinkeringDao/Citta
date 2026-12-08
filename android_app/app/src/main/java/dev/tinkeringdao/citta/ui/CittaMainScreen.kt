package dev.tinkeringdao.citta.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.brand.CittaTopBar
import dev.tinkeringdao.citta.theme.LocalCittaPalette

@Composable
fun CittaMainScreen(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current

    Scaffold(
        containerColor = palette.canvas,
        topBar = {
            Column(modifier = Modifier.background(palette.canvas).statusBarsPadding()) {
                CittaTopBar(
                    statusLabel = state.statusLabel,
                    isConnected = state.isConnected,
                    isCharging = state.pendantCharging,
                    batteryPercent = state.pendantBattery,
                    onRefreshClick = { vm.refreshAll() },
                    onCycleThemeClick = { vm.cycleTheme() },
                )
                HorizontalDivider(thickness = 1.dp, color = palette.border)
            }
        },
        bottomBar = {
            Column(modifier = Modifier.background(palette.canvas).navigationBarsPadding()) {
                HorizontalDivider(thickness = 1.dp, color = palette.border)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    MainTab.entries.forEach { tab ->
                        val active = tab == state.activeTab
                        Surface(
                            shape = RoundedCornerShape(8.dp),
                            color = if (active) palette.surfaceRaised else palette.canvas,
                            border = BorderStroke(1.dp, if (active) palette.accent else palette.border),
                            modifier = Modifier
                                .weight(1f)
                                .clickable { vm.selectTab(tab) },
                        ) {
                            Text(
                                text = tab.label,
                                color = if (active) palette.inkPrimary else palette.inkMuted,
                                fontSize = 11.sp,
                                fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                                modifier = Modifier.padding(vertical = 9.dp, horizontal = 4.dp),
                                maxLines = 1,
                            )
                        }
                    }
                }
            }
        },
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            state.bannerMessage?.let { msg ->
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = palette.surfaceRaised,
                    border = BorderStroke(1.dp, palette.accent),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(msg, color = palette.inkPrimary, fontSize = 12.sp, modifier = Modifier.padding(12.dp))
                }
            }

            when (state.activeTab) {
                MainTab.MIND -> MindTab(state, vm)
                MainTab.TASKS -> TasksTab(state, vm)
                MainTab.EXPLORE -> FeatureExplorerTab(state, vm)
                MainTab.MODELS -> ModelsAndMemoryTab(state, vm)
                MainTab.NODE -> NodeSettingsTab(state, vm)
            }
        }
    }
}

@Composable
private fun MindTab(state: CittaUiState, vm: CittaViewModel) {
    val palette = LocalCittaPalette.current
    var query by remember { mutableStateOf(state.askQuery) }

    // Capture Source Control Bar (Omi CV1 BLE <-> Phone Mic)
    OmarchyCard(
        title = "Ambient Capture",
        subtitle = "Source: ${state.captureSource.label} · ${if (state.isCapturing) "ACTIVE" else "STANDBY"}",
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            CaptureSourceMode.entries.forEach { mode ->
                val selected = state.captureSource == mode
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = if (selected) palette.surfaceRaised else palette.canvas,
                    border = BorderStroke(1.dp, if (selected) palette.beacon else palette.border),
                    modifier = Modifier.weight(1f).clickable { vm.setCaptureSource(mode) },
                ) {
                    Text(
                        text = mode.label,
                        color = palette.inkPrimary,
                        fontSize = 12.sp,
                        fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                        modifier = Modifier.padding(10.dp),
                    )
                }
            }
        }
        Spacer(Modifier.height(10.dp))
        Button(
            onClick = { vm.toggleCapture() },
            colors = ButtonDefaults.buttonColors(
                containerColor = if (state.isCapturing) palette.danger else palette.accent,
            ),
            shape = RoundedCornerShape(8.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(
                text = if (state.isCapturing) "Stop ${state.captureSource.label} Capture" else "Start ${state.captureSource.label} Capture",
                fontWeight = FontWeight.SemiBold,
            )
        }
    }

    // Ask Citta Hybrid Recall
    OmarchyCard(
        title = "Ask Citta",
        subtitle = "Embedded SQLite · FTS5 + multilingual sqlite-vec",
    ) {
        CittaTextField("Ask anything you heard or noted", query, { query = it }, "e.g., What did the doctor say?")
        Spacer(Modifier.height(8.dp))
        Button(
            onClick = { vm.askCitta(query) },
            colors = ButtonDefaults.buttonColors(containerColor = palette.accent),
            shape = RoundedCornerShape(8.dp),
        ) {
            Text("Search Memory", fontWeight = FontWeight.SemiBold)
        }
        if (state.askAnswer.isNotBlank()) {
            Spacer(Modifier.height(10.dp))
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = palette.canvas,
                border = BorderStroke(1.dp, palette.border),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(state.askAnswer, color = palette.inkPrimary, fontSize = 13.sp, lineHeight = 19.sp, modifier = Modifier.padding(12.dp))
            }
        }
    }

    // Recent Memories
    OmarchyCard(title = "Recent Memories (${state.memories.size})") {
        if (state.memories.isEmpty()) {
            Text(
                text = "No memories captured yet. Start Phone Mic or Omi BLE capture, or tap the Explore tab to test wake commands and recall.",
                color = palette.inkMuted,
                fontSize = 12.sp,
            )
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                state.memories.take(12).forEach { m ->
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = palette.canvas,
                        border = BorderStroke(1.dp, palette.border),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(modifier = Modifier.padding(10.dp)) {
                            Text(m.content, color = palette.inkPrimary, fontSize = 13.sp)
                            Text(
                                text = "${m.category} · ${m.speaker}",
                                color = palette.inkMuted,
                                fontSize = 10.sp,
                                fontFamily = FontFamily.Monospace,
                                modifier = Modifier.padding(top = 4.dp),
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun TasksTab(state: CittaUiState, vm: CittaViewModel) {
    val palette = LocalCittaPalette.current
    OmarchyCard(title = "Action Items (${state.todos.count { it.status == "open" }} open)") {
        if (state.todos.isEmpty()) {
            Text(
                text = "Say \"Hey Citta, remind me to...\" or test it in the Explore sandbox to see grounded Todo extraction.",
                color = palette.inkMuted,
                fontSize = 12.sp,
            )
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                state.todos.forEach { td ->
                    val done = td.status == "done"
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = palette.canvas,
                        border = BorderStroke(1.dp, if (done) palette.border else palette.borderStrong),
                        modifier = Modifier.fillMaxWidth().clickable { vm.toggleTodoDone(td) },
                    ) {
                        Column(modifier = Modifier.padding(11.dp)) {
                            Text(
                                text = (if (done) "✓ " else "○ ") + td.title,
                                color = if (done) palette.inkMuted else palette.inkPrimary,
                                fontSize = 13.sp,
                                textDecoration = if (done) TextDecoration.LineThrough else TextDecoration.None,
                            )
                            if (td.source_quote.isNotBlank()) {
                                Text(
                                    text = "\"${td.source_quote}\"",
                                    color = palette.inkMuted,
                                    fontSize = 11.sp,
                                    modifier = Modifier.padding(top = 4.dp),
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    OmarchyCard(title = "Waiting On Others (${state.waitingOn.size})") {
        if (state.waitingOn.isEmpty()) {
            Text("Nothing currently tracked from other speakers.", color = palette.inkMuted, fontSize = 12.sp)
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                state.waitingOn.forEach { wo ->
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = palette.canvas,
                        border = BorderStroke(1.dp, palette.border),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(modifier = Modifier.padding(10.dp)) {
                            Text(wo.person, color = palette.beacon, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                            Text(wo.item, color = palette.inkPrimary, fontSize = 13.sp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ModelsAndMemoryTab(state: CittaUiState, vm: CittaViewModel) {
    val palette = LocalCittaPalette.current
    OmarchyCard(
        title = "Hardware Presets",
        subtitle = "App-driven model selection · zero image bloat",
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            state.presets.forEach { preset ->
                val active = state.selectedPresetId == preset.id
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = if (active) palette.surfaceRaised else palette.canvas,
                    border = BorderStroke(1.dp, if (active) palette.accent else palette.border),
                    modifier = Modifier.fillMaxWidth().clickable { vm.selectPreset(preset.id) },
                ) {
                    Column(modifier = Modifier.padding(11.dp)) {
                        Text(preset.name, color = palette.inkPrimary, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                        Text(preset.tagline, color = palette.inkSecondary, fontSize = 11.sp)
                    }
                }
            }
        }
    }

    OmarchyCard(
        title = "Curated Model Catalog",
        subtitle = "SHA-256 verified downloads to /data/models",
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            state.catalogModels.forEach { m ->
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = palette.canvas,
                    border = BorderStroke(1.dp, palette.border),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Row(
                        modifier = Modifier.padding(11.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                            Text(m.name, color = palette.inkPrimary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                            Text("${m.stage.uppercase()} · ${m.size_mb} MB · ${m.license}", color = palette.inkMuted, fontSize = 10.sp, fontFamily = FontFamily.Monospace)
                            Text(m.description, color = palette.inkSecondary, fontSize = 11.sp, modifier = Modifier.padding(top = 2.dp))
                        }
                        OutlinedButton(
                            onClick = { vm.triggerModelDownload(m.id) },
                            border = BorderStroke(1.dp, if (m.installed) palette.success else palette.accent),
                            shape = RoundedCornerShape(6.dp),
                        ) {
                            Text(
                                text = if (m.installed) "Installed" else "Install",
                                color = if (m.installed) palette.success else palette.inkPrimary,
                                fontSize = 11.sp,
                            )
                        }
                    }
                }
            }
        }
    }

    OmarchyCard(
        title = "Pluggable Memory Backends",
        subtitle = "Embedded SQLite + sqlite-vec default · /mcp server active",
    ) {
        BackendToggleRow(
            title = "Hindsight Sidecar",
            subtitle = "Temporal knowledge-graph consolidation (--profile hindsight)",
            checked = state.hindsightEnabled,
            onCheckedChange = {
                vm.updateMemoryBackends(it, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
            },
        )
        BackendToggleRow(
            title = "Qdrant Vector Store",
            subtitle = "External Qdrant collection sync",
            checked = state.qdrantEnabled,
            onCheckedChange = {
                vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, it, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
            },
        )
        BackendToggleRow(
            title = "Signed HMAC-SHA256 Webhook",
            subtitle = "Push events to custom memory repository or n8n",
            checked = state.webhookEnabled,
            onCheckedChange = {
                vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, it, state.webhookUrl)
            },
        )
        Spacer(Modifier.height(8.dp))
        Button(
            onClick = { vm.saveSettingsToNode() },
            colors = ButtonDefaults.buttonColors(containerColor = palette.accent),
            shape = RoundedCornerShape(8.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("Apply Model & Memory Config to Node", fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
private fun NodeSettingsTab(state: CittaUiState, vm: CittaViewModel) {
    val palette = LocalCittaPalette.current
    OmarchyCard(
        title = "Omarchy Themes",
        subtitle = "1dp minimal borders · instant reskin",
    ) {
        ThemePickerGrid(selectedId = state.themeId, onSelect = { vm.selectTheme(it) })
    }

    OmarchyCard(
        title = "Node Connection & Security",
        subtitle = "Zero-account QR Pairing · Keystore AES-256-GCM Bearer Token",
    ) {
        Text("Active Endpoint: ${state.activeEndpoint.ifBlank { "Not paired" }}", color = palette.inkSecondary, fontSize = 12.sp, fontFamily = FontFamily.Monospace)
        Text("LAN: ${state.lanUrl.ifBlank { "—" }}  |  Tailscale: ${state.tailscaleUrl.ifBlank { "—" }}", color = palette.inkMuted, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
        Spacer(Modifier.height(10.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            OutlinedButton(
                onClick = { vm.reopenSetupWizard() },
                border = BorderStroke(1.dp, palette.borderStrong),
                shape = RoundedCornerShape(8.dp),
                modifier = Modifier.weight(1f),
            ) {
                Text("Setup Wizard", color = palette.inkPrimary, fontSize = 12.sp)
            }
            OutlinedButton(
                onClick = { vm.exportMarkdownPreview() },
                border = BorderStroke(1.dp, palette.beacon),
                shape = RoundedCornerShape(8.dp),
                modifier = Modifier.weight(1f),
            ) {
                Text("Export MD", color = palette.inkPrimary, fontSize = 12.sp)
            }
        }
        if (state.isPaired) {
            Spacer(Modifier.height(8.dp))
            OutlinedButton(
                onClick = { vm.unpairNode() },
                border = BorderStroke(1.dp, palette.danger),
                shape = RoundedCornerShape(8.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Unpair Device & Wipe Local Token", color = palette.danger, fontSize = 12.sp)
            }
        }
        state.lastExportPreview?.let { preview ->
            Spacer(Modifier.height(10.dp))
            Surface(
                shape = RoundedCornerShape(6.dp),
                color = palette.canvas,
                border = BorderStroke(1.dp, palette.border),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(
                    text = preview.take(600),
                    color = palette.inkSecondary,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    modifier = Modifier.padding(10.dp),
                )
            }
        }
    }

    OmarchyCard(title = "Open Source & Attribution") {
        Text(
            text = "Citta v1.0 · Apache License 2.0\n" +
                "Clean-room BLE & SD custody interoperability for Based Hardware / Omi CV1 wearables. " +
                "Powered by open weights (NVIDIA Parakeet, AI4Bharat IndicConformer & IndicTrans2, Google Gemma, Qwen, multilingual-e5-small, sherpa-onnx, llama.cpp, sqlite-vec).",
            color = palette.inkMuted,
            fontSize = 11.sp,
            lineHeight = 16.sp,
        )
    }
}
