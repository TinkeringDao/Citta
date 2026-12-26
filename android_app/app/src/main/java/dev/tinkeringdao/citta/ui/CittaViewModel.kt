package dev.tinkeringdao.citta.ui

import android.app.ActivityManager
import android.app.Application
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.StatFs
import androidx.core.content.FileProvider
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import java.io.File
import dev.tinkeringdao.citta.BuildConfig
import dev.tinkeringdao.citta.ble.OmiRelayService
import dev.tinkeringdao.citta.data.AppUpdateInfo
import dev.tinkeringdao.citta.data.AppUpdatePolicy
import dev.tinkeringdao.citta.data.CatalogModelDto
import dev.tinkeringdao.citta.data.CittaEndpointPolicy
import dev.tinkeringdao.citta.data.CittaRepository
import dev.tinkeringdao.citta.data.CustodySpoolStore
import dev.tinkeringdao.citta.data.EpisodeDto
import dev.tinkeringdao.citta.data.LocalMemoryStore
import dev.tinkeringdao.citta.data.MemoryBucketDto
import dev.tinkeringdao.citta.data.MemoryGapDto
import dev.tinkeringdao.citta.data.MemoryItemDto
import dev.tinkeringdao.citta.data.SecurePrefs
import dev.tinkeringdao.citta.data.TodoItemDto
import dev.tinkeringdao.citta.data.WaitingOnDto
import dev.tinkeringdao.citta.standalone.OnDeviceModelManager
import dev.tinkeringdao.citta.standalone.StandaloneRuntimeFactory
import dev.tinkeringdao.citta.standalone.StandaloneRuntimeRegistry
import dev.tinkeringdao.citta.theme.CittaThemeId
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

enum class MainTab(val label: String) {
    MIND("Mind"),
    TASKS("Tasks"),
    EXPLORE("Explore"),
    MODELS("Models"),
    SETTINGS("Settings"),
}

data class ExplorerSandboxResult(
    val featureId: String,
    val title: String,
    val summary: String,
    val details: List<String>,
    val isLiveNode: Boolean,
)

enum class OnboardingPath {
    STANDALONE,
    SERVER,
    EXPLORE,
}

data class DeviceHardwareProfile(
    val totalRamMb: Long,
    val availableStorageMb: Long,
)

data class HardwareRecommendation(
    val recommendedLlmId: String,
    val headline: String,
    val canRunCompactLlm: Boolean,
    val canRunExtendedLlm: Boolean,
)

object OnboardingAdvisor {
    const val LLM_NONE_ID: String = "none"

    fun detectHardwareProfile(context: Context): DeviceHardwareProfile {
        val ramMb = runCatching {
            val am = context.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
            val memInfo = ActivityManager.MemoryInfo()
            if (am != null) {
                am.getMemoryInfo(memInfo)
                (memInfo.totalMem / (1024L * 1024L)).coerceAtLeast(1024L)
            } else {
                6144L
            }
        }.getOrDefault(6144L)

        val freeMb = runCatching {
            val stat = StatFs(context.filesDir.absolutePath)
            (stat.availableBytes / (1024L * 1024L)).coerceAtLeast(0L)
        }.getOrDefault(16384L)

        return DeviceHardwareProfile(totalRamMb = ramMb, availableStorageMb = freeMb)
    }

    fun hasStorageForModel(profile: DeviceHardwareProfile, modelSizeMb: Int): Boolean =
        profile.availableStorageMb >= modelSizeMb.toLong() + 512L

    fun recommend(profile: DeviceHardwareProfile): HardwareRecommendation = when {
        profile.totalRamMb < 4_800L || profile.availableStorageMb < 2_000L -> HardwareRecommendation(
            recommendedLlmId = LLM_NONE_ID,
            headline = "Instant rule capture fits this phone's memory best",
            canRunCompactLlm = false,
            canRunExtendedLlm = false,
        )

        profile.totalRamMb < 7_500L -> HardwareRecommendation(
            recommendedLlmId = OnDeviceModelManager.GEMMA_3_1B_ID,
            headline = "Ready for offline speech and compact 1B local AI",
            canRunCompactLlm = hasStorageForModel(profile, 810),
            canRunExtendedLlm = false,
        )

        else -> HardwareRecommendation(
            recommendedLlmId = OnDeviceModelManager.GEMMA_3_1B_ID,
            headline = "Ready for offline speech and compact or extended local AI",
            canRunCompactLlm = hasStorageForModel(profile, 810),
            canRunExtendedLlm = hasStorageForModel(profile, 3200),
        )
    }
}

data class StandaloneModelUiItem(
    val id: String,
    val stage: String,
    val displayName: String,
    val description: String,
    val totalSizeMb: Int,
    val installed: Boolean,
    val selected: Boolean,
    val downloading: Boolean = false,
    val progressPct: Int = 0,
)

data class CittaUiState(
    val themeId: CittaThemeId = CittaThemeId.OLED_MATTE,
    val showOnboarding: Boolean = true,
    val onboardingPath: OnboardingPath = if (StandaloneRuntimeFactory.nativeEnginesAvailable) {
        OnboardingPath.STANDALONE
    } else {
        OnboardingPath.SERVER
    },
    val onboardingStep: Int = 0, // STANDALONE: 0..3; SERVER: 0..4
    val deviceProfile: DeviceHardwareProfile = DeviceHardwareProfile(6144L, 16384L),
    val activeTab: MainTab = MainTab.MIND,
    val isPaired: Boolean = false,
    val isStandaloneMode: Boolean = false,
    val isOfflineExplorerMode: Boolean = false,
    val isConnected: Boolean = false,
    val statusLabel: String = "Unpaired",
    val activeEndpoint: String = "",
    val lanUrl: String = "",
    val tailscaleUrl: String = "",
    val ownerName: String = "Owner",
    val nodeName: String = "Citta Node",
    val omiRelayRunning: Boolean = false,
    val omiConnected: Boolean = false,
    val omiSyncing: Boolean = false,
    val omiDeviceName: String = "Omi CV1",
    val omiFirmwareRev: String = "",
    val omiRingUnread: Long = 0L,
    val omiSpooledBatches: Int = 0,
    val omiStatusNote: String = "Standby",
    val pendantBattery: Int? = null,
    val pendantCharging: Boolean = false,

    // Modular Model & Memory State (user-choosable per stage)
    val selectedAsrId: String = "parakeet-tdt-0.6b-v3-int8",
    val indicAsrEnabled: Boolean = false,
    val selectedIndicLang: String = "ml",
    val translationEnabled: Boolean = false,
    val selectedLlmMode: String = "local", // local | byok
    val selectedLlmModelId: String = "gemma-4-e2b-q4",
    val byokBaseUrl: String = "",
    val byokModelName: String = "",
    val byokApiKeyInput: String = "",
    val hindsightEnabled: Boolean = false,
    val hindsightEndpoint: String = "",
    val qdrantEnabled: Boolean = false,
    val qdrantUrl: String = "",
    val webhookEnabled: Boolean = false,
    val webhookUrl: String = "",
    val catalogModels: List<CatalogModelDto> = DEFAULT_MODELS,

    // On-Device Standalone Runtime & Model State
    val nativeStandaloneAvailable: Boolean = StandaloneRuntimeFactory.nativeEnginesAvailable,
    val standaloneAsrReady: Boolean = false,
    val standaloneLlmReady: Boolean = false,
    val allowLlmOnBattery: Boolean = false,
    val selectedStandaloneAsrId: String = OnDeviceModelManager.PARAKEET_V3_ID,
    val selectedStandaloneLlmId: String = OnDeviceModelManager.GEMMA_3_1B_ID,
    val standaloneModels: List<StandaloneModelUiItem> = emptyList(),

    // Live Data
    val memories: List<MemoryItemDto> = emptyList(),
    val timelineWindow: String = "6h",
    val memoryBuckets: List<MemoryBucketDto> = emptyList(),
    val memoryGaps: List<MemoryGapDto> = emptyList(),
    val episodes: List<EpisodeDto> = emptyList(),
    val todos: List<TodoItemDto> = emptyList(),
    val waitingOn: List<WaitingOnDto> = emptyList(),
    val askQuery: String = "",
    val askAnswer: String = "",

    // Interactive Explorer Sandbox
    val activeExplorerFeature: String = "wake_command",
    val explorerSampleInput: String = "Hey Citta, remind me to renew the passport next Tuesday",
    val explorerResult: ExplorerSandboxResult? = null,

    // Feedback & App Updates
    val bannerMessage: String? = null,
    val isBusy: Boolean = false,
    val lastExportPreview: String? = null,
    val availableUpdate: AppUpdateInfo? = null,
    val autoCheckUpdates: Boolean = true,
    val isCheckingUpdates: Boolean = false,
    val updateCheckNote: String? = null,
) {
    companion object {
        val DEFAULT_MODELS = listOf(
            CatalogModelDto("parakeet-tdt-0.6b-v3-int8", "asr", "NVIDIA Parakeet-TDT 0.6B v3 (INT8)", "25 European languages on CPU", 640, 2, "CC-BY-4.0", recommended = true),
            CatalogModelDto("faster-whisper-small", "asr", "Whisper Small (INT8)", "99 languages fallback ASR", 480, 2, "MIT"),
            CatalogModelDto("indicconformer-600m-rnnt", "indic_asr", "AI4Bharat IndicConformer 600M RNNT", "22 Indian languages via 0.7 MB adapters", 2400, 4, "MIT", recommended = true),
            CatalogModelDto("indictrans2-200m-int8", "translation", "AI4Bharat IndicTrans2 200M INT8", "Offline Indic → English translation", 260, 1, "MIT"),
            CatalogModelDto("multilingual-e5-small-int8", "embedding", "Multilingual E5 Small (ONNX)", "384-dim semantic vectors for sqlite-vec", 118, 1, "MIT", recommended = true),
            CatalogModelDto("gemma-4-e2b-q4", "llm", "Google Gemma 4 E2B (Q4_0)", "Balanced local CPU extraction & recall", 3200, 6, "Gemma Terms", recommended = true),
            CatalogModelDto("gemma-3-1b-q4", "llm", "Google Gemma 3 1B (Q4_K_M)", "Compact local LLM for 4 GB nodes", 810, 2, "Gemma Terms"),
            CatalogModelDto("qwen3-4b-q4", "llm", "Qwen 3 4B Instruct (Q4_K_M)", "Apache-2.0 local LLM for 8+ GB / GPU", 2500, 6, "Apache-2.0"),
        )
    }
}

class CittaViewModel(application: Application) : AndroidViewModel(application) {
    private val prefs = SecurePrefs(application)
    private val localStore = LocalMemoryStore(application)
    private val standaloneCoordinator = StandaloneRuntimeRegistry.get(application)
    private val modelManager = standaloneCoordinator.modelManager
    private val repo = CittaRepository(tlsPinProvider = { prefs.tlsSpkiPin() })
    private val json = Json { ignoreUnknownKeys = true; coerceInputValues = true }
    private var lastNodeVersion: String? = null
    private var lastNodeReleasesUrl: String? = null
    private var lastGithubUpdate: AppUpdateInfo? = null
    private var activeDownloadingModelId: String? = null
    private var activeDownloadProgressPct: Int = 0
    private val detectedProfile: DeviceHardwareProfile = OnboardingAdvisor.detectHardwareProfile(application).also { prof ->
        if (!prefs.isOnboardingCompleted() &&
            OnboardingAdvisor.recommend(prof).recommendedLlmId == OnboardingAdvisor.LLM_NONE_ID
        ) {
            prefs.saveSelectedStandaloneLlmId(OnboardingAdvisor.LLM_NONE_ID)
        }
    }

    private val _state = MutableStateFlow(
        CittaUiState(
            themeId = prefs.theme(),
            showOnboarding = !prefs.isOnboardingCompleted(),
            onboardingPath = if (
                prefs.isStandaloneMode() ||
                (StandaloneRuntimeFactory.nativeEnginesAvailable && prefs.readDeviceToken().isNullOrBlank())
            ) {
                OnboardingPath.STANDALONE
            } else {
                OnboardingPath.SERVER
            },
            deviceProfile = detectedProfile,
            isPaired = !prefs.readDeviceToken().isNullOrBlank(),
            isStandaloneMode = prefs.isStandaloneMode(),
            ownerName = prefs.ownerName(),
            lanUrl = prefs.lanUrl(),
            tailscaleUrl = prefs.tailscaleUrl(),
            autoCheckUpdates = prefs.isAutoCheckUpdatesEnabled(),
            allowLlmOnBattery = prefs.allowLlmOnBattery(),
            selectedStandaloneAsrId = prefs.selectedStandaloneAsrId(),
            selectedStandaloneLlmId = prefs.selectedStandaloneLlmId(),
        )
    )
    val state: StateFlow<CittaUiState> = _state.asStateFlow()

    init {
        viewModelScope.launch {
            OmiRelayService.state.collect { relay ->
                _state.update { cur ->
                    cur.copy(
                        omiRelayRunning = relay.running,
                        omiConnected = relay.bleConnected,
                        omiSyncing = relay.ringSyncActive,
                        omiDeviceName = relay.deviceName,
                        omiFirmwareRev = relay.firmwareRev,
                        omiRingUnread = relay.ringUnreadRecords,
                        omiSpooledBatches = relay.spooledBatches,
                        omiStatusNote = relay.statusNote,
                        pendantBattery = relay.batteryLevel,
                        pendantCharging = relay.isCharging,
                    )
                }
            }
        }
        viewModelScope.launch {
            standaloneCoordinator.dataVersion.collect { version ->
                if (version > 0L && _state.value.isStandaloneMode) {
                    refreshAll()
                }
            }
        }
        refreshStandaloneModelsState()
        viewModelScope.launch(Dispatchers.IO) {
            val pending = runCatching { CustodySpoolStore(getApplication()).countPending() }.getOrDefault(0)
            if (pending > 0) {
                _state.update { it.copy(omiSpooledBatches = pending) }
            }
        }
        if (_state.value.isPaired || _state.value.isStandaloneMode) {
            refreshAll()
        } else {
            runExplorerFeature("wake_command", _state.value.explorerSampleInput)
        }
        if (prefs.isAutoCheckUpdatesEnabled()) {
            val elapsed = System.currentTimeMillis() - prefs.lastUpdateCheckMs()
            if (elapsed >= AppUpdatePolicy.CHECK_INTERVAL_MS) {
                checkForUpdates(manual = false)
            }
        }
    }

    fun selectTheme(themeId: CittaThemeId) {
        prefs.saveTheme(themeId)
        _state.update { it.copy(themeId = themeId) }
    }

    fun cycleTheme() {
        val all = CittaThemeId.entries
        val next = all[(all.indexOf(_state.value.themeId) + 1) % all.size]
        selectTheme(next)
    }

    fun selectTab(tab: MainTab) {
        _state.update { it.copy(activeTab = tab, bannerMessage = null) }
    }

    fun selectOnboardingPath(path: OnboardingPath) {
        _state.update { it.copy(onboardingPath = path, bannerMessage = null) }
    }

    fun setOnboardingStep(step: Int) {
        val maxIdx = if (_state.value.onboardingPath == OnboardingPath.STANDALONE) 3 else 4
        _state.update { it.copy(onboardingStep = step.coerceIn(0, maxIdx), bannerMessage = null) }
    }

    fun reopenSetupWizard() {
        val preferredPath = if (_state.value.isStandaloneMode) OnboardingPath.STANDALONE else OnboardingPath.SERVER
        _state.update {
            it.copy(
                showOnboarding = true,
                onboardingStep = 0,
                onboardingPath = preferredPath,
                bannerMessage = null,
            )
        }
    }

    fun enterStandaloneMode() {
        prefs.setStandaloneMode(true)
        prefs.setOnboardingCompleted(true)
        _state.update {
            it.copy(
                showOnboarding = false,
                isStandaloneMode = true,
                isOfflineExplorerMode = false,
                isConnected = true,
                statusLabel = "On-Device",
                activeEndpoint = "Local SQLite (On-Device)",
                activeTab = MainTab.MIND,
                bannerMessage = "Standalone Phone Mode active — 100% local SQLite storage with zero server required.",
            )
        }
        refreshAll()
    }

    fun addStandaloneNote(transcript: String) {
        val clean = transcript.trim()
        if (clean.isEmpty()) return
        val owner = _state.value.ownerName.ifBlank { "Owner" }
        viewModelScope.launch {
            _state.update { it.copy(isBusy = true, bannerMessage = null) }
            try {
                standaloneCoordinator.ingestTranscript(
                    transcript = clean,
                    ownerName = owner,
                    source = "phone_standalone",
                )
                _state.update { it.copy(isBusy = false, bannerMessage = "Saved note & extracted action items on-device.") }
                refreshAll()
            } catch (e: Exception) {
                _state.update { it.copy(isBusy = false, bannerMessage = "On-device capture failed: ${e.message}") }
            }
        }
    }

    private fun buildStandaloneModelItems(): List<StandaloneModelUiItem> {
        val selAsr = prefs.selectedStandaloneAsrId()
        val selLlm = prefs.selectedStandaloneLlmId()
        return OnDeviceModelManager.CATALOG.map { spec ->
            val selected = if (spec.stage == "asr") spec.id == selAsr else spec.id == selLlm
            val downloading = activeDownloadingModelId == spec.id
            StandaloneModelUiItem(
                id = spec.id,
                stage = spec.stage,
                displayName = spec.displayName,
                description = spec.description,
                totalSizeMb = spec.totalSizeMb,
                installed = modelManager.isInstalled(spec),
                selected = selected,
                downloading = downloading,
                progressPct = if (downloading) activeDownloadProgressPct else 0,
            )
        }
    }

    fun refreshStandaloneModelsState() {
        viewModelScope.launch(Dispatchers.IO) {
            val items = buildStandaloneModelItems()
            val selAsr = prefs.selectedStandaloneAsrId()
            val selLlm = prefs.selectedStandaloneLlmId()
            _state.update {
                it.copy(
                    standaloneModels = items,
                    selectedStandaloneAsrId = selAsr,
                    selectedStandaloneLlmId = selLlm,
                    standaloneAsrReady = standaloneCoordinator.isAsrReady,
                    standaloneLlmReady = standaloneCoordinator.isLlmReady,
                )
            }
        }
    }

    fun selectStandaloneModel(modelId: String) {
        if (modelId == OnboardingAdvisor.LLM_NONE_ID) {
            prefs.saveSelectedStandaloneLlmId(OnboardingAdvisor.LLM_NONE_ID)
            _state.update {
                it.copy(
                    selectedStandaloneLlmId = OnboardingAdvisor.LLM_NONE_ID,
                    bannerMessage = "Using instant rule capture (0 MB extra RAM).",
                )
            }
            refreshStandaloneModelsState()
            return
        }
        val spec = modelManager.findSpec(modelId) ?: return
        if (spec.stage == "asr") {
            prefs.saveSelectedStandaloneAsrId(spec.id)
            _state.update {
                it.copy(
                    selectedStandaloneAsrId = spec.id,
                    bannerMessage = "Selected speech model: ${spec.displayName}",
                )
            }
        } else {
            prefs.saveSelectedStandaloneLlmId(spec.id)
            _state.update {
                it.copy(
                    selectedStandaloneLlmId = spec.id,
                    bannerMessage = "Selected local AI model: ${spec.displayName}",
                )
            }
        }
        refreshStandaloneModelsState()
    }

    fun downloadStandaloneModel(modelId: String) {
        val spec = modelManager.findSpec(modelId) ?: return
        if (activeDownloadingModelId != null) {
            _state.update { it.copy(bannerMessage = "Wait for the current model download to finish.") }
            return
        }
        activeDownloadingModelId = spec.id
        activeDownloadProgressPct = 0
        refreshStandaloneModelsState()
        viewModelScope.launch {
            _state.update { it.copy(bannerMessage = "Downloading ${spec.displayName} (SHA-256 verified)...") }
            val result = modelManager.downloadModel(spec) { pct ->
                activeDownloadProgressPct = pct
                _state.update { cur ->
                    cur.copy(
                        standaloneModels = cur.standaloneModels.map { item ->
                            if (item.id == spec.id) item.copy(downloading = true, progressPct = pct) else item
                        },
                    )
                }
            }
            activeDownloadingModelId = null
            activeDownloadProgressPct = 0
            if (result.isSuccess) {
                if (spec.stage == "asr") {
                    prefs.saveSelectedStandaloneAsrId(spec.id)
                } else {
                    prefs.saveSelectedStandaloneLlmId(spec.id)
                }
                _state.update { it.copy(bannerMessage = "${spec.displayName} installed and verified.") }
            } else {
                _state.update {
                    it.copy(bannerMessage = "Download failed for ${spec.displayName}: ${result.exceptionOrNull()?.message}")
                }
            }
            refreshStandaloneModelsState()
        }
    }

    fun deleteStandaloneModel(modelId: String) {
        val spec = modelManager.findSpec(modelId) ?: return
        viewModelScope.launch(Dispatchers.IO) {
            modelManager.deleteModel(modelId)
            refreshStandaloneModelsState()
            _state.update { it.copy(bannerMessage = "Removed ${spec.displayName} from device storage.") }
        }
    }

    fun toggleAllowLlmOnBattery(allowed: Boolean) {
        prefs.setAllowLlmOnBattery(allowed)
        _state.update { it.copy(allowLlmOnBattery = allowed) }
    }

    fun saveStandaloneOwnerName(name: String) {
        val clean = name.trim().ifBlank { "Owner" }
        prefs.saveOwnerName(clean)
        _state.update { it.copy(ownerName = clean, bannerMessage = "Owner name saved: $clean") }
    }

    fun switchOperatingMode(standalone: Boolean) {
        if (standalone) {
            enterStandaloneMode()
            return
        }
        prefs.setStandaloneMode(false)
        val hasToken = !prefs.readDeviceToken().isNullOrBlank()
        if (hasToken) {
            _state.update {
                it.copy(
                    isStandaloneMode = false,
                    isPaired = true,
                    statusLabel = "Connecting",
                    bannerMessage = "Switched to Paired Citta Node mode.",
                )
            }
            refreshAll()
        } else {
            _state.update {
                it.copy(
                    isStandaloneMode = false,
                    isPaired = false,
                    isConnected = false,
                    statusLabel = "Unpaired",
                    showOnboarding = true,
                    onboardingStep = 0,
                    bannerMessage = "Pair a Citta Node to use Companion mode.",
                )
            }
        }
    }

    fun enterOfflineExplorerMode() {
        prefs.setOnboardingCompleted(true)
        _state.update {
            it.copy(
                showOnboarding = false,
                isOfflineExplorerMode = true,
                statusLabel = "Explorer",
                activeTab = MainTab.EXPLORE,
                bannerMessage = "Offline Explorer active — pair a Docker Citta Node anytime from Settings.",
            )
        }
        runExplorerFeature("wake_command", _state.value.explorerSampleInput)
    }

    fun handleIncomingPairingUri(rawUri: String) {
        val parsed = CittaEndpointPolicy.parsePairingUri(rawUri) ?: return
        _state.update { it.copy(onboardingPath = OnboardingPath.SERVER) }
        pairNode(parsed.lanUrl, parsed.tailscaleUrl, rawUri)
    }

    fun pairNode(lanInput: String, tailscaleInput: String, rawCodeOrUri: String) {
        val parsed = CittaEndpointPolicy.parsePairingUri(rawCodeOrUri)
        val lan = (parsed?.lanUrl?.ifBlank { lanInput } ?: lanInput).trim().trimEnd('/')
        val ts = (parsed?.tailscaleUrl?.ifBlank { tailscaleInput } ?: tailscaleInput).trim().trimEnd('/')
        val code = (parsed?.code ?: rawCodeOrUri).trim()
        val tlsPin = parsed?.tlsSpkiPin.orEmpty()

        if (lan.isBlank() && ts.isBlank()) {
            _state.update { it.copy(bannerMessage = "Enter a LAN URL, a Tailscale HTTPS URL, or paste a citta://pair URI.") }
            return
        }
        if (lan.isNotBlank() && !CittaEndpointPolicy.isAllowedUrl(lan)) {
            _state.update { it.copy(bannerMessage = "Public hosts require HTTPS. Plain HTTP is only allowed on private LAN / Tailscale IPs.") }
            return
        }
        if (ts.isNotBlank() && !CittaEndpointPolicy.isAllowedUrl(ts)) {
            _state.update { it.copy(bannerMessage = "Tailscale Serve domains (*.ts.net) must use https://.") }
            return
        }
        if (code.length < 10) {
            _state.update { it.copy(bannerMessage = "Enter the one-time pairing code printed in docker compose logs.") }
            return
        }

        viewModelScope.launch {
            _state.update { it.copy(isBusy = true, bannerMessage = null) }
            try {
                val deviceName = "${Build.MANUFACTURER} ${Build.MODEL}".trim().ifBlank { "Citta Android" }
                val (activeBase, claimed) = repo.claimPairing(lan, ts, code, deviceName, tlsSpkiPin = tlsPin)
                prefs.saveDeviceToken(claimed.token)
                prefs.saveEndpoints(lan, ts)
                prefs.saveTlsSpkiPin(tlsPin)
                _state.update {
                    it.copy(
                        isBusy = false,
                        isPaired = true,
                        isOfflineExplorerMode = false,
                        isConnected = true,
                        statusLabel = "Connected",
                        activeEndpoint = activeBase,
                        lanUrl = lan,
                        tailscaleUrl = ts,
                        onboardingPath = OnboardingPath.SERVER,
                        onboardingStep = 2,
                        bannerMessage = "Paired securely with ${activeBase} (Keystore AES-256-GCM token stored).",
                    )
                }
                refreshAll()
            } catch (e: Exception) {
                _state.update { it.copy(isBusy = false, bannerMessage = "Pairing failed: ${e.message}") }
            }
        }
    }

    fun updateIdentityDraft(ownerName: String, nodeName: String) {
        _state.update { it.copy(ownerName = ownerName, nodeName = nodeName) }
    }

    fun selectAsrModel(modelId: String) {
        _state.update { it.copy(selectedAsrId = modelId) }
    }

    fun selectLlmModel(modelId: String) {
        _state.update { it.copy(selectedLlmMode = "local", selectedLlmModelId = modelId) }
    }

    fun setIndicOptions(enabled: Boolean, langCode: String, translationEnabled: Boolean) {
        _state.update {
            it.copy(
                indicAsrEnabled = enabled,
                selectedIndicLang = langCode,
                translationEnabled = translationEnabled,
            )
        }
    }

    fun updateByokConfig(mode: String, baseUrl: String, model: String, apiKey: String) {
        _state.update {
            it.copy(
                selectedLlmMode = mode,
                byokBaseUrl = baseUrl,
                byokModelName = model,
                byokApiKeyInput = apiKey,
            )
        }
    }

    fun updateMemoryBackends(
        hindsightEnabled: Boolean,
        hindsightEndpoint: String,
        qdrantEnabled: Boolean,
        qdrantUrl: String,
        webhookEnabled: Boolean,
        webhookUrl: String,
    ) {
        _state.update {
            it.copy(
                hindsightEnabled = hindsightEnabled,
                hindsightEndpoint = hindsightEndpoint,
                qdrantEnabled = qdrantEnabled,
                qdrantUrl = qdrantUrl,
                webhookEnabled = webhookEnabled,
                webhookUrl = webhookUrl,
            )
        }
    }

    fun finishOnboarding() {
        val cur = _state.value
        when (cur.onboardingPath) {
            OnboardingPath.STANDALONE -> {
                val cleanOwner = cur.ownerName.trim().ifBlank { "Owner" }
                prefs.saveOwnerName(cleanOwner)
                prefs.setStandaloneMode(true)
                prefs.setOnboardingCompleted(true)
                val readyMsg = if (standaloneCoordinator.isAsrReady) {
                    "Standalone mode ready — everything runs on this phone."
                } else {
                    "Standalone notes ready — download a speech model anytime in Models for Omi voice transcription."
                }
                _state.update {
                    it.copy(
                        showOnboarding = false,
                        isStandaloneMode = true,
                        isOfflineExplorerMode = false,
                        isConnected = true,
                        ownerName = cleanOwner,
                        statusLabel = "On-Device",
                        activeEndpoint = "Local SQLite (On-Device)",
                        activeTab = MainTab.MIND,
                        bannerMessage = readyMsg,
                    )
                }
                refreshAll()
            }

            OnboardingPath.EXPLORE -> {
                enterOfflineExplorerMode()
            }

            OnboardingPath.SERVER -> {
                prefs.setStandaloneMode(false)
                prefs.setOnboardingCompleted(true)
                _state.update {
                    it.copy(
                        showOnboarding = false,
                        isStandaloneMode = false,
                        activeTab = MainTab.MIND,
                    )
                }
                if (cur.isPaired) {
                    saveSettingsToNode(markSetupDone = true)
                }
            }
        }
    }

    fun saveSettingsToNode(markSetupDone: Boolean = false) {
        val token = prefs.readDeviceToken() ?: return
        val cur = _state.value
        viewModelScope.launch {
            _state.update { it.copy(isBusy = true, bannerMessage = null) }
            try {
                val patch = buildJsonObject {
                    put("owner_name", cur.ownerName.ifBlank { "Owner" })
                    put("node_name", cur.nodeName.ifBlank { "Citta Node" })
                    if (markSetupDone) put("setup_completed", true)
                    put("asr_model_id", cur.selectedAsrId)
                    put("indic_asr_model_id", if (cur.indicAsrEnabled) "indicconformer-600m-rnnt" else "")
                    put("indic_language", if (cur.indicAsrEnabled) cur.selectedIndicLang else "")
                    put("translation_model_id", if (cur.translationEnabled) "indictrans2-200m-int8" else "")
                    put("llm_mode", cur.selectedLlmMode)
                    put("llm_model_id", cur.selectedLlmModelId)
                    if (cur.selectedLlmMode == "byok") {
                        put("llm_base_url", cur.byokBaseUrl.trim())
                        put("llm_byok_model", cur.byokModelName.trim())
                        if (cur.byokApiKeyInput.isNotBlank()) put("llm_api_key", cur.byokApiKeyInput.trim())
                    }
                    put("hindsight_enabled", cur.hindsightEnabled)
                    put("hindsight_endpoint", cur.hindsightEndpoint.trim())
                    put("qdrant_enabled", cur.qdrantEnabled)
                    put("qdrant_url", cur.qdrantUrl.trim())
                    put("webhook_enabled", cur.webhookEnabled)
                    put("webhook_url", cur.webhookUrl.trim())
                    put("default_theme", cur.themeId.storageKey)
                }
                repo.patchJson(cur.lanUrl, cur.tailscaleUrl, token, "/v1/settings", patch)
                _state.update {
                    it.copy(
                        isBusy = false,
                        byokApiKeyInput = "",
                        bannerMessage = "Node configuration synced securely.",
                    )
                }
                refreshAll()
            } catch (e: Exception) {
                _state.update { it.copy(isBusy = false, bannerMessage = "Settings update failed: ${e.message}") }
            }
        }
    }

    fun triggerModelDownload(modelId: String) {
        val token = prefs.readDeviceToken()
        if (token.isNullOrBlank()) {
            _state.update { it.copy(bannerMessage = "Pair a Citta Node first to download models to /data/models.") }
            return
        }
        val cur = _state.value
        viewModelScope.launch {
            try {
                val body = buildJsonObject {
                    put("model_id", modelId)
                    if (modelId == "indicconformer-600m-rnnt") put("indic_language", cur.selectedIndicLang)
                }
                repo.postJson(cur.lanUrl, cur.tailscaleUrl, token, "/v1/models/download", body)
                _state.update { it.copy(bannerMessage = "Started SHA-256 verified download for $modelId.") }
            } catch (e: Exception) {
                _state.update { it.copy(bannerMessage = "Download request failed: ${e.message}") }
            }
        }
    }

    fun selectTimelineWindow(window: String) {
        _state.update { it.copy(timelineWindow = window) }
        refreshAll()
    }

    fun exportEpisode(episodeId: String, format: String = "pdf", include: String = "both") {
        val cur = _state.value
        val safeFmt = if (format in setOf("pdf", "md", "txt")) format else "pdf"
        val safeInc = if (include in setOf("both", "summary", "transcript")) include else "both"
        val fallbackMime = when (safeFmt) {
            "pdf" -> "application/pdf"
            "txt" -> "text/plain"
            else -> "text/markdown"
        }

        if (cur.isStandaloneMode) {
            viewModelScope.launch {
                _state.update { it.copy(isBusy = true, bannerMessage = null) }
                try {
                    val exported = withContext(Dispatchers.IO) {
                        localStore.exportEpisodeBytes(episodeId, format = safeFmt, include = safeInc)
                    } ?: throw IllegalStateException("Episode not found on device")
                    val (bytes, mime, filename) = exported
                    val app = getApplication<Application>()
                    val outFile = withContext(Dispatchers.IO) {
                        val exportDir = File(app.cacheDir, "exports").apply { mkdirs() }
                        val candidate = File(exportDir, filename)
                        require(candidate.canonicalFile.parentFile == exportDir.canonicalFile) {
                            "Invalid export filename"
                        }
                        candidate.writeBytes(bytes)
                        candidate
                    }
                    val uri = FileProvider.getUriForFile(app, "${app.packageName}.fileprovider", outFile)
                    val shareIntent = Intent(Intent.ACTION_SEND).apply {
                        type = mime
                        putExtra(Intent.EXTRA_STREAM, uri)
                        putExtra(Intent.EXTRA_SUBJECT, filename)
                        clipData = ClipData.newRawUri(filename, uri)
                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }
                    val chooser = Intent.createChooser(shareIntent, "Share Citta export").apply {
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }
                    app.startActivity(chooser)
                    _state.update { it.copy(isBusy = false, bannerMessage = "Exported $filename (100% offline)") }
                } catch (e: Exception) {
                    _state.update { it.copy(isBusy = false, bannerMessage = "Offline export failed: ${e.message}") }
                }
            }
            return
        }

        val token = prefs.readDeviceToken()
        if (token.isNullOrBlank()) {
            _state.update { it.copy(bannerMessage = "Pair a Citta Node or switch to Standalone Mode to export episodes.") }
            return
        }
        viewModelScope.launch {
            _state.update { it.copy(isBusy = true, bannerMessage = null) }
            try {
                val encodedId = Uri.encode(episodeId)
                val (bytes, mime, filename) = repo.downloadExportBytes(
                    lanUrl = cur.lanUrl,
                    tailscaleUrl = cur.tailscaleUrl,
                    token = token,
                    path = "/v1/episodes/$encodedId/export?format=$safeFmt&include=$safeInc",
                    fallbackFilename = "citta_episode.$safeFmt",
                    fallbackMime = fallbackMime,
                )
                val app = getApplication<Application>()
                val outFile = withContext(Dispatchers.IO) {
                    val exportDir = File(app.cacheDir, "exports").apply { mkdirs() }
                    val candidate = File(exportDir, filename)
                    require(candidate.canonicalFile.parentFile == exportDir.canonicalFile) {
                        "Invalid export filename"
                    }
                    candidate.writeBytes(bytes)
                    candidate
                }
                val uri = FileProvider.getUriForFile(app, "${app.packageName}.fileprovider", outFile)
                val shareIntent = Intent(Intent.ACTION_SEND).apply {
                    type = mime
                    putExtra(Intent.EXTRA_STREAM, uri)
                    putExtra(Intent.EXTRA_SUBJECT, filename)
                    clipData = ClipData.newRawUri(filename, uri)
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                val chooser = Intent.createChooser(shareIntent, "Share Citta export").apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                app.startActivity(chooser)
                _state.update { it.copy(isBusy = false, bannerMessage = "Exported $filename") }
            } catch (e: Exception) {
                _state.update { it.copy(isBusy = false, bannerMessage = "Export failed: ${e.message}") }
            }
        }
    }

    private fun bucketForWindow(window: String): Pair<String, String> = when (window) {
        "1h" -> "1h" to "5m"
        "6h" -> "6h" to "15m"
        "24h" -> "24h" to "1h"
        "7d" -> "7d" to "6h"
        else -> "24h" to "1h"
    }

    fun refreshAll() {
        val cur = _state.value
        if (cur.isStandaloneMode) {
            viewModelScope.launch(Dispatchers.IO) {
                val memories = localStore.listMemoriesForWindow(cur.timelineWindow, limit = 100)
                val (buckets, gaps) = localStore.computeTimelineSummary(cur.timelineWindow)
                val episodes = localStore.listEpisodes(limit = 20)
                val todos = localStore.listTodos()
                val waiting = localStore.listWaitingOn()
                val models = buildStandaloneModelItems()
                _state.update {
                    it.copy(
                        isBusy = false,
                        isConnected = true,
                        statusLabel = "On-Device",
                        activeEndpoint = "Local SQLite (On-Device)",
                        memories = memories,
                        memoryBuckets = buckets,
                        memoryGaps = gaps,
                        episodes = episodes,
                        todos = todos,
                        waitingOn = waiting,
                        standaloneModels = models,
                        standaloneAsrReady = standaloneCoordinator.isAsrReady,
                        standaloneLlmReady = standaloneCoordinator.isLlmReady,
                    )
                }
            }
            return
        }
        val token = prefs.readDeviceToken() ?: return
        viewModelScope.launch {
            _state.update { it.copy(isBusy = true) }
            try {
                val (activeBase, statusObj) = repo.getJson(cur.lanUrl, cur.tailscaleUrl, token, "/v1/status")
                val owner = statusObj["owner_name"]?.jsonPrimitive?.content ?: cur.ownerName
                val node = statusObj["node_name"]?.jsonPrimitive?.content ?: cur.nodeName
                lastNodeVersion = statusObj["version"]?.jsonPrimitive?.content
                lastNodeReleasesUrl = statusObj["releases_url"]?.jsonPrimitive?.content
                val resolvedUpdate = resolveVisibleUpdate(ignoreDismissed = false)

                val memPath = if (cur.timelineWindow == "all") {
                    "/v1/memories?limit=100&order=desc"
                } else {
                    "/v1/memories?window=${cur.timelineWindow}&limit=100&order=desc"
                }
                val (sumWin, sumBucket) = bucketForWindow(cur.timelineWindow)
                val (_, memObj) = repo.getJson(cur.lanUrl, cur.tailscaleUrl, token, memPath)
                val sumObj = runCatching {
                    repo.getJson(
                        cur.lanUrl,
                        cur.tailscaleUrl,
                        token,
                        "/v1/memories/summary?window=$sumWin&bucket=$sumBucket",
                    ).second
                }.getOrNull()
                val (_, epObj) = repo.getJson(cur.lanUrl, cur.tailscaleUrl, token, "/v1/episodes?limit=20")
                val (_, tdObj) = repo.getJson(cur.lanUrl, cur.tailscaleUrl, token, "/v1/todos")
                val (_, woObj) = repo.getJson(cur.lanUrl, cur.tailscaleUrl, token, "/v1/waiting-on")
                val (_, catObj) = repo.getJson(cur.lanUrl, cur.tailscaleUrl, token, "/v1/models/catalog")

                val memories = memObj["memories"]?.jsonArray?.map {
                    json.decodeFromJsonElement(MemoryItemDto.serializer(), it)
                }.orEmpty()
                val buckets = sumObj?.get("buckets")?.jsonArray?.map {
                    json.decodeFromJsonElement(MemoryBucketDto.serializer(), it)
                }.orEmpty()
                val gaps = sumObj?.get("gaps")?.jsonArray?.map {
                    json.decodeFromJsonElement(MemoryGapDto.serializer(), it)
                }.orEmpty()
                val episodes = epObj["episodes"]?.jsonArray?.map {
                    json.decodeFromJsonElement(EpisodeDto.serializer(), it)
                }.orEmpty()
                val todos = tdObj["todos"]?.jsonArray?.map {
                    json.decodeFromJsonElement(TodoItemDto.serializer(), it)
                }.orEmpty()
                val waiting = woObj["waiting_on"]?.jsonArray?.map {
                    json.decodeFromJsonElement(WaitingOnDto.serializer(), it)
                }.orEmpty()
                val models = catObj["models"]?.jsonArray?.map {
                    json.decodeFromJsonElement(CatalogModelDto.serializer(), it)
                } ?: cur.catalogModels

                val isTailscale = CittaEndpointPolicy.isTailscaleUrl(activeBase)
                _state.update {
                    it.copy(
                        isBusy = false,
                        isConnected = true,
                        statusLabel = if (isTailscale) "Tailscale" else "Connected",
                        activeEndpoint = activeBase,
                        ownerName = owner,
                        nodeName = node,
                        memories = memories,
                        memoryBuckets = buckets,
                        memoryGaps = gaps,
                        episodes = episodes,
                        todos = todos,
                        waitingOn = waiting,
                        catalogModels = models,
                        availableUpdate = resolvedUpdate,
                    )
                }
            } catch (e: Exception) {
                _state.update {
                    it.copy(
                        isBusy = false,
                        isConnected = false,
                        statusLabel = "Offline",
                        bannerMessage = "Node unreachable: ${e.message}",
                    )
                }
            }
        }
    }

    fun startOmiRelay() {
        val app = getApplication<Application>()
        prefs.setBleRelayEnabled(true)
        val intent = Intent(app, OmiRelayService::class.java).apply {
            action = OmiRelayService.ACTION_START_RELAY
            val savedMac = prefs.pairedOmiMac()
            if (savedMac.isNotBlank()) {
                putExtra(OmiRelayService.EXTRA_DEVICE_MAC, savedMac)
            }
        }
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                app.startForegroundService(intent)
            } else {
                app.startService(intent)
            }
            _state.update { it.copy(bannerMessage = null) }
        }.onFailure { err ->
            _state.update { it.copy(bannerMessage = "Could not start BLE relay: ${err.message}") }
        }
    }

    fun pauseOmiRelay() {
        val app = getApplication<Application>()
        prefs.setBleRelayEnabled(false)
        val intent = Intent(app, OmiRelayService::class.java).apply {
            action = OmiRelayService.ACTION_STOP_RELAY
        }
        runCatching { app.startService(intent) }
        _state.update { it.copy(bannerMessage = "Omi BLE capture paused.") }
    }

    fun onBlePermissionsDenied() {
        _state.update {
            it.copy(
                bannerMessage = "Nearby devices (Bluetooth) permissions are required to scan and connect to Omi CV1.",
            )
        }
    }

    fun triggerOmiSdSync() {
        val cur = _state.value
        if (!cur.omiConnected) {
            _state.update {
                it.copy(bannerMessage = "Connect your Omi CV1 pendant first to sync SD card recordings.")
            }
            return
        }
        val app = getApplication<Application>()
        val intent = Intent(app, OmiRelayService::class.java).apply {
            action = OmiRelayService.ACTION_SYNC_RING_NOW
        }
        runCatching { app.startService(intent) }
        _state.update {
            it.copy(
                bannerMessage = when {
                    cur.isStandaloneMode -> "Draining Omi SD card to local on-device pipeline."
                    cur.isPaired -> "SD card ring catch-up started."
                    else -> "Draining Omi SD card to local phone spool (pair a Citta Node anytime to upload)."
                },
            )
        }
    }

    fun triggerFindPendant() {
        if (!_state.value.omiConnected) {
            _state.update {
                it.copy(bannerMessage = "Connect your Omi CV1 pendant first to send a haptic buzz.")
            }
            return
        }
        val app = getApplication<Application>()
        val intent = Intent(app, OmiRelayService::class.java).apply {
            action = OmiRelayService.ACTION_FIND_PENDANT
        }
        runCatching { app.startService(intent) }
        _state.update { it.copy(bannerMessage = "Haptic buzz sent to Omi pendant.") }
    }

    fun askCitta(question: String) {
        val q = question.trim()
        if (q.isEmpty()) return
        val cur = _state.value
        _state.update { it.copy(askQuery = q) }
        if (cur.isStandaloneMode) {
            viewModelScope.launch {
                val answer = standaloneCoordinator.ask(q)
                _state.update { it.copy(askAnswer = answer) }
            }
            return
        }
        val token = prefs.readDeviceToken()
        if (token.isNullOrBlank()) {
            _state.update {
                it.copy(
                    askAnswer = "Offline Explorer preview: hybrid 4-way RRF combines FTS5 exact match, German umlaut folding, and 384-dim multilingual-e5-small semantic vectors locally on your Citta Node.",
                )
            }
            return
        }
        viewModelScope.launch {
            try {
                val (_, resp) = repo.postJson(
                    cur.lanUrl,
                    cur.tailscaleUrl,
                    token,
                    "/v1/ask",
                    buildJsonObject { put("question", q) },
                )
                _state.update { it.copy(askAnswer = resp["answer"]?.jsonPrimitive?.content ?: "No results.") }
            } catch (e: Exception) {
                _state.update { it.copy(askAnswer = "Recall error: ${e.message}") }
            }
        }
    }

    fun toggleTodoDone(todo: TodoItemDto) {
        val next = if (todo.status == "done") "open" else "done"
        val cur = _state.value
        if (cur.isStandaloneMode) {
            viewModelScope.launch(Dispatchers.IO) {
                localStore.updateTodoStatus(todo.id, next)
                refreshAll()
            }
            return
        }
        val token = prefs.readDeviceToken() ?: return
        viewModelScope.launch {
            try {
                repo.patchJson(
                    cur.lanUrl,
                    cur.tailscaleUrl,
                    token,
                    "/v1/todos/${todo.id}",
                    buildJsonObject { put("status", next) },
                )
                refreshAll()
            } catch (e: Exception) {
                _state.update { it.copy(bannerMessage = "Todo update failed: ${e.message}") }
            }
        }
    }

    fun dismissTodo(todo: TodoItemDto) {
        val cur = _state.value
        if (cur.isStandaloneMode) {
            viewModelScope.launch(Dispatchers.IO) {
                localStore.updateTodoStatus(todo.id, "dismissed")
                _state.update { it.copy(bannerMessage = "Todo dismissed and suppressed for future captures.") }
                refreshAll()
            }
            return
        }
        val token = prefs.readDeviceToken() ?: return
        viewModelScope.launch {
            try {
                repo.patchJson(
                    cur.lanUrl,
                    cur.tailscaleUrl,
                    token,
                    "/v1/todos/${todo.id}",
                    buildJsonObject { put("status", "dismissed") },
                )
                refreshAll()
            } catch (e: Exception) {
                _state.update { it.copy(bannerMessage = "Dismiss failed: ${e.message}") }
            }
        }
    }

    fun runExplorerFeature(featureId: String, sampleInput: String = "") {
        val input = sampleInput.ifBlank {
            when (featureId) {
                "wake_command" -> "Hey Citta, remind me to renew the passport next Tuesday"
                "action_items" -> "Remind me to send the invoice before Friday. Sam promised to send the final CAD drawing."
                "ask_recall" -> "passport renewal"
                else -> ""
            }
        }
        _state.update { it.copy(activeExplorerFeature = featureId, explorerSampleInput = input) }

        val token = prefs.readDeviceToken()
        val cur = _state.value
        if (!token.isNullOrBlank() && cur.isConnected && featureId != "voiceprint_id") {
            viewModelScope.launch {
                try {
                    val (_, obj) = repo.postJson(
                        cur.lanUrl,
                        cur.tailscaleUrl,
                        token,
                        "/v1/sandbox/run",
                        buildJsonObject {
                            put("feature", featureId)
                            put("sample_text", input)
                        },
                    )
                    val expl = obj["explanation"]?.jsonPrimitive?.content.orEmpty()
                    val persisted = obj["persisted"]?.jsonPrimitive?.booleanOrNull ?: false
                    val details = buildList {
                        add("Persisted to live DB: $persisted (100% isolated sandbox)")
                        obj["wake_command"]?.jsonPrimitive?.content?.let { add("Detected wake command: \"$it\"") }
                        obj["extracted_todos"]?.jsonArray?.forEach {
                            val title = it.jsonObject["title"]?.jsonPrimitive?.content.orEmpty()
                            add("Grounded Todo → $title")
                        }
                        obj["todos"]?.jsonArray?.forEach {
                            val title = it.jsonObject["title"]?.jsonPrimitive?.content.orEmpty()
                            add("Owner Todo → $title")
                        }
                        obj["waiting_on"]?.jsonArray?.forEach {
                            val p = it.jsonObject["person"]?.jsonPrimitive?.content.orEmpty()
                            val item = it.jsonObject["item"]?.jsonPrimitive?.content.orEmpty()
                            add("Waiting-On ($p) → $item")
                        }
                        obj["pipeline"]?.jsonArray?.forEach { add("Stage: ${it.jsonPrimitive.content}") }
                        obj["tiers"]?.jsonArray?.forEach {
                            val n = it.jsonObject["name"]?.jsonPrimitive?.content.orEmpty()
                            val d = it.jsonObject["detail"]?.jsonPrimitive?.content.orEmpty()
                            add("$n — $d")
                        }
                        obj["memory_default"]?.jsonPrimitive?.content?.let { add("Default store: $it") }
                    }
                    _state.update {
                        it.copy(
                            explorerResult = ExplorerSandboxResult(
                                featureId = featureId,
                                title = featureTitle(featureId),
                                summary = expl,
                                details = details,
                                isLiveNode = true,
                            )
                        )
                    }
                    return@launch
                } catch (_: Exception) {
                    // Fall through cleanly to local offline preview
                }
            }
        }

        // Local deterministic preview (works even before Docker server is paired!)
        _state.update {
            it.copy(
                explorerResult = localExplorerPreview(featureId, input, cur.ownerName)
            )
        }
    }

    fun exportMarkdownPreview() {
        val cur = _state.value
        if (cur.isStandaloneMode) {
            viewModelScope.launch(Dispatchers.IO) {
                val md = localStore.exportMarkdownArchive()
                _state.update { it.copy(lastExportPreview = md, bannerMessage = "On-device Markdown export generated (${md.length} bytes).") }
            }
            return
        }
        val token = prefs.readDeviceToken()
        if (token.isNullOrBlank()) {
            _state.update {
                it.copy(
                    lastExportPreview = "# Citta Memory Export\n\nPair a Citta Node to export your full Markdown archive with one tap.",
                )
            }
            return
        }
        viewModelScope.launch {
            try {
                val md = repo.getMarkdownExport(cur.lanUrl, cur.tailscaleUrl, token)
                _state.update { it.copy(lastExportPreview = md, bannerMessage = "Markdown export generated (${md.length} bytes).") }
            } catch (e: Exception) {
                _state.update { it.copy(bannerMessage = "Export failed: ${e.message}") }
            }
        }
    }

    fun unpairNode() {
        pauseOmiRelay()
        prefs.setStandaloneMode(false)
        prefs.clearSession()
        _state.update {
            it.copy(
                isPaired = false,
                isStandaloneMode = false,
                isConnected = false,
                statusLabel = "Unpaired",
                showOnboarding = true,
                onboardingStep = 0,
                bannerMessage = "Device session cleared.",
            )
        }
    }

    fun toggleAutoCheckUpdates(enabled: Boolean) {
        prefs.setAutoCheckUpdates(enabled)
        _state.update { it.copy(autoCheckUpdates = enabled) }
        if (enabled) {
            val elapsed = System.currentTimeMillis() - prefs.lastUpdateCheckMs()
            if (elapsed >= AppUpdatePolicy.CHECK_INTERVAL_MS) {
                checkForUpdates(manual = false)
            }
        }
    }

    fun checkForUpdates(manual: Boolean = true) {
        viewModelScope.launch {
            _state.update {
                it.copy(
                    isCheckingUpdates = true,
                    updateCheckNote = if (manual) "Checking for updates..." else it.updateCheckNote,
                )
            }
            val ghUpdate = repo.fetchLatestGitHubRelease(BuildConfig.VERSION_NAME)
            prefs.setLastUpdateCheckMs(System.currentTimeMillis())
            lastGithubUpdate = ghUpdate
            val best = resolveVisibleUpdate(ignoreDismissed = manual)
            _state.update { cur ->
                cur.copy(
                    isCheckingUpdates = false,
                    availableUpdate = best,
                    updateCheckNote = when {
                        best != null -> "Update available: v${best.latestVersion} (installed v${BuildConfig.VERSION_NAME})"
                        manual -> "Up to date (v${BuildConfig.VERSION_NAME})"
                        else -> cur.updateCheckNote
                    },
                )
            }
        }
    }

    fun dismissAvailableUpdate() {
        val ver = _state.value.availableUpdate?.latestVersion ?: return
        prefs.setDismissedUpdateVersion(ver)
        _state.update { it.copy(availableUpdate = null) }
    }

    fun openUpdateDownloadUrl() {
        val rawUrl = _state.value.availableUpdate?.downloadUrl ?: AppUpdatePolicy.RELEASES_PAGE_URL
        val safeUrl = AppUpdatePolicy.sanitizeReleaseUrl(rawUrl)
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(safeUrl)).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        runCatching { getApplication<Application>().startActivity(intent) }
            .onFailure { err ->
                _state.update { it.copy(bannerMessage = "Could not open releases page: ${err.message}") }
            }
    }

    private fun resolveVisibleUpdate(ignoreDismissed: Boolean): AppUpdateInfo? {
        val candidate = AppUpdatePolicy.selectBestUpdate(
            installedVersion = BuildConfig.VERSION_NAME,
            nodeVersion = lastNodeVersion,
            nodeReleaseUrl = lastNodeReleasesUrl,
            githubUpdate = lastGithubUpdate,
        ) ?: return null
        if (!ignoreDismissed && prefs.dismissedUpdateVersion() == candidate.latestVersion) {
            return null
        }
        return candidate
    }

    private fun featureTitle(id: String): String = when (id) {
        "ble_custody" -> "Omi CV1 BLE & 3-Tier SD Custody"
        "voiceprint_id" -> "Voiceprint Speaker ID"
        "wake_command" -> "Voice Wake Commands"
        "ask_recall" -> "Ask Citta Hybrid Recall"
        "action_items" -> "Grounded Todos & Waiting-On"
        "models_memory" -> "Modular Models & Memory Backends"
        else -> id
    }

    private fun localExplorerPreview(id: String, input: String, ownerName: String): ExplorerSandboxResult =
        when (id) {
            "wake_command" -> {
                val cleaned = input.replace(Regex("(?i)^.*citta[,:\\s]+(remind me to\\s+)?"), "").trim()
                ExplorerSandboxResult(
                    featureId = id,
                    title = featureTitle(id),
                    summary = "Speaking \"Hey Citta...\" creates an instant quote-grounded Action Item without cloud round-trips.",
                    details = listOf(
                        "Input: \"$input\"",
                        "Wake trigger matched: Hey Citta",
                        "Grounded Todo ($ownerName) → ${cleaned.ifBlank { "Renew the passport next Tuesday" }}",
                        "Sandbox mode · Zero writes to live database",
                    ),
                    isLiveNode = false,
                )
            }
            "action_items" -> ExplorerSandboxResult(
                featureId = id,
                title = featureTitle(id),
                summary = "Separates commitments you own (Todos) from deliverables owed by someone else (Waiting-On), while blocking TV/podcast background chatter.",
                details = listOf(
                    "Owner Todo ($ownerName) → Send the invoice before Friday",
                    "Waiting-On (Sam) → Final CAD drawing",
                    "Background \"Listening\" speaker guard: active (0 false todos)",
                ),
                isLiveNode = false,
            )
            "ask_recall" -> ExplorerSandboxResult(
                featureId = id,
                title = featureTitle(id),
                summary = "Searches your embedded SQLite store in ~15 ms using 4-way Reciprocal Rank Fusion across 100+ languages.",
                details = listOf(
                    "Query: \"$input\"",
                    "1. FTS5 exact Unicode lexical match",
                    "2. German umlaut-folded FTS match (ä→ae, ö→oe, ü→ue)",
                    "3. 384-dim multilingual-e5-small semantic vector (sqlite-vec)",
                    "4. Temporal validity filter (hides superseded memories)",
                ),
                isLiveNode = false,
            )
            "ble_custody" -> ExplorerSandboxResult(
                featureId = id,
                title = featureTitle(id),
                summary = "Zero-loss capture across Omi CV1 BLE live audio and Gen-3 SD NAND ring custody.",
                details = listOf(
                    "Tier 1 · Live BLE Opus frames (19B10001) while pendant is near your phone",
                    "Tier 2 · SD Card Ring Custody (30295781) buffers walks offline until ACK'd",
                    "Tier 3 · Dual LAN ↔ Tailscale HTTPS failover uploads automatically",
                ),
                isLiveNode = false,
            )
            "voiceprint_id" -> ExplorerSandboxResult(
                featureId = id,
                title = featureTitle(id),
                summary = "Local CAM++ voiceprint embeddings distinguish your voice from other speakers and block background media from creating false todos.",
                details = listOf(
                    "Owner speech attributed directly to $ownerName",
                    "Other speakers tracked cleanly for Waiting-On follow-ups",
                    "TV, podcasts, and background media labeled Listening (0 false todos)",
                ),
                isLiveNode = false,
            )
            else -> ExplorerSandboxResult(
                featureId = id,
                title = featureTitle(id),
                summary = "Every speech, translation, LLM, and memory layer is user-selectable from inside the app.",
                details = listOf(
                    "Default Memory: Embedded SQLite + FTS5 + sqlite-vec (0 extra containers)",
                    "Optional Sinks: Hindsight (--profile hindsight), Qdrant, Signed HMAC Webhook",
                    "External Agents: Built-in authenticated /mcp server for Claude, Cursor, OpenClaw",
                    "Models: Parakeet v3 (25 EU), IndicConformer (22 Indian), Gemma 4 / Qwen 3 / BYOK",
                ),
                isLiveNode = false,
            )
        }
}
