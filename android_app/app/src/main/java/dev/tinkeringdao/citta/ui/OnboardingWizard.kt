package dev.tinkeringdao.citta.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.tinkeringdao.citta.BuildConfig
import dev.tinkeringdao.citta.brand.CittaBrandMark
import dev.tinkeringdao.citta.standalone.OnDeviceModelManager
import dev.tinkeringdao.citta.theme.CittaPalettes
import dev.tinkeringdao.citta.theme.CittaThemeId
import dev.tinkeringdao.citta.theme.LocalCittaPalette
import java.util.Locale

@Composable
fun OnboardingWizard(
    state: CittaUiState,
    vm: CittaViewModel,
    onToggleOmiClick: () -> Unit = {},
) {
    val palette = LocalCittaPalette.current
    val stepTitles = when (state.onboardingPath) {
        OnboardingPath.STANDALONE -> listOf("Choose setup", "Your name", "Speech & AI", "Pendant & look")
        OnboardingPath.SERVER -> listOf("Choose setup", "Connect server", "Identity", "Server models", "Pendant & look")
        OnboardingPath.EXPLORE -> listOf("Choose setup")
    }
    val safeStep = state.onboardingStep.coerceIn(0, stepTitles.lastIndex)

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
        // Minimal brand header + instant theme switcher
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
                val active = idx <= safeStep
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(2.dp)
                        .clip(CircleShape)
                        .background(if (active) palette.inkPrimary else palette.border)
                        .clickable {
                            if (state.onboardingPath != OnboardingPath.EXPLORE) {
                                vm.setOnboardingStep(idx)
                            }
                        },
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
                text = stepTitles[safeStep],
                color = palette.inkSecondary,
                fontSize = 13.sp,
                fontWeight = FontWeight.Medium,
            )
            Text(
                text = "${safeStep + 1} / ${stepTitles.size}",
                color = palette.inkMuted,
                fontSize = 12.sp,
            )
        }

        Spacer(Modifier.height(14.dp))

        state.bannerMessage?.let { msg ->
            CittaInlineBanner(msg)
            Spacer(Modifier.height(16.dp))
        }

        when {
            safeStep == 0 -> ModeChoiceStep(state = state, vm = vm)

            state.onboardingPath == OnboardingPath.STANDALONE -> when (safeStep) {
                1 -> StandaloneIdentityStep(state = state, vm = vm)
                2 -> StandaloneModelsStep(state = state, vm = vm)
                else -> PendantAndThemeStep(state = state, vm = vm, onToggleOmiClick = onToggleOmiClick)
            }

            else -> when (safeStep) {
                1 -> ServerPairStep(
                    state = state,
                    vm = vm,
                    codeInput = codeInput,
                    onCodeChange = { codeInput = it },
                    lanInput = lanInput,
                    onLanChange = { lanInput = it },
                    tsInput = tsInput,
                    onTsChange = { tsInput = it },
                )

                2 -> ServerIdentityStep(state = state, vm = vm)
                3 -> ServerModelsAndMemoryStep(state = state, vm = vm)
                else -> PendantAndThemeStep(state = state, vm = vm, onToggleOmiClick = onToggleOmiClick)
            }
        }

        Spacer(Modifier.height(24.dp))

        if (safeStep == 0) {
            val primaryLabel = when (state.onboardingPath) {
                OnboardingPath.STANDALONE -> "Continue on this phone"
                OnboardingPath.SERVER -> "Continue with home server"
                OnboardingPath.EXPLORE -> "Open sample workspace"
            }
            CittaPrimaryButton(
                text = primaryLabel,
                onClick = {
                    if (state.onboardingPath == OnboardingPath.EXPLORE) {
                        vm.enterOfflineExplorerMode()
                    } else {
                        vm.setOnboardingStep(1)
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            )
        } else {
            val isLast = safeStep == stepTitles.lastIndex
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                CittaSecondaryButton(
                    text = "Back",
                    onClick = { vm.setOnboardingStep(safeStep - 1) },
                    modifier = Modifier.weight(1f),
                )
                if (!isLast) {
                    CittaPrimaryButton(
                        text = "Continue",
                        onClick = { vm.setOnboardingStep(safeStep + 1) },
                        modifier = Modifier.weight(1f),
                    )
                } else {
                    CittaPrimaryButton(
                        text = if (state.onboardingPath == OnboardingPath.STANDALONE) {
                            "Start using Citta"
                        } else {
                            "Finish setup"
                        },
                        onClick = { vm.finishOnboarding() },
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }
    }
}

@Composable
private fun ModeChoiceStep(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current
    val ramGb = state.deviceProfile.totalRamMb / 1024.0
    val freeGb = state.deviceProfile.availableStorageMb / 1024.0
    val hardwareNote = String.format(Locale.US, "This phone: %.1f GB RAM · %.1f GB free", ramGb, freeGb)

    Text(
        text = "Where should your memories live?",
        color = palette.inkPrimary,
        fontSize = 20.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.3).sp,
    )
    Spacer(Modifier.height(6.dp))
    Text(
        text = "Citta has no cloud account or subscription. Pick how you want to use it — you can switch anytime in Settings.",
        color = palette.inkSecondary,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    )
    Spacer(Modifier.height(18.dp))

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(palette.surface)
            .border(1.dp, palette.border, RoundedCornerShape(8.dp)),
    ) {
        LedgerOptionRow(
            title = "On this phone",
            description = "Transcribe speech, extract tasks, and search notes directly on your Android phone. Works in airplane mode with no computer.",
            metaMono = hardwareNote,
            badge = if (state.nativeStandaloneAvailable) "Phone only" else "Companion APK",
            selected = state.onboardingPath == OnboardingPath.STANDALONE,
            onClick = { vm.selectOnboardingPath(OnboardingPath.STANDALONE) },
        )
        CittaHairline()
        LedgerOptionRow(
            title = "On my home server",
            description = "Connect over Wi-Fi or Tailscale to your own Docker Citta server on a PC, Mac, or NAS.",
            metaMono = null,
            badge = "Self-hosted",
            selected = state.onboardingPath == OnboardingPath.SERVER,
            onClick = { vm.selectOnboardingPath(OnboardingPath.SERVER) },
        )
        CittaHairline()
        LedgerOptionRow(
            title = "Explore with sample notes",
            description = "Try spoken reminders, task extraction, and search right now before setting anything up.",
            metaMono = null,
            badge = null,
            selected = state.onboardingPath == OnboardingPath.EXPLORE,
            onClick = { vm.selectOnboardingPath(OnboardingPath.EXPLORE) },
        )
    }
}

@Composable
private fun StandaloneIdentityStep(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current
    val previewOwner = state.ownerName.trim().ifBlank { "you" }

    Text(
        text = "What should Citta call you?",
        color = palette.inkPrimary,
        fontSize = 20.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.3).sp,
    )
    Spacer(Modifier.height(6.dp))
    Text(
        text = "When you make a commitment out loud, Citta puts it on your task list and keeps other people's promises under Waiting on others.",
        color = palette.inkSecondary,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    )
    Spacer(Modifier.height(18.dp))

    CittaFlatInput(
        label = "Your first name",
        value = state.ownerName,
        onValueChange = { vm.updateIdentityDraft(it, state.nodeName) },
        placeholder = "Alex",
    )

    Spacer(Modifier.height(20.dp))

    CittaSection(title = "How commitments are sorted") {
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
            Text(
                text = "Action item for $previewOwner",
                color = palette.inkSecondary,
                fontSize = 12.sp,
                fontWeight = FontWeight.Medium,
            )
            Spacer(Modifier.height(3.dp))
            Text(
                text = "\"Hey Citta, remind me to renew the passport next Tuesday.\"",
                color = palette.inkPrimary,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
        }
        CittaHairline()
        Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
            Text(
                text = "Waiting on Sam",
                color = palette.inkSecondary,
                fontSize = 12.sp,
                fontWeight = FontWeight.Medium,
            )
            Spacer(Modifier.height(3.dp))
            Text(
                text = "\"Sam promised to send the final floor plan.\"",
                color = palette.inkPrimary,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
        }
    }
}

@Composable
private fun StandaloneModelsStep(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current
    val rec = OnboardingAdvisor.recommend(state.deviceProfile)
    val ramGb = state.deviceProfile.totalRamMb / 1024.0
    val freeGb = state.deviceProfile.availableStorageMb / 1024.0
    val asrModels = state.standaloneModels.filter { it.stage == "asr" }
    val llmModels = state.standaloneModels.filter { it.stage == "llm" }

    Text(
        text = "Choose speech and AI for this phone",
        color = palette.inkPrimary,
        fontSize = 20.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.3).sp,
    )
    Spacer(Modifier.height(6.dp))
    Text(
        text = "Models download once directly onto your phone with SHA-256 verification and then run completely offline.",
        color = palette.inkSecondary,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    )
    Spacer(Modifier.height(14.dp))

    // Live phone hardware fit strip
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(6.dp))
            .background(palette.surfaceSubtle)
            .border(1.dp, palette.borderStrong, RoundedCornerShape(6.dp))
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Text(
            text = rec.headline,
            color = palette.inkPrimary,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium,
        )
        Text(
            text = String.format(Locale.US, "%.1f GB RAM · %.1f GB free storage", ramGb, freeGb),
            color = palette.inkMuted,
            fontSize = 12.sp,
            fontFamily = FontFamily.Monospace,
        )
    }

    if (!state.nativeStandaloneAvailable) {
        Spacer(Modifier.height(14.dp))
        CittaSection(title = "Standalone ARM64 APK needed for voice") {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(
                    text = "This install is the lightweight Companion APK (~3.6 MB). Typed notes and Omi SD spooling work here, while on-device speech and local AI require citta-v${BuildConfig.VERSION_NAME}-standalone-arm64.apk.",
                    color = palette.inkSecondary,
                    fontSize = 13.sp,
                    lineHeight = 19.sp,
                )
                CittaSecondaryButton(
                    text = "Get Standalone APK from GitHub Releases",
                    onClick = { vm.openUpdateDownloadUrl() },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }

    Spacer(Modifier.height(18.dp))

    CittaSection(title = "Spoken language") {
        asrModels.forEachIndexed { idx, model ->
            if (idx > 0) CittaHairline()
            val (friendlyTitle, friendlyDesc) = when (model.id) {
                OnDeviceModelManager.PARAKEET_V3_ID ->
                    "English & 24 European languages" to "English, German, French, Spanish, Dutch, Italian, and 19 more · 640 MB"
                OnDeviceModelManager.INDICCONFORMER_ML_ID ->
                    "Malayalam" to "Compact offline Malayalam speech recognition · 138 MB"
                else -> model.displayName to "${model.description} · ${model.totalSizeMb} MB"
            }
            val fitsStorage = OnboardingAdvisor.hasStorageForModel(state.deviceProfile, model.totalSizeMb)
            OnboardingModelRow(
                title = friendlyTitle,
                description = friendlyDesc,
                tag = if (model.id == OnDeviceModelManager.PARAKEET_V3_ID) "Recommended" else null,
                selected = state.selectedStandaloneAsrId == model.id,
                installed = model.installed,
                downloading = model.downloading,
                progressPct = model.progressPct,
                fitsStorage = fitsStorage,
                canDownload = state.nativeStandaloneAvailable,
                onSelect = { vm.selectStandaloneModel(model.id) },
                onDownload = { vm.downloadStandaloneModel(model.id) },
            )
        }
    }

    Spacer(Modifier.height(18.dp))

    CittaSection(title = "Local AI summaries (optional)") {
        LedgerOptionRow(
            title = "Instant rule capture only",
            description = "0 MB · Captures spoken reminders, tasks, and searchable notes with near-zero battery use.",
            metaMono = null,
            badge = if (rec.recommendedLlmId == OnboardingAdvisor.LLM_NONE_ID) "Recommended" else "Built in",
            selected = state.selectedStandaloneLlmId == OnboardingAdvisor.LLM_NONE_ID,
            onClick = { vm.selectStandaloneModel(OnboardingAdvisor.LLM_NONE_ID) },
        )

        llmModels.forEach { model ->
            CittaHairline()
            val (friendlyTitle, friendlyDesc, tag) = when (model.id) {
                OnDeviceModelManager.GEMMA_3_1B_ID -> Triple(
                    "Compact local AI · Gemma 3 1B",
                    "810 MB · Natural episode summaries and synthesized answers.",
                    if (rec.recommendedLlmId == OnDeviceModelManager.GEMMA_3_1B_ID) "Recommended" else "5+ GB RAM",
                )

                OnDeviceModelManager.GEMMA_4_E2B_ID -> Triple(
                    "Extended local AI · Gemma 4 E2B",
                    "3.2 GB · Deeper summaries on 8+ GB RAM phones.",
                    if (rec.canRunExtendedLlm) "Fits this phone" else "Needs 8+ GB RAM",
                )

                else -> Triple(model.displayName, "${model.description} · ${model.totalSizeMb} MB", null)
            }
            val fitsStorage = OnboardingAdvisor.hasStorageForModel(state.deviceProfile, model.totalSizeMb)
            OnboardingModelRow(
                title = friendlyTitle,
                description = friendlyDesc,
                tag = tag,
                selected = state.selectedStandaloneLlmId == model.id,
                installed = model.installed,
                downloading = model.downloading,
                progressPct = model.progressPct,
                fitsStorage = fitsStorage,
                canDownload = state.nativeStandaloneAvailable,
                onSelect = { vm.selectStandaloneModel(model.id) },
                onDownload = { vm.downloadStandaloneModel(model.id) },
            )
        }

        CittaHairline()
        CittaToggleRow(
            title = "Run local AI only while charging",
            subtitle = "Protects daytime battery; instant task capture always runs",
            checked = !state.allowLlmOnBattery,
            onCheckedChange = { vm.toggleAllowLlmOnBattery(!it) },
        )
    }

    Spacer(Modifier.height(10.dp))
    Text(
        text = "On mobile data? You can skip downloading now and install models anytime in the Models tab.",
        color = palette.inkMuted,
        fontSize = 12.sp,
        lineHeight = 17.sp,
    )
}

@Composable
private fun PendantAndThemeStep(
    state: CittaUiState,
    vm: CittaViewModel,
    onToggleOmiClick: () -> Unit,
) {
    val palette = LocalCittaPalette.current

    Text(
        text = "Connect your Omi pendant and pick a look",
        color = palette.inkPrimary,
        fontSize = 20.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.3).sp,
    )
    Spacer(Modifier.height(6.dp))
    Text(
        text = "Both are optional right now — you can pair your pendant or switch palettes anytime.",
        color = palette.inkSecondary,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    )
    Spacer(Modifier.height(18.dp))

    CittaSection(
        title = "Omi CV1 pendant",
        trailing = {
            val statusText = when {
                state.omiConnected -> state.pendantBattery?.let { "Connected · $it%" } ?: "Connected"
                state.omiRelayRunning -> "Scanning"
                else -> "Optional"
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
            val statusDetail = when {
                state.omiConnected -> {
                    val fw = state.omiFirmwareRev.takeIf { it.isNotBlank() }?.let { " (FW $it)" }.orEmpty()
                    "Omi pendant connected$fw and ready to stream voice and sync SD recordings."
                }
                state.omiRelayRunning -> state.omiStatusNote
                else -> "Turn on your Omi CV1 pendant nearby and grant Bluetooth permission so Citta can stream live audio and pull offline SD recordings."
            }
            Text(
                text = statusDetail,
                color = palette.inkSecondary,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            CittaSecondaryButton(
                text = if (state.omiConnected || state.omiRelayRunning) "Pause Bluetooth scan" else "Connect Omi pendant",
                onClick = onToggleOmiClick,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }

    Spacer(Modifier.height(20.dp))
    Text(
        text = "Appearance",
        color = palette.inkSecondary,
        fontSize = 13.sp,
        fontWeight = FontWeight.Medium,
    )
    Spacer(Modifier.height(8.dp))
    ThemePickerList(selectedId = state.themeId, onSelect = { vm.selectTheme(it) })
}

@Composable
private fun ServerPairStep(
    state: CittaUiState,
    vm: CittaViewModel,
    codeInput: String,
    onCodeChange: (String) -> Unit,
    lanInput: String,
    onLanChange: (String) -> Unit,
    tsInput: String,
    onTsChange: (String) -> Unit,
) {
    val palette = LocalCittaPalette.current

    Text(
        text = "Connect to your Citta server",
        color = palette.inkPrimary,
        fontSize = 20.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.3).sp,
    )
    Spacer(Modifier.height(6.dp))
    Text(
        text = "Start your Citta server with docker compose up -d, then paste the pairing URI printed in the logs or enter your address.",
        color = palette.inkSecondary,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    )
    Spacer(Modifier.height(18.dp))

    CittaFlatInput(
        label = "Pairing link or code",
        value = codeInput,
        onValueChange = onCodeChange,
        placeholder = "citta://pair?v=1&code=...",
    )
    Spacer(Modifier.height(12.dp))
    CittaFlatInput(
        label = "Local Wi-Fi address (optional)",
        value = lanInput,
        onValueChange = onLanChange,
        placeholder = "http://citta.local:8000",
    )
    Spacer(Modifier.height(12.dp))
    CittaFlatInput(
        label = "Tailscale HTTPS address (recommended)",
        value = tsInput,
        onValueChange = onTsChange,
        placeholder = "https://citta.tailnet.ts.net",
    )
    Spacer(Modifier.height(18.dp))

    CittaPrimaryButton(
        text = if (state.isBusy) "Pairing..." else "Pair with server",
        onClick = { vm.pairNode(lanInput, tsInput, codeInput) },
        enabled = !state.isBusy,
        modifier = Modifier.fillMaxWidth(),
    )
    Spacer(Modifier.height(10.dp))
    CittaSecondaryButton(
        text = "Skip pairing for now",
        onClick = { vm.setOnboardingStep(2) },
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun ServerIdentityStep(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current

    Text(
        text = "Name yourself and your server",
        color = palette.inkPrimary,
        fontSize = 20.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.3).sp,
    )
    Spacer(Modifier.height(6.dp))
    Text(
        text = "Used to attribute your voice from your Omi pendant and assign personal action items.",
        color = palette.inkSecondary,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    )
    Spacer(Modifier.height(18.dp))

    CittaFlatInput(
        label = "Your first name",
        value = state.ownerName,
        onValueChange = { vm.updateIdentityDraft(it, state.nodeName) },
        placeholder = "Alex",
    )
    Spacer(Modifier.height(12.dp))
    CittaFlatInput(
        label = "Server name",
        value = state.nodeName,
        onValueChange = { vm.updateIdentityDraft(state.ownerName, it) },
        placeholder = "Citta Node",
    )
}

@Composable
private fun ServerModelsAndMemoryStep(
    state: CittaUiState,
    vm: CittaViewModel,
) {
    val palette = LocalCittaPalette.current

    Text(
        text = "Server speech, AI, and memory",
        color = palette.inkPrimary,
        fontSize = 20.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.3).sp,
    )
    Spacer(Modifier.height(6.dp))
    Text(
        text = "Pick your speech and language models for your Citta server. Embedded SQLite with FTS5 and semantic search runs locally by default.",
        color = palette.inkSecondary,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    )
    Spacer(Modifier.height(16.dp))

    DirectModelPickerSections(state = state, vm = vm, showInstallButtons = false)

    Spacer(Modifier.height(20.dp))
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
                CittaFlatInput(
                    "Hindsight endpoint",
                    state.hindsightEndpoint,
                    { vm.updateMemoryBackends(true, it, state.qdrantEnabled, state.qdrantUrl, state.webhookEnabled, state.webhookUrl) },
                    "http://citta-hindsight:8888",
                )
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
                CittaFlatInput(
                    "Qdrant URL",
                    state.qdrantUrl,
                    { vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, true, it, state.webhookEnabled, state.webhookUrl) },
                    "http://citta-qdrant:6333",
                )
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
                CittaFlatInput(
                    "Webhook HTTPS URL",
                    state.webhookUrl,
                    { vm.updateMemoryBackends(state.hindsightEnabled, state.hindsightEndpoint, state.qdrantEnabled, state.qdrantUrl, true, it) },
                    "https://hooks.example.com/citta",
                )
            }
        }
    }
}

@Composable
private fun LedgerOptionRow(
    title: String,
    description: String,
    metaMono: String?,
    badge: String?,
    selected: Boolean,
    onClick: () -> Unit,
) {
    val palette = LocalCittaPalette.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .height(IntrinsicSize.Min)
            .background(if (selected) palette.surfaceSubtle else palette.surface)
            .clickable(onClick = onClick),
    ) {
        Box(
            modifier = Modifier
                .width(2.dp)
                .fillMaxHeight()
                .background(if (selected) palette.accent else Color.Transparent),
        )
        Column(
            modifier = Modifier
                .weight(1f)
                .padding(horizontal = 14.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = title,
                    color = palette.inkPrimary,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Medium,
                    modifier = Modifier.weight(1f).padding(end = 8.dp),
                )
                if (badge != null) {
                    Text(
                        text = badge,
                        color = if (selected) palette.inkPrimary else palette.inkMuted,
                        fontSize = 11.sp,
                        fontWeight = if (selected) FontWeight.Medium else FontWeight.Normal,
                    )
                } else if (selected) {
                    Icon(
                        imageVector = Icons.Outlined.Check,
                        contentDescription = "Selected",
                        tint = palette.inkPrimary,
                        modifier = Modifier.size(16.dp),
                    )
                }
            }
            Text(
                text = description,
                color = palette.inkSecondary,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            if (!metaMono.isNullOrBlank()) {
                Spacer(Modifier.height(2.dp))
                Text(
                    text = metaMono,
                    color = palette.inkMuted,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                )
            }
        }
    }
}

@Composable
private fun OnboardingModelRow(
    title: String,
    description: String,
    tag: String?,
    selected: Boolean,
    installed: Boolean,
    downloading: Boolean,
    progressPct: Int,
    fitsStorage: Boolean,
    canDownload: Boolean,
    onSelect: () -> Unit,
    onDownload: () -> Unit,
) {
    val palette = LocalCittaPalette.current
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(if (selected) palette.surfaceSubtle else palette.surface)
            .clickable(onClick = onSelect),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .height(IntrinsicSize.Min),
        ) {
            Box(
                modifier = Modifier
                    .width(2.dp)
                    .fillMaxHeight()
                    .background(if (selected) palette.accent else Color.Transparent),
            )
            Column(
                modifier = Modifier
                    .weight(1f)
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = title,
                        color = palette.inkPrimary,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.Medium,
                        modifier = Modifier.weight(1f).padding(end = 8.dp),
                    )
                    val statusLabel = when {
                        installed -> "Installed"
                        downloading -> "$progressPct%"
                        !fitsStorage -> "Low storage"
                        tag != null -> tag
                        else -> null
                    }
                    if (statusLabel != null) {
                        val statusColor = when {
                            installed -> palette.success
                            !fitsStorage -> palette.warning
                            downloading -> palette.inkPrimary
                            else -> palette.inkMuted
                        }
                        Text(
                            text = statusLabel,
                            color = statusColor,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Medium,
                        )
                    }
                }
                Text(
                    text = description,
                    color = palette.inkSecondary,
                    fontSize = 12.sp,
                    lineHeight = 17.sp,
                )
                if (canDownload && !installed && !downloading && fitsStorage) {
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(4.dp))
                            .border(1.dp, palette.borderStrong, RoundedCornerShape(4.dp))
                            .clickable(onClick = onDownload)
                            .padding(horizontal = 10.dp, vertical = 6.dp),
                    ) {
                        Text(
                            text = "Download now",
                            color = palette.inkPrimary,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Medium,
                        )
                    }
                }
            }
        }
        if (downloading) {
            val fraction = (progressPct.coerceIn(0, 100) / 100f)
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(2.dp)
                    .background(palette.border),
            ) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth(fraction)
                        .height(2.dp)
                        .background(palette.accent),
                )
            }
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
