package dev.tinkeringdao.citta

import dev.tinkeringdao.citta.data.AppUpdateInfo
import dev.tinkeringdao.citta.data.AppUpdatePolicy
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdatePolicyTest {
    @Test
    fun comparesSemVerStringsReliably() {
        assertTrue(AppUpdatePolicy.isNewerVersion("1.1.0", "1.2.0"))
        assertTrue(AppUpdatePolicy.isNewerVersion("1.1.0", "v1.2.0"))
        assertTrue(AppUpdatePolicy.isNewerVersion("1.1.0", "2.0.0"))
        assertTrue(AppUpdatePolicy.isNewerVersion("1.1.0", "1.1.1"))
        assertFalse(AppUpdatePolicy.isNewerVersion("1.2.0", "1.2.0"))
        assertFalse(AppUpdatePolicy.isNewerVersion("1.2.0", "1.1.9"))
        assertFalse(AppUpdatePolicy.isNewerVersion("1.2.0", "not-a-version"))
    }

    @Test
    fun restrictsDownloadUrlsToOfficialGitHubReleases() {
        val officialApk = "https://github.com/TinkeringDao/Citta/releases/download/v1.2.0/citta-v1.2.0.apk"
        assertEquals(officialApk, AppUpdatePolicy.sanitizeReleaseUrl(officialApk))

        val officialTag = "https://github.com/TinkeringDao/Citta/releases/tag/v1.2.0"
        assertEquals(officialTag, AppUpdatePolicy.sanitizeReleaseUrl(officialTag))

        // Untrusted or non-HTTPS URLs must fall back to the official releases page
        assertEquals(
            AppUpdatePolicy.RELEASES_PAGE_URL,
            AppUpdatePolicy.sanitizeReleaseUrl("https://evil.example/citta.apk"),
        )
        assertEquals(
            AppUpdatePolicy.RELEASES_PAGE_URL,
            AppUpdatePolicy.sanitizeReleaseUrl("http://github.com/TinkeringDao/Citta/releases/latest"),
        )
        assertEquals(
            AppUpdatePolicy.RELEASES_PAGE_URL,
            AppUpdatePolicy.sanitizeReleaseUrl("https://github.com/other/repo/releases/latest"),
        )
    }

    @Test
    fun parsesGitHubReleaseJsonAndPrefersApkAsset() {
        val payload = """
            {
              "tag_name": "v1.3.0",
              "html_url": "https://github.com/TinkeringDao/Citta/releases/tag/v1.3.0",
              "body": "## Highlights\nAdds offline export and claim verification.",
              "assets": [
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/TinkeringDao/Citta/releases/download/v1.3.0/SHA256SUMS.txt"},
                {"name": "citta-v1.3.0.apk", "browser_download_url": "https://github.com/TinkeringDao/Citta/releases/download/v1.3.0/citta-v1.3.0.apk"}
              ]
            }
        """.trimIndent()

        val info = AppUpdatePolicy.parseGitHubReleaseJson(payload, "1.2.0")
        assertNotNull(info)
        assertEquals("1.3.0", info!!.latestVersion)
        assertEquals(
            "https://github.com/TinkeringDao/Citta/releases/download/v1.3.0/citta-v1.3.0.apk",
            info.downloadUrl,
        )
        assertEquals("github", info.source)
        assertEquals("Adds offline export and claim verification.", info.releaseNotes)

        // Already up to date -> null
        assertNull(AppUpdatePolicy.parseGitHubReleaseJson(payload, "1.3.0"))
        assertNull(AppUpdatePolicy.parseGitHubReleaseJson(payload, "1.4.0"))
    }

    @Test
    fun selectsHighestNewerUpdateAcrossNodeAndGitHub() {
        val fromNodeOnly = AppUpdatePolicy.selectBestUpdate(
            installedVersion = "1.1.0",
            nodeVersion = "1.2.0",
            nodeReleaseUrl = "https://github.com/TinkeringDao/Citta/releases/latest",
            githubUpdate = null,
        )
        assertNotNull(fromNodeOnly)
        assertEquals("1.2.0", fromNodeOnly!!.latestVersion)
        assertEquals("node", fromNodeOnly.source)

        val ghTie = AppUpdateInfo(
            latestVersion = "1.2.0",
            downloadUrl = "https://github.com/TinkeringDao/Citta/releases/download/v1.2.0/citta-v1.2.0.apk",
            source = "github",
        )
        val tieWinner = AppUpdatePolicy.selectBestUpdate(
            installedVersion = "1.1.0",
            nodeVersion = "1.2.0",
            nodeReleaseUrl = AppUpdatePolicy.RELEASES_PAGE_URL,
            githubUpdate = ghTie,
        )
        assertEquals("github", tieWinner!!.source)

        val nodeAhead = AppUpdatePolicy.selectBestUpdate(
            installedVersion = "1.1.0",
            nodeVersion = "1.3.0",
            nodeReleaseUrl = AppUpdatePolicy.RELEASES_PAGE_URL,
            githubUpdate = ghTie,
        )
        assertEquals("1.3.0", nodeAhead!!.latestVersion)
        assertEquals("node", nodeAhead.source)
    }
}
