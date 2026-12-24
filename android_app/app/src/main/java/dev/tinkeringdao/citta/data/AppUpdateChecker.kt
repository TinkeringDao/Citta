package dev.tinkeringdao.citta.data

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.net.URI

data class AppUpdateInfo(
    val latestVersion: String,
    val downloadUrl: String,
    val source: String, // "node" | "github"
    val releaseNotes: String = "",
)

/**
 * Pure-Kotlin version comparison, GitHub Releases JSON parser, and URL allowlist
 * for in-app APK update notifications.
 */
object AppUpdatePolicy {
    const val RELEASES_PAGE_URL = "https://github.com/TinkeringDao/Citta/releases/latest"
    const val GITHUB_LATEST_API_URL = "https://api.github.com/repos/TinkeringDao/Citta/releases/latest"
    const val CHECK_INTERVAL_MS = 24L * 60L * 60L * 1000L

    private val json = Json { ignoreUnknownKeys = true }
    private val semVerRegex = Regex("""^[vV]?(\d+)\.(\d+)(?:\.(\d+))?(?:[-+].*)?$""")

    fun parseSemVer(raw: String): Triple<Int, Int, Int>? {
        val m = semVerRegex.matchEntire(raw.trim()) ?: return null
        val major = m.groupValues[1].toIntOrNull() ?: return null
        val minor = m.groupValues[2].toIntOrNull() ?: return null
        val patch = m.groupValues[3].ifBlank { "0" }.toIntOrNull() ?: return null
        return Triple(major, minor, patch)
    }

    fun normalizeVersion(raw: String): String {
        val parsed = parseSemVer(raw) ?: return raw.trim().removePrefix("v").removePrefix("V")
        return "${parsed.first}.${parsed.second}.${parsed.third}"
    }

    fun isNewerVersion(installed: String, candidate: String): Boolean {
        val cur = parseSemVer(installed) ?: return false
        val next = parseSemVer(candidate) ?: return false
        if (next.first != cur.first) return next.first > cur.first
        if (next.second != cur.second) return next.second > cur.second
        return next.third > cur.third
    }

    /**
     * Restricts update download links strictly to official TinkeringDao/Citta GitHub Releases
     * URLs over HTTPS so neither a compromised node nor an unexpected redirect can point users
     * to an untrusted APK host.
     */
    fun sanitizeReleaseUrl(rawUrl: String?): String {
        val trimmed = rawUrl?.trim().orEmpty()
        if (trimmed.isEmpty()) return RELEASES_PAGE_URL
        val uri = try {
            URI(trimmed)
        } catch (_: Exception) {
            return RELEASES_PAGE_URL
        }
        val scheme = uri.scheme?.lowercase() ?: return RELEASES_PAGE_URL
        val host = uri.host?.lowercase() ?: return RELEASES_PAGE_URL
        val path = uri.path ?: return RELEASES_PAGE_URL
        if (scheme == "https" && host == "github.com" && path.startsWith("/TinkeringDao/Citta/releases")) {
            return trimmed
        }
        return RELEASES_PAGE_URL
    }

    fun parseGitHubReleaseJson(body: String, installedVersion: String): AppUpdateInfo? {
        val obj = runCatching { json.parseToJsonElement(body).jsonObject }.getOrNull() ?: return null
        val tagName = obj["tag_name"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
        if (!isNewerVersion(installedVersion, tagName)) return null

        val apkAssetUrl = obj["assets"]?.jsonArray
            ?.mapNotNull { it.jsonObject["browser_download_url"]?.jsonPrimitive?.contentOrNull }
            ?.firstOrNull { it.endsWith(".apk", ignoreCase = true) }

        val htmlUrl = obj["html_url"]?.jsonPrimitive?.contentOrNull
        val downloadUrl = sanitizeReleaseUrl(apkAssetUrl ?: htmlUrl)
        val notes = obj["body"]?.jsonPrimitive?.contentOrNull
            ?.lineSequence()
            ?.map { it.trim() }
            ?.firstOrNull { it.isNotBlank() && !it.startsWith("#") }
            ?.take(160)
            .orEmpty()

        return AppUpdateInfo(
            latestVersion = normalizeVersion(tagName),
            downloadUrl = downloadUrl,
            source = "github",
            releaseNotes = notes,
        )
    }

    fun selectBestUpdate(
        installedVersion: String,
        nodeVersion: String? = null,
        nodeReleaseUrl: String? = null,
        githubUpdate: AppUpdateInfo? = null,
    ): AppUpdateInfo? {
        val nodeCandidate = nodeVersion
            ?.takeIf { isNewerVersion(installedVersion, it) }
            ?.let {
                AppUpdateInfo(
                    latestVersion = normalizeVersion(it),
                    downloadUrl = sanitizeReleaseUrl(nodeReleaseUrl),
                    source = "node",
                )
            }

        val ghCandidate = githubUpdate
            ?.takeIf { isNewerVersion(installedVersion, it.latestVersion) }
            ?.copy(
                latestVersion = normalizeVersion(githubUpdate.latestVersion),
                downloadUrl = sanitizeReleaseUrl(githubUpdate.downloadUrl),
            )

        return when {
            nodeCandidate == null -> ghCandidate
            ghCandidate == null -> nodeCandidate
            isNewerVersion(ghCandidate.latestVersion, nodeCandidate.latestVersion) -> nodeCandidate
            else -> ghCandidate
        }
    }
}
