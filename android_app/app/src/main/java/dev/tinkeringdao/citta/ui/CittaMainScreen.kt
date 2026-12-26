package dev.tinkeringdao.citta.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.Explore
import androidx.compose.material.icons.outlined.Psychology
import androidx.compose.material.icons.outlined.RadioButtonUnchecked
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.BuildConfig
import dev.tinkeringdao.citta.brand.CittaTopBar
import dev.tinkeringdao.citta.data.AppUpdateInfo
import dev.tinkeringdao.citta.theme.LocalCittaPalette

private fun MainTab.icon(): ImageVector = when (this) {
    MainTab.MIND -> Icons.Outlined.Psychology
    MainTab.TASKS -> Icons.Outlined.CheckCircle
    MainTab.EXPLORE -> Icons.Outlined.Explore
    MainTab.MODELS -> Icons.Outlined.Tune
    MainTab.SETTINGS -> Icons.Outlined.Settings
}

@Composable
fun CittaMainScreen(
    state: CittaUiState,
    vm: CittaViewModel,
    onToggleOmiClick: () -> Unit = {
        if (state.omiConnected || state.omiRelayRunning) vm.pauseOmiRelay() else vm.startOmiRelay()
    },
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
                    onSettingsClick = { vm.selectTab(MainTab.SETTINGS) },
                )
                HorizontalDivider(thickness = 1.dp, color = palette.border)
            }
        },
        bottomBar = {
            Column(modifier = Modifier.background(palette.canvas).navigationBarsPadding()) {
                HorizontalDivider(thickness = 1.dp, color = palette.border)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceAround,
                ) {
                    MainTab.entries.forEach { tab ->
                        val active = tab == state.activeTab
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            modifier = Modifier
                                .weight(1f)
                                .clickable(
                                    interactionSource = remember { MutableInteractionSource() },
                                    indication = null,
                                ) { vm.selectTab(tab) }
                                .padding(bottom = 10.dp),
                        ) {
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth(0.42f)
                                    .height(2.dp)
                                    .background(if (active) palette.accent else Color.Transparent),
                            )
                            Spacer(Modifier.height(8.dp))
                            Icon(
                                imageVector = tab.icon(),
                                contentDescription = tab.label,
                                tint = if (active) palette.inkPrimary else palette.inkMuted,
                                modifier = Modifier.size(20.dp),
                            )
                            Spacer(Modifier.height(3.dp))
                            Text(
                                text = tab.label,
                                color = if (active) palette.inkPrimary else palette.inkMuted,
                                fontSize = 11.sp,
                                fontWeight = if (active) FontWeight.Medium else FontWeight.Normal,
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
                .padding(horizontal = 16.dp, vertical = 18.dp),
            verticalArrangement = Arrangement.spacedBy(22.dp),
        ) {
            state.bannerMessage?.let { msg ->
                CittaInlineBanner(msg)
            }

            state.availableUpdate?.let { update ->
                CittaUpdateBanner(
                    update = update,
                    onDownload = { vm.openUpdateDownloadUrl() },
                    onDismiss = { vm.dismissAvailableUpdate() },
                )
            }

            when (state.activeTab) {
                MainTab.MIND -> MindTab(state, vm, onToggleOmiClick)
                MainTab.TASKS -> TasksTab(state, vm)
                MainTab.EXPLORE -> FeatureExplorerTab(state, vm)
                MainTab.MODELS -> ModelsAndMemoryTab(state, vm)
                MainTab.SETTINGS -> NodeSettingsTab(state, vm)
            }
        }
    }
}

@Composable
private fun MindTab(
    state: CittaUiState,
    vm: CittaViewModel,
    onToggleOmiClick: () -> Unit,
) {
    val palette = LocalCittaPalette.current
    var query by remember { mutableStateOf(state.askQuery) }
    var quickNote by remember { mutableStateOf("") }

    if (state.isStandaloneMode) {
        CittaSection(
            title = "Quick capture (on-device)",
            trailing = {
                val badge = when {
                    state.standaloneAsrReady && state.standaloneLlmReady -> "ASR + LLM ready"
                    state.standaloneAsrReady -> "ASR ready"
                    state.nativeStandaloneAvailable -> "Models not installed"
                    else -> "Local SQLite"
                }
                Text(
                    text = badge,
                    color = if (state.standaloneAsrReady) palette.success else palette.inkMuted,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Medium,
                )
            },
        ) {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                CittaFlatInput(
                    label = "Note or spoken transcript",
                    value = quickNote,
                    onValueChange = { quickNote = it },
                    placeholder = "Hey Citta, remind me to call the clinic tomorrow...",
                )
                CittaPrimaryButton(
                    text = "Save note & extract tasks",
                    onClick = {
                        val trimmed = quickNote.trim()
                        if (trimmed.isNotEmpty()) {
                            vm.addStandaloneNote(trimmed)
                            quickNote = ""
                        }
                    },
                    enabled = quickNote.isNotBlank() && !state.isBusy,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }

    CittaSection(
        title = "Omi pendant",
        trailing = {
            val statusText = when {
                state.omiSyncing -> "Syncing SD"
                state.omiConnected -> "Streaming BLE"
                state.omiRelayRunning -> "Scanning"
                else -> "Standby"
            }
            Text(
                text = statusText,
                color = if (state.omiConnected) palette.success else palette.inkMuted,
                fontSize = 12.sp,
                fontWeight = FontWeight.Medium,
            )
        },
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            val telemetryParts = buildList {
                if (state.omiConnected && state.omiFirmwareRev.isNotBlank()) add("FW ${state.omiFirmwareRev}")
                if (state.omiRingUnread > 0L) add("${state.omiRingUnread} SD pending")
                if (state.omiSpooledBatches > 0) add("${state.omiSpooledBatches} spooled")
            }
            val summaryText = when {
                telemetryParts.isNotEmpty() -> "${state.omiStatusNote} · ${telemetryParts.joinToString(" · ")}"
                state.omiConnected || state.omiRelayRunning -> state.omiStatusNote
                else -> "Live BLE Opus stream with Gen-3 SD card catch-up when away from your phone."
            }
            Text(
                text = summaryText,
                color = palette.inkSecondary,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                CittaPrimaryButton(
                    text = if (state.omiConnected || state.omiRelayRunning) "Pause BLE" else "Connect Omi",
                    onClick = onToggleOmiClick,
                    modifier = Modifier.weight(1f),
                )
                CittaSecondaryButton(
                    text = if (state.omiSyncing) "Syncing..." else "Sync SD card",
                    onClick = { vm.triggerOmiSdSync() },
                    enabled = !state.omiSyncing,
                    modifier = Modifier.weight(1f),
                )
            }
            CittaSecondaryButton(
                text = "Find pendant",
                onClick = { vm.triggerFindPendant() },
                enabled = state.omiConnected,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }

    CittaSection(title = "Ask Citta") {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            CittaFlatInput(
                label = "Search memories",
                value = query,
                onValueChange = { query = it },
                placeholder = "What did we agree on Tuesday?",
            )
            CittaPrimaryButton(
                text = "Search",
                onClick = { vm.askCitta(query) },
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (state.askAnswer.isNotBlank()) {
            CittaHairline()
            Text(
                text = state.askAnswer,
                color = palette.inkPrimary,
                fontSize = 14.sp,
                lineHeight = 20.sp,
                modifier = Modifier.padding(14.dp),
            )
        }
    }

    CittaSection(
        title = "Memory timeline",
        trailing = { Text("${state.memories.size}", color = palette.inkMuted, fontSize = 12.sp) },
    ) {
        val windows = listOf("1h" to "1h", "6h" to "6h", "24h" to "24h", "7d" to "7d", "all" to "All")
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 14.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            windows.forEach { (key, label) ->
                val selected = state.timelineWindow == key
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .weight(1f)
                        .background(if (selected) palette.accent else palette.surface)
                        .clickable { vm.selectTimelineWindow(key) }
                        .padding(vertical = 6.dp),
                ) {
                    Text(
                        text = label,
                        color = if (selected) palette.canvas else palette.inkSecondary,
                        fontSize = 12.sp,
                        fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                    )
                }
            }
        }
        if (state.memoryBuckets.isNotEmpty()) {
            val maxCount = (state.memoryBuckets.maxOfOrNull { it.count } ?: 1).coerceAtLeast(1)
            Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 4.dp)) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(26.dp),
                    horizontalArrangement = Arrangement.spacedBy(2.dp),
                    verticalAlignment = Alignment.Bottom,
                ) {
                    state.memoryBuckets.forEach { b ->
                        val frac = if (b.count == 0) 0.18f else (b.count.toFloat() / maxCount.toFloat()).coerceIn(0.28f, 1f)
                        val barColor = if (b.count == 0) palette.danger.copy(alpha = 0.28f) else palette.accent
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .height((24f * frac).dp)
                                .background(barColor),
                        )
                    }
                }
                if (state.memoryGaps.isNotEmpty() || state.timelineWindow == "all") {
                    Spacer(Modifier.height(4.dp))
                    val prefix = if (state.timelineWindow == "all") "Last 24h activity · " else ""
                    val gapText = if (state.memoryGaps.isNotEmpty()) "${state.memoryGaps.size} quiet gap(s) highlighted" else "No quiet gaps"
                    Text(
                        text = "$prefix$gapText",
                        color = palette.inkMuted,
                        fontSize = 11.sp,
                    )
                }
            }
            CittaHairline()
        }
        if (state.memories.isEmpty()) {
            Text(
                text = "No memories in this timeframe. Adjust the window above or open Explore to test capture.",
                color = palette.inkMuted,
                fontSize = 13.sp,
                lineHeight = 19.sp,
                modifier = Modifier.padding(14.dp),
            )
        } else {
            state.memories.take(30).forEachIndexed { idx, m ->
                if (idx > 0) CittaHairline()
                Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
                    Text(m.content, color = palette.inkPrimary, fontSize = 14.sp, lineHeight = 20.sp)
                    Spacer(Modifier.height(4.dp))
                    val tsLabel = m.created_at_utc.take(16).replace("T", " ")
                    Text(
                        text = "$tsLabel · ${m.speaker} · ${m.source_device} · ${m.category}",
                        color = palette.inkMuted,
                        fontSize = 12.sp,
                    )
                }
            }
        }
    }

    if (state.episodes.isNotEmpty()) {
        CittaSection(
            title = "Recent episodes",
            trailing = { Text("${state.episodes.size}", color = palette.inkMuted, fontSize = 12.sp) },
        ) {
            state.episodes.take(10).forEachIndexed { idx, ep ->
                if (idx > 0) CittaHairline()
                Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
                    val heading = ep.summary.ifBlank { ep.transcript }.lineSequence().firstOrNull().orEmpty().take(120)
                    Text(heading, color = palette.inkPrimary, fontSize = 14.sp, lineHeight = 20.sp)
                    Spacer(Modifier.height(4.dp))
                    val tsLabel = ep.created_at_utc.take(16).replace("T", " ")
                    Text(
                        text = "$tsLabel · ${ep.language.uppercase()} · ${ep.source}",
                        color = palette.inkMuted,
                        fontSize = 12.sp,
                    )
                    Spacer(Modifier.height(8.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf("pdf" to "PDF", "md" to "Markdown", "txt" to "Text").forEach { (fmt, label) ->
                            Box(
                                modifier = Modifier
                                    .background(palette.surface)
                                    .clickable { vm.exportEpisode(ep.id, format = fmt, include = "both") }
                                    .padding(horizontal = 10.dp, vertical = 5.dp),
                            ) {
                                Text(text = "Share $label", color = palette.accent, fontSize = 11.sp, fontWeight = FontWeight.Medium)
                            }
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
    val openCount = state.todos.count { it.status == "open" }

    CittaSection(
        title = "Action items",
        trailing = { Text("$openCount open", color = palette.inkMuted, fontSize = 12.sp) },
    ) {
        if (state.todos.isEmpty()) {
            Text(
                text = "Say \"Hey Citta, remind me to...\" or try a phrase in Explore.",
                color = palette.inkMuted,
                fontSize = 13.sp,
                lineHeight = 19.sp,
                modifier = Modifier.padding(14.dp),
            )
        } else {
            state.todos.forEachIndexed { idx, td ->
                if (idx > 0) CittaHairline()
                val done = td.status == "done"
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { vm.toggleTodoDone(td) }
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.Top,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(
                        imageVector = if (done) Icons.Outlined.CheckCircle else Icons.Outlined.RadioButtonUnchecked,
                        contentDescription = if (done) "Done" else "Open",
                        tint = if (done) palette.inkMuted else palette.inkSecondary,
                        modifier = Modifier.padding(top = 2.dp).size(18.dp),
                    )
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = td.title,
                            color = if (done) palette.inkMuted else palette.inkPrimary,
                            fontSize = 14.sp,
                            textDecoration = if (done) TextDecoration.LineThrough else TextDecoration.None,
                        )
                        if (td.source_quote.isNotBlank()) {
                            Spacer(Modifier.height(3.dp))
                            Text(
                                text = "\"${td.source_quote}\"",
                                color = palette.inkMuted,
                                fontSize = 12.sp,
                            )
                        }
                    }
                    Text(
                        text = "Dismiss",
                        color = palette.inkMuted,
                        fontSize = 11.sp,
                        modifier = Modifier
                            .clickable { vm.dismissTodo(td) }
                            .padding(horizontal = 4.dp, vertical = 2.dp),
                    )
                }
            }
        }
    }

    CittaSection(
        title = "Waiting on others",
        trailing = { Text("${state.waitingOn.size}", color = palette.inkMuted, fontSize = 12.sp) },
    ) {
        if (state.waitingOn.isEmpty()) {
            Text(
                text = "No open follow-ups owed by other speakers.",
                color = palette.inkMuted,
                fontSize = 13.sp,
                modifier = Modifier.padding(14.dp),
            )
        } else {
            state.waitingOn.forEachIndexed { idx, wo ->
                if (idx > 0) CittaHairline()
                Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
                    Text(wo.person, color = palette.inkSecondary, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                    Spacer(Modifier.height(2.dp))
                    Text(wo.item, color = palette.inkPrimary, fontSize = 14.sp)
                }
            }
        }
    }
}

@Composable
fun DirectModelPickerSections(
    state: CittaUiState,
    vm: CittaViewModel,
    showInstallButtons: Boolean,
) {
    val palette = LocalCittaPalette.current
    val asrModels = state.catalogModels.filter { it.stage == "asr" }
    val llmModels = state.catalogModels.filter { it.stage == "llm" }

    Column(verticalArrangement = Arrangement.spacedBy(20.dp)) {
        CittaSection(
            title = "Speech recognition",
            trailing = { Text("Local CPU", color = palette.inkMuted, fontSize = 12.sp) },
        ) {
            asrModels.forEachIndexed { idx, m ->
                if (idx > 0) CittaHairline()
                val selected = state.selectedAsrId == m.id
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(if (selected) palette.surfaceSubtle else palette.surface)
                        .clickable { vm.selectAsrModel(m.id) }
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
                        Text(m.name, color = palette.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                        Spacer(Modifier.height(2.dp))
                        Text("${m.description} (${m.size_mb} MB)", color = palette.inkMuted, fontSize = 12.sp)
                    }
                    if (showInstallButtons) {
                        CittaSecondaryButton(
                            text = if (m.installed) "Installed" else "Install",
                            onClick = { vm.triggerModelDownload(m.id) },
                        )
                    } else if (selected) {
                        Icon(
                            imageVector = Icons.Outlined.Check,
                            contentDescription = "Selected",
                            tint = palette.inkPrimary,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
            }
            CittaHairline()
            CittaToggleRow(
                title = "IndicConformer 600M",
                subtitle = "22 Indian languages (Malayalam, Hindi, Tamil, Telugu, etc.)",
                checked = state.indicAsrEnabled,
                onCheckedChange = { vm.setIndicOptions(it, state.selectedIndicLang, state.translationEnabled) },
            )
            if (state.indicAsrEnabled) {
                CittaHairline()
                CittaToggleRow(
                    title = "IndicTrans2 200M translation",
                    subtitle = "100% offline Indic to English reading (260 MB)",
                    checked = state.translationEnabled,
                    onCheckedChange = { vm.setIndicOptions(true, state.selectedIndicLang, it) },
                )
            }
        }

        CittaSection(title = "Language model") {
            Column(modifier = Modifier.padding(14.dp)) {
                CittaSegmentedControl(
                    options = listOf("local", "byok"),
                    selected = state.selectedLlmMode,
                    labelOf = { if (it == "local") "Local container" else "External API" },
                    onSelect = { vm.updateByokConfig(it, state.byokBaseUrl, state.byokModelName, state.byokApiKeyInput) },
                )
            }
            if (state.selectedLlmMode == "local") {
                llmModels.forEach { m ->
                    CittaHairline()
                    val selected = state.selectedLlmModelId == m.id
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .background(if (selected) palette.surfaceSubtle else palette.surface)
                            .clickable { vm.selectLlmModel(m.id) }
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
                            Text(m.name, color = palette.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                            Spacer(Modifier.height(2.dp))
                            Text("${m.size_mb} MB, ${m.license}", color = palette.inkMuted, fontSize = 12.sp)
                        }
                        if (showInstallButtons) {
                            CittaSecondaryButton(
                                text = if (m.installed) "Installed" else "Install",
                                onClick = { vm.triggerModelDownload(m.id) },
                            )
                        } else if (selected) {
                            Icon(
                                imageVector = Icons.Outlined.Check,
                                contentDescription = "Selected",
                                tint = palette.inkPrimary,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    }
                }
            } else {
                CittaHairline()
                Column(
                    modifier = Modifier.padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    CittaFlatInput(
                        label = "OpenAI-compatible base URL",
                        value = state.byokBaseUrl,
                        onValueChange = { vm.updateByokConfig("byok", it, state.byokModelName, state.byokApiKeyInput) },
                        placeholder = "https://api.openai.com or http://ollama:11434",
                    )
                    CittaFlatInput(
                        label = "Model name",
                        value = state.byokModelName,
                        onValueChange = { vm.updateByokConfig("byok", state.byokBaseUrl, it, state.byokApiKeyInput) },
                        placeholder = "gpt-4o-mini or qwen3:8b",
                    )
                    CittaFlatInput(
                        label = "API key (stored redacted on node)",
                        value = state.byokApiKeyInput,
                        onValueChange = { vm.updateByokConfig("byok", state.byokBaseUrl, state.byokModelName, it) },
                        placeholder = "Optional for local Ollama",
                    )
                }
            }
        }
    }
}

@Composable
private fun ModelsAndMemoryTab(state: CittaUiState, vm: CittaViewModel) {
    val palette = LocalCittaPalette.current

    if (state.isStandaloneMode) {
        if (!state.nativeStandaloneAvailable) {
            CittaInlineBanner(
                "You are running the lightweight Companion APK. Install citta-v${BuildConfig.VERSION_NAME}-standalone-arm64.apk from GitHub Releases for native sherpa-onnx speech recognition and llama.cpp LLM inference on your phone.",
            )
        }

        val asrModels = state.standaloneModels.filter { it.stage == "asr" }
        val llmModels = state.standaloneModels.filter { it.stage == "llm" }

        CittaSection(
            title = "On-device speech (sherpa-onnx)",
            trailing = {
                Text(
                    text = if (state.standaloneAsrReady) "Ready" else "Not installed",
                    color = if (state.standaloneAsrReady) palette.success else palette.inkMuted,
                    fontSize = 12.sp,
                )
            },
        ) {
            asrModels.forEachIndexed { idx, m ->
                if (idx > 0) CittaHairline()
                StandaloneModelRow(model = m, vm = vm)
            }
        }

        CittaSection(
            title = "On-device LLM (llama.cpp)",
            trailing = {
                val llmStatus = when {
                    state.selectedStandaloneLlmId == OnboardingAdvisor.LLM_NONE_ID -> "Rules only"
                    state.standaloneLlmReady -> "Ready"
                    else -> "Optional"
                }
                Text(
                    text = llmStatus,
                    color = if (state.standaloneLlmReady) palette.success else palette.inkMuted,
                    fontSize = 12.sp,
                )
            },
        ) {
            val rulesOnlySelected = state.selectedStandaloneLlmId == OnboardingAdvisor.LLM_NONE_ID
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(if (rulesOnlySelected) palette.surfaceSubtle else palette.surface)
                    .clickable { vm.selectStandaloneModel(OnboardingAdvisor.LLM_NONE_ID) }
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                    Text(
                        text = "Instant rule capture only",
                        color = palette.inkPrimary,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.Medium,
                    )
                    Spacer(Modifier.height(2.dp))
                    Text(
                        text = "0 MB · Deterministic task extraction and FTS5 search with near-zero battery use",
                        color = palette.inkMuted,
                        fontSize = 12.sp,
                    )
                }
                if (rulesOnlySelected) {
                    Text("Active", color = palette.success, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                }
            }
            llmModels.forEach { m ->
                CittaHairline()
                StandaloneModelRow(model = m, vm = vm)
            }
            CittaHairline()
            CittaToggleRow(
                title = "Allow local LLM on battery",
                subtitle = "When off, local LLM refinement runs while charging; deterministic extraction always runs immediately",
                checked = state.allowLlmOnBattery,
                onCheckedChange = { vm.toggleAllowLlmOnBattery(it) },
            )
        }

        CittaSection(
            title = "On-device memory store",
            trailing = { Text("SQLite WAL + FTS5", color = palette.success, fontSize = 12.sp) },
        ) {
            Text(
                text = "100% offline SQLite WAL database with FTS5 German umlaut folding, claim verification, prompt-injection quarantine, and PDF/Markdown/Text episode export. Zero server required.",
                color = palette.inkSecondary,
                fontSize = 13.sp,
                lineHeight = 19.sp,
                modifier = Modifier.padding(14.dp),
            )
        }
        return
    }

    DirectModelPickerSections(state = state, vm = vm, showInstallButtons = true)

    CittaSection(
        title = "Memory backends",
        trailing = { Text("SQLite active", color = palette.inkMuted, fontSize = 12.sp) },
    ) {
        CittaToggleRow(
            title = "Hindsight",
            subtitle = "Temporal knowledge-graph sidecar",
            checked = state.hindsightEnabled,
            onCheckedChange = {
                vm.updateMemoryBackends(it, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
            },
        )
        CittaHairline()
        CittaToggleRow(
            title = "Qdrant",
            subtitle = "External vector collection sync",
            checked = state.qdrantEnabled,
            onCheckedChange = {
                vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, it, state.qdrantUrl, state.webhookEnabled, state.webhookUrl)
            },
        )
        CittaHairline()
        CittaToggleRow(
            title = "Signed webhook",
            subtitle = "HMAC-SHA256 JSON delivery to your own endpoint",
            checked = state.webhookEnabled,
            onCheckedChange = {
                vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, it, state.webhookUrl)
            },
        )
        CittaHairline()
        Box(modifier = Modifier.padding(14.dp)) {
            CittaPrimaryButton(
                text = "Save node configuration",
                onClick = { vm.saveSettingsToNode() },
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun StandaloneModelRow(
    model: StandaloneModelUiItem,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(if (model.selected && model.installed) palette.surfaceSubtle else palette.surface)
            .padding(horizontal = 14.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                Text(model.displayName, color = palette.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                Spacer(Modifier.height(2.dp))
                Text("${model.description} · ~${model.totalSizeMb} MB", color = palette.inkMuted, fontSize = 12.sp)
            }
            if (model.installed && model.selected) {
                Text("Active", color = palette.success, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            when {
                model.downloading -> {
                    CittaSecondaryButton(
                        text = "Downloading ${model.progressPct}%...",
                        onClick = {},
                        enabled = false,
                        modifier = Modifier.weight(1f),
                    )
                }

                !model.installed -> {
                    CittaPrimaryButton(
                        text = "Download (${model.totalSizeMb} MB)",
                        onClick = { vm.downloadStandaloneModel(model.id) },
                        modifier = Modifier.weight(1f),
                    )
                }

                else -> {
                    if (!model.selected) {
                        CittaPrimaryButton(
                            text = "Use",
                            onClick = { vm.selectStandaloneModel(model.id) },
                            modifier = Modifier.weight(1f),
                        )
                    }
                    CittaSecondaryButton(
                        text = "Delete",
                        onClick = { vm.deleteStandaloneModel(model.id) },
                        destructive = true,
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }
    }
}

@Composable
private fun NodeSettingsTab(state: CittaUiState, vm: CittaViewModel) {
    val palette = LocalCittaPalette.current
    var ownerDraft by remember(state.ownerName) { mutableStateOf(state.ownerName) }

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Appearance", color = palette.inkSecondary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
        ThemePickerList(selectedId = state.themeId, onSelect = { vm.selectTheme(it) })
    }

    CittaSection(title = "Operating mode") {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            CittaSegmentedControl(
                options = listOf("standalone", "companion"),
                selected = if (state.isStandaloneMode) "standalone" else "companion",
                labelOf = { if (it == "standalone") "Standalone On-Device" else "Paired Citta Node" },
                onSelect = { vm.switchOperatingMode(it == "standalone") },
            )
            Text(
                text = if (state.isStandaloneMode) {
                    "Everything stays on your phone (SQLite FTS5 + on-device sherpa-onnx & llama.cpp). Works in airplane mode."
                } else {
                    "Connects over LAN or Tailscale HTTPS to your self-hosted Docker Citta Node."
                },
                color = palette.inkMuted,
                fontSize = 12.sp,
                lineHeight = 18.sp,
            )
        }
        if (state.isStandaloneMode) {
            CittaHairline()
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                CittaFlatInput(
                    label = "Owner name (for task attribution)",
                    value = ownerDraft,
                    onValueChange = { ownerDraft = it },
                    placeholder = "Owner",
                )
                CittaSecondaryButton(
                    text = "Save owner name",
                    onClick = { vm.saveStandaloneOwnerName(ownerDraft) },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }

    CittaSection(title = "Connection") {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(
                text = state.activeEndpoint.ifBlank { "Not paired" },
                color = palette.inkPrimary,
                fontSize = 13.sp,
                fontFamily = FontFamily.Monospace,
            )
            Text(
                text = "LAN: ${state.lanUrl.ifBlank { "none" }}",
                color = palette.inkMuted,
                fontSize = 12.sp,
            )
            Text(
                text = "Tailscale: ${state.tailscaleUrl.ifBlank { "none" }}",
                color = palette.inkMuted,
                fontSize = 12.sp,
            )
        }
        CittaHairline()
        Row(
            modifier = Modifier.fillMaxWidth().padding(14.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            CittaSecondaryButton(
                text = "Setup wizard",
                onClick = { vm.reopenSetupWizard() },
                modifier = Modifier.weight(1f),
            )
            CittaSecondaryButton(
                text = "Export markdown",
                onClick = { vm.exportMarkdownPreview() },
                modifier = Modifier.weight(1f),
            )
        }
        if (state.isPaired) {
            CittaHairline()
            Box(modifier = Modifier.padding(14.dp)) {
                CittaSecondaryButton(
                    text = "Unpair device",
                    onClick = { vm.unpairNode() },
                    destructive = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
        state.lastExportPreview?.let { preview ->
            CittaHairline()
            Text(
                text = preview.take(600),
                color = palette.inkSecondary,
                fontSize = 12.sp,
                fontFamily = FontFamily.Monospace,
                modifier = Modifier.padding(14.dp),
            )
        }
    }

    CittaSection(
        title = "App updates",
        trailing = {
            Text(
                text = "v${BuildConfig.VERSION_NAME}",
                color = palette.inkMuted,
                fontSize = 12.sp,
                fontFamily = FontFamily.Monospace,
            )
        },
    ) {
        CittaToggleRow(
            title = "Check GitHub Releases daily",
            subtitle = "Node version checks always run locally over LAN/Tailscale",
            checked = state.autoCheckUpdates,
            onCheckedChange = { vm.toggleAutoCheckUpdates(it) },
        )
        CittaHairline()
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            CittaSecondaryButton(
                text = if (state.isCheckingUpdates) "Checking..." else "Check for updates",
                onClick = { vm.checkForUpdates(manual = true) },
                modifier = Modifier.fillMaxWidth(),
            )
            state.updateCheckNote?.let { note ->
                Text(
                    text = note,
                    color = palette.inkSecondary,
                    fontSize = 12.sp,
                )
            }
        }
    }

    CittaSection(title = "About") {
        Text(
            text = "Citta ${BuildConfig.VERSION_NAME} under Apache License 2.0. Independent clean-room interoperability for Based Hardware Omi CV1 hardware and open-weight speech and language runtimes.",
            color = palette.inkMuted,
            fontSize = 12.sp,
            lineHeight = 18.sp,
            modifier = Modifier.padding(14.dp),
        )
    }
}

@Composable
private fun CittaUpdateBanner(
    update: AppUpdateInfo,
    onDownload: () -> Unit,
    onDismiss: () -> Unit,
) {
    val palette = LocalCittaPalette.current
    val sourceLabel = if (update.source == "node") "Citta Node" else "GitHub Releases"
    CittaSection(
        title = "Update available: v${update.latestVersion}",
        trailing = {
            Text(
                text = sourceLabel,
                color = palette.accent,
                fontSize = 11.sp,
                fontWeight = FontWeight.Medium,
            )
        },
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                text = "Installed v${BuildConfig.VERSION_NAME}. A newer Citta APK is available.",
                color = palette.inkSecondary,
                fontSize = 13.sp,
                lineHeight = 18.sp,
            )
            if (update.releaseNotes.isNotBlank()) {
                Text(
                    text = update.releaseNotes,
                    color = palette.inkMuted,
                    fontSize = 12.sp,
                    lineHeight = 17.sp,
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                CittaPrimaryButton(
                    text = "Download APK",
                    onClick = onDownload,
                    modifier = Modifier.weight(1f),
                )
                CittaSecondaryButton(
                    text = "Later",
                    onClick = onDismiss,
                )
            }
        }
    }
}
