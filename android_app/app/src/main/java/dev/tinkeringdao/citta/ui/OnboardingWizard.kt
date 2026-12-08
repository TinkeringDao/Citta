package dev.tinkeringdao.citta.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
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
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.brand.CittaBrandMark
import dev.tinkeringdao.citta.theme.CittaPalettes
import dev.tinkeringdao.citta.theme.LocalCittaPalette

@Composable
fun OnboardingWizard(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current
    val steps = listOf("Pair", "Identity", "Models", "Memory", "Theme")

    var lanInput by remember(state.lanUrl) { mutableStateOf(state.lanUrl) }
    var tsInput by remember(state.tailscaleUrl) { mutableStateOf(state.tailscaleUrl) }
    var codeInput by remember { mutableStateOf("") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(palette.canvas)
            .statusBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        // Brand Hero
        Row(verticalAlignment = Alignment.CenterVertically) {
            CittaBrandMark(size = 46.dp, animate = true)
            Spacer(modifier = Modifier.width(12.dp))
            Column {
                Text(
                    text = "citta",
                    color = palette.inkPrimary,
                    fontSize = 28.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = (-0.6).sp,
                )
                Text(
                    text = "never forget your mind · self-hosted setup",
                    color = palette.inkMuted,
                    fontSize = 12.sp,
                )
            }
        }

        // Minimal 1dp Step Strip
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            steps.forEachIndexed { idx, label ->
                val active = idx == state.onboardingStep
                val done = idx < state.onboardingStep
                Surface(
                    shape = RoundedCornerShape(6.dp),
                    color = if (active) palette.surfaceRaised else palette.surface,
                    border = BorderStroke(1.dp, if (active || done) palette.accent else palette.border),
                    modifier = Modifier
                        .weight(1f)
                        .clickable { vm.setOnboardingStep(idx) },
                ) {
                    Text(
                        text = "${idx + 1}. $label",
                        color = if (active) palette.inkPrimary else palette.inkMuted,
                        fontSize = 10.sp,
                        fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                        modifier = Modifier.padding(horizontal = 4.dp, vertical = 7.dp),
                    )
                }
            }
        }

        state.bannerMessage?.let { msg ->
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = palette.surfaceRaised,
                border = BorderStroke(1.dp, palette.accent),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text(
                    text = msg,
                    color = palette.inkPrimary,
                    fontSize = 12.sp,
                    modifier = Modifier.padding(12.dp),
                )
            }
        }

        when (state.onboardingStep) {
            0 -> {
                OmarchyCard(title = "Pair Your Self-Hosted Citta Node") {
                    Text(
                        text = "Run `docker compose up -d` on your server, then paste the `citta://pair?...` QR link from container logs or enter your LAN / Tailscale HTTPS address and one-time pairing code.",
                        color = palette.inkSecondary,
                        fontSize = 13.sp,
                        lineHeight = 19.sp,
                    )
                    Spacer(Modifier.height(10.dp))
                    CittaTextField("Pairing URI or 1-Time Code", codeInput, { codeInput = it }, "citta://pair?v=1&code=...")
                    Spacer(Modifier.height(8.dp))
                    CittaTextField("LAN URL (optional)", lanInput, { lanInput = it }, "http://citta.local:8000")
                    Spacer(Modifier.height(8.dp))
                    CittaTextField("Tailscale Serve HTTPS URL (recommended)", tsInput, { tsInput = it }, "https://citta.tailnet.ts.net")
                    Spacer(Modifier.height(12.dp))
                    Button(
                        onClick = { vm.pairNode(lanInput, tsInput, codeInput) },
                        enabled = !state.isBusy,
                        colors = ButtonDefaults.buttonColors(containerColor = palette.accent),
                        shape = RoundedCornerShape(8.dp),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(if (state.isBusy) "Pairing..." else "Pair Device Securely", fontWeight = FontWeight.SemiBold)
                    }
                    Spacer(Modifier.height(8.dp))
                    OutlinedButton(
                        onClick = { vm.enterOfflineExplorerMode() },
                        border = BorderStroke(1.dp, palette.borderStrong),
                        shape = RoundedCornerShape(8.dp),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("Explore Interactive Walkthrough Offline First", color = palette.inkPrimary)
                    }
                }
            }

            1 -> {
                OmarchyCard(title = "Owner Identity & Capture Source") {
                    Text(
                        text = "Citta personalizes speaker attribution and Action Items to your name — zero hardcoded defaults.",
                        color = palette.inkSecondary,
                        fontSize = 13.sp,
                    )
                    Spacer(Modifier.height(10.dp))
                    CittaTextField("Your Name (Owner)", state.ownerName, { vm.updateIdentityDraft(it, state.nodeName) }, "e.g., Maya")
                    Spacer(Modifier.height(8.dp))
                    CittaTextField("Node Display Name", state.nodeName, { vm.updateIdentityDraft(state.ownerName, it) }, "Citta Node")
                    Spacer(Modifier.height(12.dp))
                    Text("Default Capture Source", color = palette.inkMuted, fontSize = 11.sp)
                    Spacer(Modifier.height(6.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                        CaptureSourceMode.entries.forEach { mode ->
                            val selected = state.captureSource == mode
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = if (selected) palette.surfaceRaised else palette.surface,
                                border = BorderStroke(1.dp, if (selected) palette.accent else palette.border),
                                modifier = Modifier.weight(1f).clickable { vm.setCaptureSource(mode) },
                            ) {
                                Text(
                                    text = mode.label,
                                    color = palette.inkPrimary,
                                    fontSize = 12.sp,
                                    fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                    modifier = Modifier.padding(12.dp),
                                )
                            }
                        }
                    }
                }
            }

            2 -> {
                OmarchyCard(title = "Choose Hardware Profile & Modular Models") {
                    Text(
                        text = "Pick a one-tap profile sized to your server RAM, or swap individual speech/LLM models anytime.",
                        color = palette.inkSecondary,
                        fontSize = 13.sp,
                    )
                    Spacer(Modifier.height(10.dp))
                    state.presets.forEach { preset ->
                        val selected = state.selectedPresetId == preset.id
                        Surface(
                            shape = RoundedCornerShape(8.dp),
                            color = if (selected) palette.surfaceRaised else palette.surface,
                            border = BorderStroke(1.dp, if (selected) palette.accent else palette.border),
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(bottom = 8.dp)
                                .clickable { vm.selectPreset(preset.id) },
                        ) {
                            Column(modifier = Modifier.padding(12.dp)) {
                                Text(preset.name, color = palette.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                                Text(preset.tagline, color = palette.inkSecondary, fontSize = 12.sp)
                                Text(preset.notes, color = palette.inkMuted, fontSize = 11.sp, modifier = Modifier.padding(top = 4.dp))
                            }
                        }
                    }
                    if (state.selectedLlmMode == "byok") {
                        Spacer(Modifier.height(6.dp))
                        CittaTextField("BYOK OpenAI-Compatible Base URL", state.byokBaseUrl, {
                            vm.updateByokConfig("byok", it, state.byokModelName, state.byokApiKeyInput)
                        }, "https://api.openai.com or http://ollama:11434")
                        Spacer(Modifier.height(6.dp))
                        CittaTextField("BYOK Model Name", state.byokModelName, {
                            vm.updateByokConfig("byok", state.byokBaseUrl, it, state.byokApiKeyInput)
                        }, "gpt-4o-mini / qwen3:8b")
                    }
                }
            }

            3 -> {
                OmarchyCard(title = "Modular Memory Backends") {
                    Surface(
                        shape = RoundedCornerShape(8.dp),
                        color = palette.surfaceRaised,
                        border = BorderStroke(1.dp, palette.beacon),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(modifier = Modifier.padding(12.dp)) {
                            Text("Embedded SQLite + FTS5 + sqlite-vec (Always Active)", color = palette.inkPrimary, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                            Text("Zero extra containers · 384-dim multilingual semantic recall · Built-in /mcp server.", color = palette.inkSecondary, fontSize = 11.sp)
                        }
                    }
                    Spacer(Modifier.height(10.dp))
                    BackendToggleRow(
                        title = "Hindsight Graph Sidecar (Optional)",
                        subtitle = "Enable --profile hindsight or connect an existing Hindsight server.",
                        checked = state.hindsightEnabled,
                        onCheckedChange = {
                            vm.updateMemoryBackends(it, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
                        },
                    )
                    if (state.hindsightEnabled) {
                        CittaTextField("Hindsight Endpoint", state.hindsightEndpoint, {
                            vm.updateMemoryBackends(true, it, state.qdrantEnabled, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
                        }, "http://citta-hindsight:8888")
                    }
                    BackendToggleRow(
                        title = "Qdrant Vector Store (Optional)",
                        subtitle = "Mirror embeddings to external Qdrant collection.",
                        checked = state.qdrantEnabled,
                        onCheckedChange = {
                            vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, it, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
                        },
                    )
                    if (state.qdrantEnabled) {
                        CittaTextField("Qdrant URL", state.qdrantUrl, {
                            vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, true, it, state.webhookEnabled, state.webhookUrl)
                        }, "http://citta-qdrant:6333")
                    }
                    BackendToggleRow(
                        title = "Signed HMAC-SHA256 Webhook (Optional)",
                        subtitle = "Forward structured episodes/memories to your own repository or n8n.",
                        checked = state.webhookEnabled,
                        onCheckedChange = {
                            vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, it, state.webhookUrl)
                        },
                    )
                    if (state.webhookEnabled) {
                        CittaTextField("Webhook HTTPS URL", state.webhookUrl, {
                            vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, true, it)
                        }, "https://hooks.example.com/citta")
                    }
                }
            }

            4 -> {
                OmarchyCard(title = "Choose Your Omarchy Theme") {
                    Text(
                        text = "1dp minimal borders across 5 curated palettes. Switch anytime from the top bar.",
                        color = palette.inkSecondary,
                        fontSize = 13.sp,
                    )
                    Spacer(Modifier.height(10.dp))
                    ThemePickerGrid(selectedId = state.themeId, onSelect = { vm.selectTheme(it) })
                }
            }
        }

        // Bottom wizard navigation
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            if (state.onboardingStep > 0) {
                OutlinedButton(
                    onClick = { vm.setOnboardingStep(state.onboardingStep - 1) },
                    border = BorderStroke(1.dp, palette.borderStrong),
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Back", color = palette.inkPrimary)
                }
            } else {
                Spacer(Modifier.width(1.dp))
            }

            if (state.onboardingStep < 4) {
                Button(
                    onClick = { vm.setOnboardingStep(state.onboardingStep + 1) },
                    colors = ButtonDefaults.buttonColors(containerColor = palette.accent),
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Next", fontWeight = FontWeight.SemiBold)
                }
            } else {
                Button(
                    onClick = { vm.finishOnboarding() },
                    colors = ButtonDefaults.buttonColors(containerColor = palette.accent),
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Launch Citta", fontWeight = FontWeight.SemiBold)
                }
            }
        }
    }
}

@Composable
fun ThemePickerGrid(
    selectedId: dev.tinkeringdao.citta.theme.CittaThemeId,
    onSelect: (dev.tinkeringdao.citta.theme.CittaThemeId) -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        CittaPalettes.all.forEach { p ->
            val selected = p.id == selectedId
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = p.canvas,
                border = BorderStroke(if (selected) 2.dp else 1.dp, if (selected) p.accent else p.border),
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { onSelect(p.id) },
            ) {
                Row(
                    modifier = Modifier.padding(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        CittaBrandMark(
                            size = 28.dp,
                            animate = false,
                            inkColor = p.inkPrimary,
                            coreColor = p.accent,
                            beaconColor = p.beacon,
                        )
                        Column {
                            Text(p.displayName, color = p.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                            Text(p.subtitle, color = p.inkSecondary, fontSize = 11.sp)
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                        Box(Modifier.size(12.dp).background(p.border, RoundedCornerShape(3.dp)))
                        Box(Modifier.size(12.dp).background(p.accent, RoundedCornerShape(3.dp)))
                        Box(Modifier.size(12.dp).background(p.beacon, RoundedCornerShape(3.dp)))
                    }
                }
            }
        }
    }
}

@Composable
fun OmarchyCard(
    title: String,
    subtitle: String? = null,
    content: @Composable () -> Unit,
) {
    val palette = LocalCittaPalette.current
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = palette.surface,
        border = BorderStroke(1.dp, palette.border),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Text(
                text = title,
                color = palette.inkPrimary,
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
            )
            if (!subtitle.isNullOrBlank()) {
                Text(
                    text = subtitle,
                    color = palette.inkMuted,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    modifier = Modifier.padding(top = 2.dp),
                )
            }
            Spacer(Modifier.height(10.dp))
            content()
        }
    }
}

@Composable
fun CittaTextField(
    label: String,
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String = "",
) {
    val palette = LocalCittaPalette.current
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label, fontSize = 12.sp) },
        placeholder = { Text(placeholder, color = palette.inkMuted, fontSize = 12.sp) },
        singleLine = true,
        shape = RoundedCornerShape(8.dp),
        colors = OutlinedTextFieldDefaults.colors(
            focusedBorderColor = palette.accent,
            unfocusedBorderColor = palette.border,
            focusedTextColor = palette.inkPrimary,
            unfocusedTextColor = palette.inkPrimary,
            focusedLabelColor = palette.accent,
            unfocusedLabelColor = palette.inkMuted,
            cursorColor = palette.accent,
        ),
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
fun BackendToggleRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    val palette = LocalCittaPalette.current
    Row(
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
            Text(title, color = palette.inkPrimary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
            Text(subtitle, color = palette.inkMuted, fontSize = 11.sp)
        }
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
