package dev.tinkeringdao.citta.standalone

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

data class OnDeviceModelArtifact(
    val filename: String,
    val url: String,
    val sha256: String,
    val approxSizeMb: Int,
)

data class OnDeviceModelSpec(
    val id: String,
    val stage: String, // "asr" | "llm"
    val displayName: String,
    val description: String,
    val totalSizeMb: Int,
    val artifacts: List<OnDeviceModelArtifact>,
)

/**
 * Abstraction seam for on-device speech recognition (`sherpa-onnx` in standalone flavor).
 */
interface OnDeviceAsrEngine {
    val isReady: Boolean
    suspend fun transcribePcm16k(samples: FloatArray): String
    fun release() {}
}

/**
 * Abstraction seam for on-device LLM summarization/extraction (`llama.cpp` in standalone flavor).
 */
interface OnDeviceLlmEngine {
    val isReady: Boolean
    suspend fun summarizeTranscript(transcript: String, ownerName: String): String?
    suspend fun extractStructuredEpisode(transcript: String, ownerName: String): OnDeviceExtractionResult? = null
    suspend fun synthesizeAskAnswer(question: String, memories: List<String>): String? = null
    fun release() {}
}

/**
 * Manages SHA-256 verified on-device model downloads in `context.filesDir/models/`
 * for Standalone Phone Mode.
 */
class OnDeviceModelManager(
    private val modelsRootDir: File,
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .followRedirects(true)
        .build()

    fun modelDir(modelId: String): File {
        val safeId = modelId.replace(Regex("""[^A-Za-z0-9._-]"""), "_")
        return File(modelsRootDir, safeId)
    }

    fun isInstalled(spec: OnDeviceModelSpec): Boolean {
        val dir = modelDir(spec.id)
        if (!dir.exists() || spec.artifacts.isEmpty()) return false
        return spec.artifacts.all { art ->
            val f = File(dir, art.filename)
            f.exists() && f.length() > 0L
        }
    }

    fun findSpec(modelId: String): OnDeviceModelSpec? =
        CATALOG.firstOrNull { it.id == modelId }

    fun deleteModel(modelId: String): Boolean =
        modelDir(modelId).deleteRecursively()

    fun installedBytes(modelId: String): Long =
        modelDir(modelId).walkTopDown().filter { it.isFile }.sumOf { it.length() }

    suspend fun downloadModel(
        spec: OnDeviceModelSpec,
        onProgress: (Int) -> Unit = {},
    ): Result<File> = withContext(Dispatchers.IO) {
        runCatching {
            val dir = modelDir(spec.id).apply { mkdirs() }
            val totalFiles = spec.artifacts.size.coerceAtLeast(1)
            spec.artifacts.forEachIndexed { idx, art ->
                if (!art.url.startsWith("https://")) {
                    throw IOException("Refusing non-HTTPS model URL: ${art.url}")
                }
                val target = File(dir, art.filename)
                val tmp = File(dir, "${art.filename}.part")
                val req = Request.Builder().url(art.url).get().build()
                client.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        throw IOException("HTTP ${resp.code} downloading ${art.filename}")
                    }
                    val body = resp.body ?: throw IOException("Empty response body for ${art.filename}")
                    val totalBytes = body.contentLength()
                    val digest = MessageDigest.getInstance("SHA-256")
                    var written = 0L
                    body.byteStream().use { input ->
                        tmp.outputStream().use { output ->
                            val buf = ByteArray(32 * 1024)
                            while (true) {
                                val read = input.read(buf)
                                if (read <= 0) break
                                output.write(buf, 0, read)
                                digest.update(buf, 0, read)
                                written += read
                                if (totalBytes > 0) {
                                    val filePct = (written * 100 / totalBytes).toInt().coerceIn(0, 100)
                                    val overall = ((idx * 100) + filePct) / totalFiles
                                    onProgress(overall.coerceIn(0, 99))
                                }
                            }
                        }
                    }
                    if (art.sha256.isNotBlank()) {
                        val actual = digest.digest().joinToString("") { "%02x".format(it) }
                        if (!actual.equals(art.sha256, ignoreCase = true)) {
                            tmp.delete()
                            throw IOException("SHA-256 mismatch for ${art.filename}: expected ${art.sha256}, got $actual")
                        }
                    }
                    if (!tmp.renameTo(target)) {
                        tmp.copyTo(target, overwrite = true)
                        tmp.delete()
                    }
                }
            }
            onProgress(100)
            dir
        }
    }

    companion object {
        const val PARAKEET_V3_ID = "parakeet-tdt-0.6b-v3-int8"
        const val INDICCONFORMER_ML_ID = "indicconformer-ml-int8"
        const val GEMMA_3_1B_ID = "gemma-3-1b-q4"
        const val GEMMA_4_E2B_ID = "gemma-4-e2b-q4"

        val CATALOG: List<OnDeviceModelSpec> = listOf(
            OnDeviceModelSpec(
                id = PARAKEET_V3_ID,
                stage = "asr",
                displayName = "Parakeet-TDT 0.6B v3 (INT8)",
                description = "25 European languages on-device via sherpa-onnx (EN/DE/FR/ES/NL+)",
                totalSizeMb = 640,
                artifacts = listOf(
                    OnDeviceModelArtifact(
                        filename = "encoder.int8.onnx",
                        url = "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/encoder.int8.onnx",
                        sha256 = "1afbe69c1ffdabee94755f42e4daf1d93549131a3da11356bda84fcef0f2c479",
                        approxSizeMb = 622,
                    ),
                    OnDeviceModelArtifact(
                        filename = "decoder.int8.onnx",
                        url = "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/decoder.int8.onnx",
                        sha256 = "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5",
                        approxSizeMb = 12,
                    ),
                    OnDeviceModelArtifact(
                        filename = "joiner.int8.onnx",
                        url = "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/joiner.int8.onnx",
                        sha256 = "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98",
                        approxSizeMb = 6,
                    ),
                    OnDeviceModelArtifact(
                        filename = "tokens.txt",
                        url = "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/ed5d745623472f97cfc2e6c2916ee248798fc5a8/tokens.txt",
                        sha256 = "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
                        approxSizeMb = 1,
                    ),
                ),
            ),
            OnDeviceModelSpec(
                id = INDICCONFORMER_ML_ID,
                stage = "asr",
                displayName = "IndicConformer Malayalam (INT8)",
                description = "Compact 138 MB on-device Malayalam speech model via sherpa-onnx CTC",
                totalSizeMb = 138,
                artifacts = listOf(
                    OnDeviceModelArtifact(
                        filename = "model.int8.onnx",
                        url = "https://huggingface.co/csndhanasekar/sherpa-onnx-indicconformer-ml-int8/resolve/394e2c20b57eb0db12839ecff00f904a55ea9f47/model.int8.onnx",
                        sha256 = "357382eb9ad4ef45c9269042af953e627ec9ca66a396cad1a2f4ed8562c012a1",
                        approxSizeMb = 138,
                    ),
                    OnDeviceModelArtifact(
                        filename = "tokens.txt",
                        url = "https://huggingface.co/csndhanasekar/sherpa-onnx-indicconformer-ml-int8/resolve/394e2c20b57eb0db12839ecff00f904a55ea9f47/tokens.txt",
                        sha256 = "60eb97740574a55504786d4ac0699b14280977ec346a7d9a9bbef4deeb1e559b",
                        approxSizeMb = 1,
                    ),
                ),
            ),
            OnDeviceModelSpec(
                id = GEMMA_3_1B_ID,
                stage = "llm",
                displayName = "Gemma 3 1B Instruct (Q4_K_M)",
                description = "Compact 810 MB local LLM for phone-only summarization & todo extraction",
                totalSizeMb = 810,
                artifacts = listOf(
                    OnDeviceModelArtifact(
                        filename = "google_gemma-3-1b-it-Q4_K_M.gguf",
                        url = "https://huggingface.co/bartowski/google_gemma-3-1b-it-GGUF/resolve/116f76234503685a98f572982177b11d44ec8ff1/google_gemma-3-1b-it-Q4_K_M.gguf",
                        sha256 = "12bf0fff8815d5f73a3c9b586bd8fee8e7b248c935de70dec367679873d0f29d",
                        approxSizeMb = 810,
                    ),
                ),
            ),
            OnDeviceModelSpec(
                id = GEMMA_4_E2B_ID,
                stage = "llm",
                displayName = "Gemma 4 E2B Instruct (Q4_0)",
                description = "Higher-accuracy 3.2 GB local reasoning LLM for 8+ GB RAM phones",
                totalSizeMb = 3200,
                artifacts = listOf(
                    OnDeviceModelArtifact(
                        filename = "gemma-4-E2B-it-Q4_0.gguf",
                        url = "https://huggingface.co/ggml-org/gemma-4-E2B-it-GGUF/resolve/2a8538c2e2d4687953a86c422c7c623cfd022880/gemma-4-E2B-it-Q4_0.gguf",
                        sha256 = "8e30dff3ac4c8434c49a7036fa15564bdbb6044e42bf04550bf1a096ad7e6a52",
                        approxSizeMb = 3200,
                    ),
                ),
            ),
        )
    }
}
