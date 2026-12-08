package dev.tinkeringdao.citta

import dev.tinkeringdao.citta.data.CittaEndpointPolicy
import dev.tinkeringdao.citta.theme.CittaPalettes
import dev.tinkeringdao.citta.theme.CittaThemeId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CittaPolicyAndThemeTest {
    @Test
    fun enforcesHttpsOnPublicAndTailscaleDomainsWhileAllowingPrivateLanHttp() {
        assertTrue(CittaEndpointPolicy.isAllowedUrl("https://citta.example.ts.net"))
        assertTrue(CittaEndpointPolicy.isAllowedUrl("https://citta.example.com"))
        assertTrue(CittaEndpointPolicy.isAllowedUrl("http://127.0.0.1:8000"))
        assertTrue(CittaEndpointPolicy.isAllowedUrl("http://10.0.0.12:8000"))
        assertTrue(CittaEndpointPolicy.isAllowedUrl("http://172.16.4.9:8000"))
        assertTrue(CittaEndpointPolicy.isAllowedUrl("http://citta.local:8000"))

        // Public domains & *.ts.net MUST reject cleartext HTTP
        assertFalse(CittaEndpointPolicy.isAllowedUrl("http://citta.example.ts.net"))
        assertFalse(CittaEndpointPolicy.isAllowedUrl("http://public.example.com:8000"))
        assertFalse(CittaEndpointPolicy.isAllowedUrl("file:///etc/passwd"))
        assertFalse(CittaEndpointPolicy.isAllowedUrl("javascript:alert(1)"))
    }

    @Test
    fun parsesPairingUriCleanly() {
        val uri = "citta://pair?v=1&code=abc123456789.secret987654&lan=http%3A%2F%2Fcitta.local%3A8000&ts=https%3A%2F%2Fcitta.example.ts.net"
        val parsed = CittaEndpointPolicy.parsePairingUri(uri)
        assertNotNull(parsed)
        assertEquals("abc123456789.secret987654", parsed!!.code)
        assertEquals("http://citta.local:8000", parsed.lanUrl)
        assertEquals("https://citta.example.ts.net", parsed.tailscaleUrl)

        assertNull(CittaEndpointPolicy.parsePairingUri("https://evil.example/pair?code=short"))
    }

    @Test
    fun allFiveOmarchyThemesResolveCleanly() {
        assertEquals(5, CittaPalettes.all.size)
        for (id in CittaThemeId.entries) {
            val palette = CittaPalettes.forId(id)
            assertEquals(id, palette.id)
            assertEquals(id, CittaThemeId.fromKey(id.storageKey))
        }
        assertFalse(CittaPalettes.PaperLight.isDark)
        assertTrue(CittaPalettes.OledMatte.isDark)
    }
}
