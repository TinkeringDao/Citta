package dev.tinkeringdao.citta.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.URI
import java.net.URLDecoder
import java.util.concurrent.TimeUnit

data class PairingPayload(
    val code: String,
    val lanUrl: String,
    val tailscaleUrl: String,
)

/**
 * Pure Kotlin transport security policy:
 * - Public domains and Tailscale Serve (*.ts.net) MUST use HTTPS.
 * - Cleartext HTTP is permitted strictly for RFC 1918 LAN IPs, RFC 6598 Tailscale CGNAT,
 *   loopback, and .local / .lan hostnames.
 */
object CittaEndpointPolicy {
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
        return PairingPayload(
            code = code,
            lanUrl = map["lan"]?.trim().orEmpty(),
            tailscaleUrl = map["ts"]?.trim().orEmpty(),
        )
    }
}

@Serializable
data class MemoryItemDto(
    val id: String = "",
    val content: String = "",
    val category: String = "fact",
    val speaker: String = "Owner",
    val created_at_utc: String = "",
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
data class HardwarePresetDto(
    val id: String,
    val name: String,
    val tagline: String,
    val min_ram_gb: Int = 4,
    val llm_mode: String = "local",
    val notes: String = "",
)

@Serializable
data class PairClaimResponse(
    val token: String,
    val token_id: String,
    val device_name: String,
)

class CittaRepository(
    private val json: Json = Json { ignoreUnknownKeys = true; coerceInputValues = true },
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .writeTimeout(15, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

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
                client.newCall(builder.build()).execute().use { resp ->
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
}
