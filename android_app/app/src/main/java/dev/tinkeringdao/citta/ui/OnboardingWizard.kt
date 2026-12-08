package dev.tinkeringdao.citta.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Palette
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.brand.CittaBrandMark
import dev.tinkeringdao.citta.theme.CittaPalettes
import dev.tinkeringdao.citta.theme.CittaThemeId
import dev.tinkeringdao.citta.theme.LocalCittaPalette

@Composable
fun OnboardingWizard(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current
    val stepTitles = listOf("Pair node", "Identity", "Models", "Memory", "Theme")

    var lanInput by remember(state.lanUrl) { mutableStateOf(state.lanUrl) }
    var tsInput by remember(state.tailscaleUrl) { mutableStateOf(state.tailscaleUrl) }
    var codeInput by remember { mutableStateOf("") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(palette.canvas)
            .statusBarsPadding()
            .navigationBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp, vertical = 18.dp),
    ) {
        // Minimal brand lockup + instant theme preview switcher
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                CittaBrandMark(size = 34.dp, animate = true)
                Spacer(modifier = Modifier.width(10.dp))
                Column {
                    Text(
                        text = "citta",
                        color = palette.inkPrimary,
                        fontSize = 22.sp,
                        fontWeight = FontWeight.SemiBold,
                        letterSpacing = (-0.5).sp,
                    )
                    Text(
                        text = "never forget your mind",
                        color = palette.inkMuted,
                        fontSize = 12.sp,
                    )
                }
            }
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier
                    .size(36.dp)
                    .clip(RoundedCornerShape(6.dp))
                    .clickable { vm.cycleTheme() },
            ) {
                Icon(
                    imageVector = Icons.Outlined.Palette,
                    contentDescription = "Switch theme",
                    tint = palette.inkSecondary,
                    modifier = Modifier.size(18.dp),
                )
            }
        }

        Spacer(Modifier.height(22.dp))

        // Quiet 2dp segmented progress hairline
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            stepTitles.indices.forEach { idx ->
                val active = idx <= state.onboardingStep
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(2.dp)
                        .clip(CircleShape)
                        .background(if (active) palette.inkPrimary else palette.border)
                        .clickable { vm.setOnboardingStep(idx) },
                )
            }
        }

        Spacer(Modifier.height(10.dp))
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = stepTitles[state.onboardingStep],
                color = palette.inkPrimary,
                fontSize = 18.sp,
                fontWeight = FontWeight.SemiBold,
            )
            Text(
                text = "${state.onboardingStep + 1} / ${stepTitles.size}",
                color = palette.inkMuted,
                fontSize = 12.sp,
            )
        }

        Spacer(Modifier.height(16.dp))

        state.bannerMessage?.let { msg ->
            CittaInlineBanner(msg)
            Spacer(Modifier.height(16.dp))
        }

        when (state.onboardingStep) {
            0 -> {
                Text(
                    text = "Start your Citta Node with docker compose up -d, then paste the pairing URI printed in the logs or enter your node address.",
                    color = palette.inkSecondary,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                )
                Spacer(Modifier.height(18.dp))
                CittaFlatInput(
                    label = "Pairing URI or code",
                    value = codeInput,
                    onValueChange = { codeInput = it },
                    placeholder = "citta://pair?v=1&code=...",
                )
                Spacer(Modifier.height(12.dp))
                CittaFlatInput(
                    label = "Local LAN URL (optional)",
                    value = lanInput,
                    onValueChange = { lanInput = it },
                    placeholder = "http://citta.local:8000",
                )
                Spacer(Modifier.height(12.dp))
                CittaFlatInput(
                    label = "Tailscale HTTPS URL (recommended)",
                    value = tsInput,
                    onValueChange = { tsInput = it },
                    placeholder = "https://citta.tailnet.ts.net",
                )
                Spacer(Modifier.height(18.dp))
                CittaPrimaryButton(
                    text = if (state.isBusy) "Pairing..." else "Pair device",
                    onClick = { vm.pairNode(lanInput, tsInput, codeInput) },
                    enabled = !state.isBusy,
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.height(10.dp))
                CittaSecondaryButton(
                    text = "Explore offline first",
                    onClick = { vm.enterOfflineExplorerMode() },
                    modifier = Modifier.fillMaxWidth(),
                )
            }

            1 -> {
                Text(
                    text = "Used to attribute your voice and assign personal action items.",
                    color = palette.inkSecondary,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                )
                Spacer(Modifier.height(18.dp))
                CittaFlatInput(
                    label = "Your name",
                    value = state.ownerName,
                    onValueChange = { vm.updateIdentityDraft(it, state.nodeName) },
                    placeholder = "Owner",
                )
                Spacer(Modifier.height(12.dp))
                CittaFlatInput(
                    label = "Node name",
                    value = state.nodeName,
                    onValueChange = { vm.updateIdentityDraft(state.ownerName, it) },
                    placeholder = "Citta Node",
                )
                Spacer(Modifier.height(18.dp))
                Text(
                    text = "Capture source",
                    color = palette.inkSecondary,
                    fontSize = 12.sp,
                    modifier = Modifier.padding(bottom = 6.dp),
                )
                CittaSegmentedControl(
                    options = CaptureSourceMode.entries,
                    selected = state.captureSource,
                    labelOf = { it.label },
                    onSelect = { vm.setCaptureSource(it) },
                )
            }

            2 -> {
                Text(
                    text = "Choose a profile sized to your server hardware. Individual speech and LLM models can be swapped later.",
                    color = palette.inkSecondary,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                )
                Spacer(Modifier.height(16.dp))
                CittaSection(title = "Hardware profile") {
                    state.presets.forEachIndexed { idx, preset ->
                        if (idx > 0) CittaHairline()
                        val selected = state.selectedPresetId == preset.id
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .background(if (selected) palette.surfaceSubtle else palette.surface)
                                .clickable { vm.selectPreset(preset.id) }
                                .padding(horizontal = 14.dp, vertical = 13.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
                                Text(preset.name, color = palette.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                                Spacer(Modifier.height(2.dp))
                                Text(preset.tagline, color = palette.inkSecondary, fontSize = 12.sp, lineHeight = 17.sp)
                            }
                            if (selected) {
                                Icon(
                                    imageVector = Icons.Outlined.Check,
                                    contentDescription = "Selected",
                                    tint = palette.inkPrimary,
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                        }
                    }
                }
                if (state.selectedLlmMode == "byok") {
                    Spacer(Modifier.height(16.dp))
                    CittaFlatInput(
                        label = "OpenAI-compatible base URL",
                        value = state.byokBaseUrl,
                        onValueChange = { vm.updateByokConfig("byok", it, state.byokModelName, state.byokApiKeyInput) },
                        placeholder = "https://api.openai.com",
                    )
                    Spacer(Modifier.height(12.dp))
                    CittaFlatInput(
                        label = "Model identifier",
                        value = state.byokModelName,
                        onValueChange = { vm.updateByokConfig("byok", state.byokBaseUrl, it, state.byokApiKeyInput) },
                        placeholder = "gpt-4o-mini",
                    )
                }
            }

            3 -> {
                Text(
                    text = "Embedded SQLite with FTS5 and multilingual vectors runs locally by default. Optionally mirror memories to an external backend.",
                    color = palette.inkSecondary,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                )
                Spacer(Modifier.height(16.dp))
                CittaSection(title = "Optional external backends") {
                    CittaToggleRow(
                        title = "Hindsight",
                        subtitle = "Temporal knowledge-graph sidecar or external server",
                        checked = state.hindsightEnabled,
                        onCheckedChange = {
                            vm.updateMemoryBackends(it, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
                        },
                    )
                    if (state.hindsightEnabled) {
                        Box(Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp)) {
                            CittaFlatInput("Hindsight endpoint", state.hindsightEndpoint, {
                                vm.updateMemoryBackends(true, it, state.qdrantEnabled, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
                            }, "http://citta-hindsight:8888")
                        }
                    }
                    CittaHairline()
                    CittaToggleRow(
                        title = "Qdrant",
                        subtitle = "External vector collection sync",
                        checked = state.qdrantEnabled,
                        onCheckedChange = {
                            vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, it, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
                        },
                    )
                    if (state.qdrantEnabled) {
                        Box(Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp)) {
                            CittaFlatInput("Qdrant URL", state.qdrantUrl, {
                                vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, true, it, state.webhookEnabled, state.webhookUrl)
                            }, "http://citta-qdrant:6333")
                        }
                    }
                    CittaHairline()
                    CittaToggleRow(
                        title = "Signed webhook",
                        subtitle = "HMAC-SHA256 JSON events for custom repositories",
                        checked = state.webhookEnabled,
                        onCheckedChange = {
                            vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, it, state.webhookUrl)
                        },
                    )
                    if (state.webhookEnabled) {
                        Box(Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp)) {
                            CittaFlatInput("Webhook HTTPS URL", state.webhookUrl, {
                                vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, true, it)
                            }, "https://hooks.example.com/citta")
                        }
                    }
                }
            }

            4 -> {
                Text(
                    text = "Select a palette. Every surface updates immediately and can be switched anytime from the header.",
                    color = palette.inkSecondary,
                    fontSize = 14.sp,
                    lineHeight = 20.sp,
                )
                Spacer(Modifier.height(16.dp))
                ThemePickerList(selectedId = state.themeId, onSelect = { vm.selectTheme(it) })
            }
        }

        Spacer(Modifier.height(24.dp))

        if (state.onboardingStep > 0) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                CittaSecondaryButton(
                    text = "Back",
                    onClick = { vm.setOnboardingStep(state.onboardingStep - 1) },
                    modifier = Modifier.weight(1f),
                )
                if (state.onboardingStep < stepTitles.lastIndex) {
                    CittaPrimaryButton(
                        text = "Continue",
                        onClick = { vm.setOnboardingStep(state.onboardingStep + 1) },
                        modifier = Modifier.weight(1f),
                    )
                } else {
                    CittaPrimaryButton(
                        text = "Finish setup",
                        onClick = { vm.finishOnboarding() },
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        } else {
            CittaSecondaryButton(
                text = "Preview remaining setup steps",
                onClick = { vm.setOnboardingStep(1) },
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
fun ThemePickerList(
    selectedId: CittaThemeId,
    onSelect: (CittaThemeId) -> Unit,
) {
    val activePalette = LocalCittaPalette.current
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .border(1.dp, activePalette.border, RoundedCornerShape(8.dp)),
    ) {
        CittaPalettes.all.forEachIndexed { idx, p ->
            if (idx > 0) CittaHairline()
            val selected = p.id == selectedId
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(if (selected) activePalette.surfaceSubtle else activePalette.surface)
                    .clickable { onSelect(p.id) }
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    // Miniature true-color tile showing canvas + border + brand mark
                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier
                            .size(34.dp)
                            .clip(RoundedCornerShape(6.dp))
                            .background(p.canvas)
                            .border(1.dp, p.borderStrong, RoundedCornerShape(6.dp)),
                    ) {
                        CittaBrandMark(
                            size = 20.dp,
                            animate = false,
                            inkColor = p.inkPrimary,
                            coreColor = p.accent,
                            beaconColor = p.beacon,
                        )
                    }
                    Column {
                        Text(p.displayName, color = activePalette.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                        Text(p.subtitle, color = activePalette.inkMuted, fontSize = 12.sp)
                    }
                }
                if (selected) {
                    Icon(
                        imageVector = Icons.Outlined.Check,
                        contentDescription = "Selected theme",
                        tint = activePalette.inkPrimary,
                        modifier = Modifier.size(18.dp),
                    )
                }
            }
        }
    }
}
