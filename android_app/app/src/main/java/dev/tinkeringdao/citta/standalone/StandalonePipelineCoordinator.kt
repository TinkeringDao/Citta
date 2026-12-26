package dev.tinkeringdao.citta.standalone

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import dev.tinkeringdao.citta.data.EpisodeDto
import dev.tinkeringdao.citta.data.LocalMemoryStore
import dev.tinkeringdao.citta.data.SecurePrefs
import dev.tinkeringdao.citta.data.SpooledRingBatch
import dev.tinkeringdao.citta.proto.OmiProtocolCore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import java.time.Instant
import java.util.Base64

/**
 * End-to-end on-device pipeline coordinator for Standalone Phone Mode:
 *   Omi BLE Opus / 444B SD Ring Batch
 *     -> MediaCodec Opus-to-PCM 16 kHz
 *     -> Silero VAD + sherpa-onnx ASR ([OnDeviceAsrEngine])
 *     -> Deterministic Extraction + optional llama.cpp LLM ([OnDeviceLlmEngine])
 *     -> Claim Verifier + Injection Quarantine + Dismissed-Todo Suppression ([OnDeviceExtractor])
 *     -> Local WAL SQLite + FTS5 Store ([LocalMemoryStore])
 *
 * All collaborators are constructor-injectable for hermetic Robolectric end-to-end tests.
 */
class StandalonePipelineCoordinator(
    private val localStore: LocalMemoryStore,
    val modelManager: OnDeviceModelManager,
    private val asrEngine: OnDeviceAsrEngine?,
    private val llmEngine: OnDeviceLlmEngine?,
    private val opusToPcmDecoder: (List<ByteArray>) -> FloatArray = { frames ->
        OmiOpusDecoder().use { it.decodeFrames(frames) }
    },
    private val isLlmAllowedNow: () -> Boolean = { true },
    private val getOwnerName: () -> String = { "Owner" },
) {
    private val ingestLock = Mutex()
    private val _dataVersion = MutableStateFlow(0L)
    val dataVersion: StateFlow<Long> = _dataVersion.asStateFlow()

    val isAsrReady: Boolean
        get() = asrEngine?.isReady == true

    val isLlmReady: Boolean
        get() = llmEngine?.isReady == true

    fun notifyDataChanged() {
        _dataVersion.value = _dataVersion.value + 1L
    }

    suspend fun ingestTranscript(
        transcript: String,
        ownerName: String = getOwnerName(),
        source: String = "phone_standalone",
        language: String = "en",
        createdAtUtc: String = Instant.now().toString(),
    ): EpisodeDto? = withContext(Dispatchers.IO) {
        val clean = transcript.trim()
        if (clean.isEmpty()) return@withContext null

        ingestLock.withLock {
            val dismissed = localStore.listDismissedTodoTitles()
            val heuristic = OnDeviceExtractor.extract(
                transcript = clean,
                ownerName = ownerName,
                dismissedTitles = dismissed,
            )
            val llmResult = if (llmEngine != null && llmEngine.isReady && isLlmAllowedNow()) {
                runCatching { llmEngine.extractStructuredEpisode(clean, ownerName) }.getOrNull()
            } else {
                null
            }
            val verified = OnDeviceExtractor.mergeAndVerifyLlmExtraction(
                transcript = clean,
                heuristic = heuristic,
                llm = llmResult,
                ownerName = ownerName,
                dismissedTitles = dismissed,
            )
            val ep = localStore.saveVerifiedExtraction(
                transcript = clean,
                extraction = verified,
                ownerName = ownerName,
                source = source,
                language = language,
                createdAtUtc = createdAtUtc,
            )
            notifyDataChanged()
            ep
        }
    }

    suspend fun ingestPcm16k(
        samples: FloatArray,
        ownerName: String = getOwnerName(),
        source: String = "omi_ble_standalone",
        language: String = "en",
        createdAtUtc: String = Instant.now().toString(),
    ): EpisodeDto? = withContext(Dispatchers.IO) {
        val engine = asrEngine ?: return@withContext null
        if (!engine.isReady || samples.isEmpty()) return@withContext null
        val transcript = runCatching { engine.transcribePcm16k(samples) }.getOrDefault("").trim()
        if (transcript.isEmpty()) return@withContext null
        ingestTranscript(
            transcript = transcript,
            ownerName = ownerName,
            source = source,
            language = language,
            createdAtUtc = createdAtUtc,
        )
    }

    suspend fun ingestOpusFrames(
        opusFrames: List<ByteArray>,
        ownerName: String = getOwnerName(),
        source: String = "omi_ble_standalone",
        language: String = "en",
        createdAtUtc: String = Instant.now().toString(),
    ): EpisodeDto? = withContext(Dispatchers.IO) {
        val engine = asrEngine ?: return@withContext null
        if (!engine.isReady || opusFrames.isEmpty()) return@withContext null
        val pcm = runCatching { opusToPcmDecoder(opusFrames) }.getOrDefault(FloatArray(0))
        if (pcm.isEmpty()) return@withContext null
        ingestPcm16k(
            samples = pcm,
            ownerName = ownerName,
            source = source,
            language = language,
            createdAtUtc = createdAtUtc,
        )
    }

    /**
     * Processes one 444-byte Gen-3 SD NAND ring custody batch on-device.
     *
     * **Zero-loss durability invariant:** Returns `false` when no on-device ASR engine is ready
     * so the caller MUST keep the raw audio batch safely spooled in `CustodySpoolStore` until an
     * ASR model is downloaded or a Citta Node is paired.
     */
    suspend fun processSpooledRingBatch(
        batch: SpooledRingBatch,
        ownerName: String = getOwnerName(),
    ): Boolean = withContext(Dispatchers.IO) {
        val engine = asrEngine ?: return@withContext false
        if (!engine.isReady) return@withContext false

        val decoder = Base64.getDecoder()
        val allFrames = mutableListOf<ByteArray>()
        var earliestTsSec: Long? = null

        for (b64 in batch.recordsB64) {
            val raw = runCatching { decoder.decode(b64) }.getOrNull() ?: continue
            val unpacked = OmiProtocolCore.unpackRingRecord(
                raw444b = raw,
                connectUtc = batch.connectUtc,
                currentUptimeSec = batch.uptimeSec,
            ) ?: continue
            if (unpacked.timestampUtc >= 1_000_000_000L) {
                val cur = earliestTsSec
                if (cur == null || unpacked.timestampUtc < cur) {
                    earliestTsSec = unpacked.timestampUtc
                }
            }
            allFrames.addAll(unpacked.opusFrames)
        }

        if (allFrames.isEmpty()) {
            return@withContext true
        }

        val pcm = runCatching { opusToPcmDecoder(allFrames) }.getOrDefault(FloatArray(0))
        if (pcm.isEmpty()) {
            return@withContext false
        }

        val transcript = runCatching { engine.transcribePcm16k(pcm) }.getOrDefault("").trim()
        if (transcript.isNotEmpty()) {
            val createdIso = earliestTsSec?.let { Instant.ofEpochSecond(it).toString() }
                ?: Instant.now().toString()
            ingestTranscript(
                transcript = transcript,
                ownerName = ownerName,
                source = "omi_sd_standalone",
                language = "en",
                createdAtUtc = createdIso,
            )
        }
        true
    }

    suspend fun ask(question: String, limit: Int = 6): String = withContext(Dispatchers.IO) {
        val q = question.trim()
        if (q.isEmpty()) return@withContext "Enter a question to search your on-device memories."
        val matches = localStore.searchMemoryTexts(q, limit = limit)
        if (matches.isEmpty()) {
            return@withContext localStore.askLocal(q, limit = limit)
        }
        if (llmEngine != null && llmEngine.isReady && isLlmAllowedNow()) {
            val snippets = matches.map { (content, date) -> "[$date] $content" }
            val synthesized = runCatching { llmEngine.synthesizeAskAnswer(q, snippets) }.getOrNull()
            if (!synthesized.isNullOrBlank()) {
                return@withContext buildString {
                    appendLine(synthesized.trim())
                    appendLine()
                    appendLine("Sources (${matches.size} on-device):")
                    matches.take(4).forEach { (text, date) ->
                        appendLine("• [$date] ${text.take(140)}")
                    }
                }.trim()
            }
        }
        localStore.askLocal(q, limit = limit)
    }

    fun release() {
        runCatching { asrEngine?.release() }
        runCatching { llmEngine?.release() }
    }
}

/**
 * Process-scoped holder sharing a single [StandalonePipelineCoordinator] instance between
 * `OmiRelayService` (background BLE/SD capture) and `CittaViewModel` (UI + model downloads).
 */
object StandaloneRuntimeRegistry {
    @Volatile
    private var instance: StandalonePipelineCoordinator? = null

    fun get(context: Context): StandalonePipelineCoordinator {
        val existing = instance
        if (existing != null) return existing
        return synchronized(this) {
            instance ?: create(context.applicationContext).also { instance = it }
        }
    }

    private fun create(appContext: Context): StandalonePipelineCoordinator {
        val prefs = SecurePrefs(appContext)
        val localStore = LocalMemoryStore(appContext)
        val modelManager = OnDeviceModelManager(File(appContext.filesDir, "models"))
        val asrEngine = StandaloneRuntimeFactory.createAsrEngine(
            context = appContext,
            modelManager = modelManager,
            getSelectedAsrId = { prefs.selectedStandaloneAsrId() },
        )
        val llmEngine = StandaloneRuntimeFactory.createLlmEngine(
            context = appContext,
            modelManager = modelManager,
            getSelectedLlmId = { prefs.selectedStandaloneLlmId() },
        )
        return StandalonePipelineCoordinator(
            localStore = localStore,
            modelManager = modelManager,
            asrEngine = asrEngine,
            llmEngine = llmEngine,
            isLlmAllowedNow = { prefs.allowLlmOnBattery() || isDeviceCharging(appContext) },
            getOwnerName = { prefs.ownerName() },
        )
    }

    private fun isDeviceCharging(context: Context): Boolean = runCatching {
        val status = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            ?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL
    }.getOrDefault(false)
}
