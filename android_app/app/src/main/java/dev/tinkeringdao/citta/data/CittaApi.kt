package dev.tinkeringdao.citta.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.CertificatePinner
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.io.IOException
import java.net.URI
import java.net.URLDecoder
import java.util.concurrent.TimeUnit

data class PairingPayload(
    val code: String,
    val lanUrl: String,
    val tailscaleUrl: String,
    val tlsSpkiPin: String = "",
)

/**
 * Pure Kotlin transport security policy:
 * - Public domains and Tailscale Serve (*.ts.net) MUST use HTTPS.
 * - Cleartext HTTP is permitted strictly for RFC 1918 LAN IPs, RFC 6598 Tailscale CGNAT,
 *   loopback, and .local / .lan hostnames.
 */
object CittaEndpointPolicy {
    private val spkiPinRegex = Regex("""^sha256/[A-Za-z0-9+/]{43}=$""")

    fun isValidSpkiPin(pin: String): Boolean =
        spkiPinRegex.matches(pin.trim())

    fun isAllowedUrl(rawUrl: String): Boolean {
        val clean = rawUrl.trim()
        if (clean.isEmpty()) return false
        val uri = try {
            URI(clean)
        } catch (_: Exception) {
            return false
        }
        val scheme = uri.scheme?.lowercase() ?: return false
        val host = uri.host?.lowercase()?.trimEnd('.') ?: return false
        if (scheme == "https") return true
        if (scheme != "http") return false
        return isPrivateOrLocalHost(host)
    }

    fun isPrivateOrLocalHost(host: String): Boolean {
        if (host == "localhost" || host == "127.0.0.1" || host == "::1") return true
        if (host.endsWith(".local") || host.endsWith(".lan")) return true
        val octets = host.split(".")
        if (octets.size == 4 && octets.all { it.toIntOrNull() in 0..255 }) {
            val a = octets[0].toInt()
            val b = octets[1].toInt()
            if (a == 10) return true
            if (a == 192 && b == 168) return true
            if (a == 172 && b in 16..31) return true
            if (a == 100 && b in 64..127) return true // RFC 6598 Tailscale CGNAT
        }
        return false
    }

    fun isTailscaleUrl(rawUrl: String): Boolean {
        val uri = try {
            URI(rawUrl.trim())
        } catch (_: Exception) {
            return false
        }
        val host = uri.host?.lowercase()?.trimEnd('.') ?: return false
        if (host.endsWith(".ts.net")) return true
        val octets = host.split(".")
        if (octets.size == 4 && octets.all { it.toIntOrNull() in 0..255 }) {
            val a = octets[0].toInt()
            val b = octets[1].toInt()
            return a == 100 && b in 64..127
        }
        return false
    }

    fun toWebSocketUrl(baseUrl: String, path: String): String? {
        val clean = baseUrl.trim().trimEnd('/')
        if (!isAllowedUrl(clean)) return null
        val wsBase = when {
            clean.startsWith("https://", ignoreCase = true) -> "wss://" + clean.substring(8)
            clean.startsWith("http://", ignoreCase = true) -> "ws://" + clean.substring(7)
            else -> return null
        }
        return "$wsBase$path"
    }

    fun parsePairingUri(rawInput: String): PairingPayload? {
        val trimmed = rawInput.trim()
        if (!trimmed.startsWith("citta://pair")) return null
        val uri = try {
            URI(trimmed)
        } catch (_: Exception) {
            return null
        }
        val query = uri.rawQuery ?: return null
        val map = query.split("&").mapNotNull { part ->
            val idx = part.indexOf('=')
            if (idx <= 0) null
            else URLDecoder.decode(part.substring(0, idx), "UTF-8") to
                URLDecoder.decode(part.substring(idx + 1), "UTF-8")
        }.toMap()
        val code = map["code"]?.trim().orEmpty()
        if (code.length < 10) return null
        val rawPinFromQuery = query.split("&").mapNotNull { part ->
            val idx = part.indexOf('=')
            if (idx <= 0) null
            else {
                val key = URLDecoder.decode(part.substring(0, idx), "UTF-8")
                if (key == "pin") URLDecoder.decode(part.substring(idx + 1).replace("+", "%2B"), "UTF-8") else null
            }
        }.lastOrNull()?.trim().orEmpty()
        val decodedMapPin = map["pin"]?.trim().orEmpty()
        val rawPin = if (isValidSpkiPin(decodedMapPin)) decodedMapPin else rawPinFromQuery
        return PairingPayload(
            code = code,
            lanUrl = map["lan"]?.trim().orEmpty(),
            tailscaleUrl = map["ts"]?.trim().orEmpty(),
            tlsSpkiPin = if (isValidSpkiPin(rawPin)) rawPin else "",
        )
    }
}

@Serializable
data class MemoryItemDto(
    val id: String = "",
    val episode_id: String? = null,
    val content: String = "",
    val category: String = "fact",
    val speaker: String = "Owner",
    val source_device: String = "manual",
    val created_at_utc: String = "",
)

@Serializable
data class MemoryBucketDto(
    val start: String = "",
    val end: String = "",
    val count: Int = 0,
)

@Serializable
data class MemoryGapDto(
    val start: String = "",
    val end: String = "",
    val duration_minutes: Double = 0.0,
)

@Serializable
data class EpisodeDto(
    val id: String = "",
    val created_at_utc: String = "",
    val source: String = "omi_ble",
    val language: String = "en",
    val transcript: String = "",
    val summary: String = "",
)

@Serializable
data class TodoItemDto(
    val id: String = "",
    val title: String = "",
    val owner_name: String = "Owner",
    val due_hint: String = "",
    val status: String = "open",
    val source_quote: String = "",
)

@Serializable
data class WaitingOnDto(
    val id: String = "",
    val person: String = "",
    val item: String = "",
    val status: String = "open",
)

@Serializable
data class CatalogModelDto(
    val id: String,
    val stage: String,
    val name: String,
    val description: String,
    val size_mb: Int = 0,
    val min_ram_gb: Int = 1,
    val license: String = "",
    val installed: Boolean = false,
    val recommended: Boolean = false,
)

@Serializable
data class PairClaimResponse(
    val token: String,
    val token_id: String,
    val device_name: String,
)

class CittaRepository(
    private val json: Json = Json { ignoreUnknownKeys = true; coerceInputValues = true },
    private val tlsPinProvider: () -> String = { "" },
) {
    private val client = OkHttpClient.Builder()
        .dns(TailscaleMagicDns)
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(15, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    private val probeClient = OkHttpClient.Builder()
        .dns(TailscaleMagicDns)
        .connectTimeout(1500, TimeUnit.MILLISECONDS)
        .readTimeout(3000, TimeUnit.MILLISECONDS)
        .writeTimeout(3000, TimeUnit.MILLISECONDS)
        .followRedirects(false)
        .build()

    private val streamClient = OkHttpClient.Builder()
        .dns(TailscaleMagicDns)
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(25, TimeUnit.SECONDS)
        .writeTimeout(25, TimeUnit.SECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    internal fun clientForBase(
        baseClient: OkHttpClient,
        baseUrl: String,
        pinOverride: String? = null,
    ): OkHttpClient {
        val activePin = (pinOverride ?: tlsPinProvider()).trim()
        if (!CittaEndpointPolicy.isValidSpkiPin(activePin) || !baseUrl.startsWith("https://", ignoreCase = true)) {
            return baseClient
        }
        val host = runCatching { URI(baseUrl).host?.lowercase()?.trimEnd('.') }.getOrNull()
        if (host.isNullOrBlank()) {
            return baseClient
        }
        return baseClient.newBuilder()
            .certificatePinner(
                CertificatePinner.Builder()
                    .add(host, activePin)
                    .build(),
            )
            .build()
    }

    private fun candidateBases(lanUrl: String, tailscaleUrl: String): List<String> =
        listOf(lanUrl.trim().trimEnd('/'), tailscaleUrl.trim().trimEnd('/'))
            .filter { it.isNotEmpty() && CittaEndpointPolicy.isAllowedUrl(it) }
            .distinct()

    private suspend fun executeWithFailover(
        lanUrl: String,
        tailscaleUrl: String,
        path: String,
        token: String?,
        method: String = "GET",
        bodyJson: String? = null,
        extraHeaders: Map<String, String> = emptyMap(),
        pinOverride: String? = null,
    ): Pair<String, String> = withContext(Dispatchers.IO) {
        val bases = candidateBases(lanUrl, tailscaleUrl)
        if (bases.isEmpty()) {
            throw IOException("No valid endpoint configured (public domains require HTTPS).")
        }
        var lastError: Exception? = null
        for (base in bases) {
            val builder = Request.Builder().url("$base$path")
            if (!token.isNullOrBlank()) {
                builder.header("Authorization", "Bearer $token")
            }
            extraHeaders.forEach { (k, v) -> builder.header(k, v) }
            when (method) {
                "POST" -> builder.post((bodyJson ?: "{}").toRequestBody(jsonMedia))
                "PATCH" -> builder.patch((bodyJson ?: "{}").toRequestBody(jsonMedia))
                "DELETE" -> builder.delete()
                else -> builder.get()
            }
            try {
                clientForBase(client, base, pinOverride).newCall(builder.build()).execute().use { resp ->
                    val respText = resp.body?.string().orEmpty()
                    if (!resp.isSuccessful) {
                        throw IOException("HTTP ${resp.code}: ${respText.take(240)}")
                    }
                    return@withContext base to respText
                }
            } catch (e: Exception) {
                lastError = e
            }
        }
        throw lastError ?: IOException("All Citta endpoints unreachable.")
    }

    suspend fun claimPairing(
        lanUrl: String,
        tailscaleUrl: String,
        code: String,
        deviceName: String,
        tlsSpkiPin: String = "",
    ): Pair<String, PairClaimResponse> {
        val payload = buildJsonObject {
            put("code", code)
            put("device_name", deviceName)
        }.toString()
        val (activeBase, raw) = executeWithFailover(
            lanUrl = lanUrl,
            tailscaleUrl = tailscaleUrl,
            path = "/v1/pair/claim",
            token = null,
            method = "POST",
            bodyJson = payload,
            pinOverride = tlsSpkiPin.ifBlank { null },
        )
        return activeBase to json.decodeFromString(PairClaimResponse.serializer(), raw)
    }

    suspend fun getJson(
        lanUrl: String,
        tailscaleUrl: String,
        token: String,
        path: String,
    ): Pair<String, JsonObject> {
        val (base, raw) = executeWithFailover(lanUrl, tailscaleUrl, path, token, method = "GET")
        return base to json.decodeFromString(JsonObject.serializer(), raw)
    }

    suspend fun postJson(
        lanUrl: String,
        tailscaleUrl: String,
        token: String,
        path: String,
        body: JsonObject,
        extraHeaders: Map<String, String> = emptyMap(),
    ): Pair<String, JsonObject> {
        val (base, raw) = executeWithFailover(
            lanUrl = lanUrl,
            tailscaleUrl = tailscaleUrl,
            path = path,
            token = token,
            method = "POST",
            bodyJson = body.toString(),
            extraHeaders = extraHeaders,
        )
        return base to json.decodeFromString(JsonObject.serializer(), raw)
    }

    suspend fun patchJson(
        lanUrl: String,
        tailscaleUrl: String,
        token: String,
        path: String,
        body: JsonObject,
    ): Pair<String, JsonObject> {
        val (base, raw) = executeWithFailover(
            lanUrl = lanUrl,
            tailscaleUrl = tailscaleUrl,
            path = path,
            token = token,
            method = "PATCH",
            bodyJson = body.toString(),
        )
        return base to json.decodeFromString(JsonObject.serializer(), raw)
    }

    suspend fun getMarkdownExport(lanUrl: String, tailscaleUrl: String, token: String): String {
        val (_, text) = executeWithFailover(lanUrl, tailscaleUrl, "/v1/export/markdown", token, method = "GET")
        return text
    }

    suspend fun downloadExportBytes(
        lanUrl: String,
        tailscaleUrl: String,
        token: String,
        path: String,
        fallbackFilename: String,
        fallbackMime: String,
    ): Triple<ByteArray, String, String> = withContext(Dispatchers.IO) {
        val bases = candidateBases(lanUrl, tailscaleUrl)
        if (bases.isEmpty()) throw IOException("No valid LAN or Tailscale Citta Node URL configured.")
        var lastErr: Exception? = null
        for (base in bases) {
            try {
                val req = Request.Builder()
                    .url("$base$path")
                    .header("Authorization", "Bearer $token")
                    .get()
                    .build()
                clientForBase(client, base).newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        throw IOException("HTTP ${resp.code}: ${resp.body?.string()?.take(200).orEmpty()}")
                    }
                    val bytes = resp.body?.bytes() ?: ByteArray(0)
                    val mime = resp.header("Content-Type")?.substringBefore(";")?.trim().orEmpty().ifBlank { fallbackMime }
                    val disp = resp.header("Content-Disposition").orEmpty()
                    val parsedName = Regex("""filename="([^"]+)"""").find(disp)?.groupValues?.getOrNull(1)
                        ?.replace(Regex("""[^A-Za-z0-9._-]"""), "_")
                        ?.trimStart('.')
                        ?.take(96)
                        ?.takeIf { it.isNotBlank() && it != "." && it != ".." }
                        ?: fallbackFilename
                    return@withContext Triple(bytes, mime, parsedName)
                }
            } catch (e: Exception) {
                lastErr = e
            }
        }
        throw lastErr ?: IOException("Unable to download export from Citta Node.")
    }

    /**
     * Probes allowed LAN and Tailscale endpoints via `/healthz` and returns `(baseUrl, routeLabel)`
     * for the first reachable Citta Node, or `null` if offline.
     */
    suspend fun probeReachableEndpoint(
        lanUrl: String,
        tailscaleUrl: String,
    ): Pair<String, String>? = withContext(Dispatchers.IO) {
        val bases = candidateBases(lanUrl, tailscaleUrl)
        for (base in bases) {
            val ok = runCatching {
                val req = Request.Builder().url("$base/healthz").get().build()
                clientForBase(probeClient, base).newCall(req).execute().use { it.isSuccessful }
            }.getOrDefault(false)
            if (ok) {
                val label = if (CittaEndpointPolicy.isTailscaleUrl(base)) "Tailscale" else "LAN"
                return@withContext base to label
            }
        }
        null
    }

    /**
     * Uploads one spooled Gen-3 SD ring custody batch to `POST /v1/audio/ring-batch` with
     * Bearer authentication and automatic LAN -> Tailscale failover. Returns the active base URL
     * on HTTP 2xx ACK, or `null` if delivery failed (keeping the batch safely in SQLite spool).
     */
    suspend fun uploadRingBatch(
        lanUrl: String,
        tailscaleUrl: String,
        token: String,
        batch: SpooledRingBatch,
    ): String? = withContext(Dispatchers.IO) {
        if (token.isBlank()) return@withContext null
        if (batch.recordsB64.isEmpty()) return@withContext ""
        val safeRingId = if (batch.ringId >= 0L) batch.ringId else (batch.ringId and Long.MAX_VALUE)
        val safeStartSeq = batch.startSeq.coerceAtLeast(0L)
        val safeEndSeq = maxOf(safeStartSeq, batch.endSeq)
        val body = buildJsonObject {
            put("device_id", batch.deviceId.ifBlank { "omi-cv1" })
            put("ring_id", safeRingId)
            put("start_seq", safeStartSeq)
            put("end_seq", safeEndSeq)
            put("records_b64", JsonArray(batch.recordsB64.map { JsonPrimitive(it) }))
            put("connect_utc", batch.connectUtc.coerceAtLeast(0L))
            put("current_uptime_sec", batch.uptimeSec.coerceAtLeast(0))
        }.toString()

        val bases = candidateBases(lanUrl, tailscaleUrl)
        for (base in bases) {
            val req = Request.Builder()
                .url("$base/v1/audio/ring-batch")
                .header("Authorization", "Bearer $token")
                .post(body.toRequestBody(jsonMedia))
                .build()
            val delivered = runCatching {
                clientForBase(streamClient, base).newCall(req).execute().use { it.isSuccessful }
            }.getOrDefault(false)
            if (delivered) return@withContext base
        }
        null
    }

    /**
     * Queries GitHub Releases for the latest published Citta release without sending any
     * device credentials or node metadata. Returns `null` when up to date or offline.
     */
    suspend fun fetchLatestGitHubRelease(installedVersion: String): AppUpdateInfo? = withContext(Dispatchers.IO) {
        runCatching {
            val req = Request.Builder()
                .url(AppUpdatePolicy.GITHUB_LATEST_API_URL)
                .header("Accept", "application/vnd.github+json")
                .header("User-Agent", "Citta-Android/${installedVersion.ifBlank { "0.0.0" }}")
                .get()
                .build()
            probeClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return@withContext null
                val body = resp.body?.string().orEmpty()
                AppUpdatePolicy.parseGitHubReleaseJson(body, installedVersion)
            }
        }.getOrNull()
    }

    /**
     * Opens an authenticated live audio WebSocket (`WS /v1/audio/stream`) to the active
     * reachable Citta Node using strictly the `Authorization: Bearer` header.
     */
    suspend fun openAudioStreamWebSocket(
        lanUrl: String,
        tailscaleUrl: String,
        token: String,
        listener: WebSocketListener,
    ): Pair<String, WebSocket>? {
        if (token.isBlank()) return null
        val (base, _) = probeReachableEndpoint(lanUrl, tailscaleUrl) ?: return null
        val wsUrl = CittaEndpointPolicy.toWebSocketUrl(base, "/v1/audio/stream") ?: return null
        val req = Request.Builder()
            .url(wsUrl)
            .header("Authorization", "Bearer $token")
            .build()
        return base to clientForBase(streamClient, base).newWebSocket(req, listener)
    }
}
