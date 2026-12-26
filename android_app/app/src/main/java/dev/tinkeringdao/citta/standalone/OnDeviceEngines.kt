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
    val stage: String, // "asr" | "llm" | "vad"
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
}

/**
 * Abstraction seam for on-device LLM summarization/extraction (`llama.cpp` in standalone flavor).
 */
interface OnDeviceLlmEngine {
    val isReady: Boolean
    suspend fun summarizeTranscript(transcript: String, ownerName: String): String?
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
        val CATALOG: List<OnDeviceModelSpec> = listOf(
            OnDeviceModelSpec(
                id = "parakeet-tdt-0.6b-v3-int8",
                stage = "asr",
                displayName = "Parakeet-TDT 0.6B v3 (INT8)",
                description = "25 European languages on-device via sherpa-onnx",
                totalSizeMb = 640,
                artifacts = listOf(
                    OnDeviceModelArtifact(
                        filename = "tokens.txt",
                        url = "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/main/tokens.txt",
                        sha256 = "",
                        approxSizeMb = 1,
                    ),
                ),
            ),
            OnDeviceModelSpec(
                id = "gemma-3-1b-q4",
                stage = "llm",
                displayName = "Gemma 3 1B (Q4_K_M)",
                description = "Compact 810 MB local LLM for phone-only summarization",
                totalSizeMb = 810,
                artifacts = listOf(
                    OnDeviceModelArtifact(
                        filename = "gemma-3-1b-it-Q4_K_M.gguf",
                        url = "https://huggingface.co/bartowski/google_gemma-3-1b-it-GGUF/resolve/main/google_gemma-3-1b-it-Q4_K_M.gguf",
                        sha256 = "",
                        approxSizeMb = 810,
                    ),
                ),
            ),
        )
    }
}
