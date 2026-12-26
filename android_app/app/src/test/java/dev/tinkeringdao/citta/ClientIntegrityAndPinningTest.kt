package dev.tinkeringdao.citta

import android.content.SharedPreferences
import dev.tinkeringdao.citta.data.CittaEndpointPolicy
import dev.tinkeringdao.citta.data.CittaRepository
import dev.tinkeringdao.citta.data.SecurePrefs
import dev.tinkeringdao.citta.security.ClientIntegrity
import kotlinx.coroutines.test.runTest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.lang.reflect.Proxy
import java.net.URLEncoder

class ClientIntegrityAndPinningTest {

    companion object {
        private const val VALID_PIN = "sha256/47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU="
        private const val OVERRIDE_PIN = "sha256/BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBA="
    }

    @Test
    fun grapheneOsAndCustomRomMapsWithoutFridaPassCleanly() {
        val customRomMaps = """
            55c1a00000-55c1a08000 r-xp 00000000 fe:00 1042 /system/bin/app_process64
            7f8b100000-7f8b145000 r-xp 00000000 fe:00 2184 /system/lib64/libsuspend.so
            7f8b200000-7f8b210000 r--p 00000000 fe:00 3102 /system/xbin/su
            7f8b300000-7f8b350000 r-xp 00000000 fe:00 4110 /product/app/Vanadium/Vanadium.apk
            7f8b400000-7f8b420000 r-xp 00000000 fe:00 5001 /apex/com.android.art/lib64/libart.so
        """.trimIndent()
        val cleanStatus = """
            Name:	dev.tinkeringdao.citta
            State:	S (sleeping)
            Tgid:	14820
            Pid:	14820
            TracerPid:	0
            Uid:	10245	10245	10245	10245
        """.trimIndent()

        val report = ClientIntegrity.inspect(
            isDebugBuild = false,
            mapsProvider = { customRomMaps },
            statusProvider = { cleanStatus },
        )

        assertFalse(report.instrumentationDetected)
        assertEquals("", report.reason)
    }

    @Test
    fun releaseBuildDetectsFridaLibrariesAndPtraceDebugger() {
        val cleanStatus = "Name:\tcitta\nTracerPid:\t0\n"
        val fridaPayloads = listOf(
            "7f8a120000-7f8a980000 r-xp 00000000 fe:01 123 /data/local/tmp/re.frida.server/frida-agent-64.so",
            "7f8a120000-7f8a980000 r-xp 00000000 fe:01 456 /data/app/lib/arm64/libFRIDA-GADGET.so",
            "7f8a990000-7f8a994000 rw-p 00000000 00:00 0 [anon:gum-js-loop]",
            "7f8a995000-7f8a999000 r-xp 00000000 fe:01 789 /data/local/tmp/linjector-42",
        )
        for (maps in fridaPayloads) {
            val report = ClientIntegrity.inspect(
                isDebugBuild = false,
                mapsProvider = { maps },
                statusProvider = { cleanStatus },
            )
            assertTrue("Expected detection for: $maps", report.instrumentationDetected)
            assertEquals("active_instrumentation_library", report.reason)
        }

        val tracedStatus = """
            Name:	dev.tinkeringdao.citta
            State:	t (tracing stop)
            TracerPid:	24192
            Uid:	10245
        """.trimIndent()
        val ptraceReport = ClientIntegrity.inspect(
            isDebugBuild = false,
            mapsProvider = { "/apex/com.android.art/lib64/libart.so" },
            statusProvider = { tracedStatus },
        )
        assertTrue(ptraceReport.instrumentationDetected)
        assertEquals("active_ptrace_debugger", ptraceReport.reason)
    }

    @Test
    fun debugBuildPermitsDebuggerAndInstrumentationForDevelopment() {
        val report = ClientIntegrity.inspect(
            isDebugBuild = true,
            mapsProvider = { "/data/local/tmp/frida-agent-64.so\n[anon:gum-js-loop]" },
            statusProvider = { "TracerPid:\t9999\n" },
        )
        assertFalse(report.instrumentationDetected)
        assertEquals("", report.reason)
    }

    @Test
    fun securePrefsWithholdsTokenNonDestructivelyWhileInstrumentedAndRestoresAfterDetach() {
        val backing = mutableMapOf<String, Any?>(
            "token_ct" to "ct_aes256_gcm_b64",
            "token_iv" to "iv_aes256_gcm_b64",
        )
        val fakePrefs = inMemorySharedPreferences(backing)
        var fridaAttached = true
        var decryptCalls = 0

        val prefs = SecurePrefs(
            prefs = fakePrefs,
            integrityCheck = { fridaAttached },
            decryptStoredToken = { ct, iv ->
                decryptCalls++
                "token:$ct:$iv"
            },
        )

        assertTrue(prefs.isInstrumentationPaused())
        assertNull(prefs.readDeviceToken())
        assertEquals(0, decryptCalls)
        // Stored ciphertext and IV must NOT be wiped
        assertEquals("ct_aes256_gcm_b64", backing["token_ct"])
        assertEquals("iv_aes256_gcm_b64", backing["token_iv"])

        // Once Frida detaches on next launch, the token decrypts normally again
        fridaAttached = false
        assertFalse(prefs.isInstrumentationPaused())
        assertEquals("token:ct_aes256_gcm_b64:iv_aes256_gcm_b64", prefs.readDeviceToken())
        assertEquals(1, decryptCalls)
    }

    @Test
    fun securePrefsSkipsIntegrityProcInspectionWhenUnpairedWithoutStoredCiphertext() {
        val backing = mutableMapOf<String, Any?>()
        var integrityInspections = 0
        val prefs = SecurePrefs(
            prefs = inMemorySharedPreferences(backing),
            integrityCheck = {
                integrityInspections++
                false
            },
            decryptStoredToken = { ct, iv -> "token:$ct:$iv" },
        )

        // Unpaired / Offline Explorer mode: zero /proc/self/maps inspection calls
        assertNull(prefs.readDeviceToken())
        assertEquals(0, integrityInspections)

        // Once paired ciphertext exists, integrityCheck runs on read
        backing["token_ct"] = "ct_b64"
        backing["token_iv"] = "iv_b64"
        assertEquals("token:ct_b64:iv_b64", prefs.readDeviceToken())
        assertEquals(1, integrityInspections)
    }


    @Test
    fun securePrefsSavesValidSpkiPinRejectsInvalidAndClearsOnSessionReset() {
        val backing = mutableMapOf<String, Any?>(
            "token_ct" to "ct_blob",
            "token_iv" to "iv_blob",
        )
        val prefs = SecurePrefs(
            prefs = inMemorySharedPreferences(backing),
            integrityCheck = { false },
        )

        assertEquals("", prefs.tlsSpkiPin())
        prefs.saveTlsSpkiPin("  $VALID_PIN  ")
        assertEquals(VALID_PIN, prefs.tlsSpkiPin())

        // Invalid pin removes stored pin
        prefs.saveTlsSpkiPin("md5/47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=")
        assertEquals("", prefs.tlsSpkiPin())

        // Re-save valid pin, then clearSession() wipes both token and pin
        prefs.saveTlsSpkiPin(VALID_PIN)
        assertEquals(VALID_PIN, prefs.tlsSpkiPin())
        prefs.clearSession()
        assertEquals("", prefs.tlsSpkiPin())
        assertNull(backing["token_ct"])
        assertNull(backing["token_iv"])
    }

    @Test
    fun spkiPinValidationAndPairingUriParserEnforceStrictFormat() {
        assertTrue(CittaEndpointPolicy.isValidSpkiPin(VALID_PIN))
        assertTrue(CittaEndpointPolicy.isValidSpkiPin("  $VALID_PIN\n"))

        val malformedPins = listOf(
            "",
            "   ",
            "md5/47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=",
            "sha1/47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=",
            "sha256/47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU",
            "sha256/short=",
            "sha256/47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuF==",
            "sha256/47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU=",
            "sha256/' OR 1=1--",
            "<script>alert(1)</script>",
        )
        for (bad in malformedPins) {
            assertFalse("Expected invalid pin: $bad", CittaEndpointPolicy.isValidSpkiPin(bad))
        }

        val encodedPin = URLEncoder.encode(VALID_PIN, "UTF-8")
        val uriWithEncodedPin =
            "citta://pair?v=1&code=abc123456789.secret987654&lan=http%3A%2F%2Fcitta.local%3A8000&ts=https%3A%2F%2Fcitta.example.ts.net&pin=$encodedPin"
        val parsedEncoded = CittaEndpointPolicy.parsePairingUri(uriWithEncodedPin)
        assertNotNull(parsedEncoded)
        assertEquals(VALID_PIN, parsedEncoded!!.tlsSpkiPin)

        val uriWithRawPin =
            "citta://pair?v=1&code=abc123456789.secret987654&lan=http%3A%2F%2F192.0.2.10%3A8000&ts=https%3A%2F%2Fcitta.example.ts.net&pin=$VALID_PIN"
        val parsedRaw = CittaEndpointPolicy.parsePairingUri(uriWithRawPin)
        assertNotNull(parsedRaw)
        assertEquals(VALID_PIN, parsedRaw!!.tlsSpkiPin)

        val mixedEncodedPin = "sha256%2F47DEQpj8HBSa+/TImW%2B5JCeuQeRkm5NMpJWZG3hSuFU%3D"
        val uriWithMixedPin =
            "citta://pair?v=1&code=abc123456789.secret987654&ts=https%3A%2F%2Fcitta.example.ts.net&pin=$mixedEncodedPin"
        val parsedMixed = CittaEndpointPolicy.parsePairingUri(uriWithMixedPin)
        assertNotNull(parsedMixed)
        assertEquals(VALID_PIN, parsedMixed!!.tlsSpkiPin)

        val uriWithoutPin =
            "citta://pair?v=1&code=abc123456789.secret987654&ts=https%3A%2F%2Fcitta.example.ts.net"
        val parsedNoPin = CittaEndpointPolicy.parsePairingUri(uriWithoutPin)
        assertNotNull(parsedNoPin)
        assertEquals("", parsedNoPin!!.tlsSpkiPin)

        for (badQueryPin in listOf("md5%2Fdeadbeef", "%27%20OR%201%3D1--", "%3Cscript%3Ealert(1)%3C%2Fscript%3E", "sha256%2Ftruncated%3D")) {
            val uriBadPin =
                "citta://pair?v=1&code=abc123456789.secret987654&ts=https%3A%2F%2Fcitta.example.ts.net&pin=$badQueryPin"
            val parsedBad = CittaEndpointPolicy.parsePairingUri(uriBadPin)
            assertNotNull(parsedBad)
            assertEquals("", parsedBad!!.tlsSpkiPin)
        }
    }

    @Test
    fun clientForBasePinsStrictlyCittaHttpsHostLeavingLanHttpAndGitHubUnpinned() {
        val baseClient = OkHttpClient()

        val unpinnedRepo = CittaRepository()
        assertSame(baseClient, unpinnedRepo.clientForBase(baseClient, "https://citta.example.ts.net"))

        val pinnedRepo = CittaRepository(tlsPinProvider = { VALID_PIN })

        // Cleartext LAN HTTP endpoints return baseClient directly (0 allocations, unpinned)
        assertSame(baseClient, pinnedRepo.clientForBase(baseClient, "http://citta.local:8000"))
        assertSame(baseClient, pinnedRepo.clientForBase(baseClient, "http://192.0.2.10:8000"))
        assertTrue(baseClient.certificatePinner.pins.isEmpty())

        // Citta Node HTTPS endpoint gets CertificatePinner scoped strictly to its host
        val pinnedClient = pinnedRepo.clientForBase(baseClient, "https://Citta.Example.TS.Net.:8443")
        assertNotSame(baseClient, pinnedClient)
        val nodePins = pinnedClient.certificatePinner.findMatchingPins("citta.example.ts.net")
        assertEquals(1, nodePins.size)
        assertEquals(VALID_PIN, nodePins.single().toString())
        assertTrue(pinnedClient.certificatePinner.findMatchingPins("api.github.com").isEmpty())
        assertTrue(pinnedClient.certificatePinner.findMatchingPins("other.example.ts.net").isEmpty())

        // Initial one-time pairing claim honors pinOverride even before prefs stores the pin
        val claimClient = unpinnedRepo.clientForBase(
            baseClient = baseClient,
            baseUrl = "https://citta.example.ts.net",
            pinOverride = OVERRIDE_PIN,
        )
        assertNotSame(baseClient, claimClient)
        assertEquals(
            listOf(OVERRIDE_PIN),
            claimClient.certificatePinner.findMatchingPins("citta.example.ts.net").map { it.toString() },
        )
        assertTrue(claimClient.certificatePinner.findMatchingPins("api.github.com").isEmpty())

        // In-place unpinned re-pairing (pinOverride = "") bypasses stale tlsPinProvider and returns baseClient
        assertSame(
            baseClient,
            pinnedRepo.clientForBase(
                baseClient = baseClient,
                baseUrl = "https://citta.example.ts.net",
                pinOverride = "",
            ),
        )
    }

    @Test
    fun claimPairingWithEmptyPinBypassesStaleStoredPinWhileSteadyStateEnforcesIt() = runTest {
        val observedHostPins = mutableListOf<List<String>>()
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val callClient = chain.call().javaClass.getMethod("getClient").invoke(chain.call()) as OkHttpClient
                observedHostPins += callClient.certificatePinner
                    .findMatchingPins(chain.request().url.host)
                    .map { it.toString() }
                val body = if (chain.request().url.encodedPath == "/v1/pair/claim") {
                    """{"token":"citta_0123456789abcdef.secret","token_id":"0123456789abcdef","device_name":"Phone"}"""
                } else {
                    """{"status":"ok"}"""
                }
                Response.Builder()
                    .request(chain.request())
                    .protocol(Protocol.HTTP_1_1)
                    .code(200)
                    .message("OK")
                    .body(body.toResponseBody("application/json".toMediaType()))
                    .build()
            }
            .build()

        val pinnedRepo = CittaRepository(tlsPinProvider = { VALID_PIN })
        val clientField = CittaRepository::class.java.getDeclaredField("client").apply { isAccessible = true }
        clientField.set(pinnedRepo, fakeClient)

        // 1. Steady-state call passes pinOverride = null -> enforces stored VALID_PIN
        pinnedRepo.getJson("", "https://citta.example.ts.net", "citta_tok", "/v1/status")
        assertEquals(listOf(VALID_PIN), observedHostPins.last())

        // 2. Direct in-place unpinned re-pairing (tlsSpkiPin = "") must connect unpinned, NOT fall back to stale VALID_PIN
        pinnedRepo.claimPairing(
            lanUrl = "",
            tailscaleUrl = "https://citta.example.ts.net",
            code = "0123456789abcdef.secret",
            deviceName = "Phone",
            tlsSpkiPin = "",
        )
        assertEquals(emptyList<String>(), observedHostPins.last())

        // 3. Direct re-pairing with a new pin uses OVERRIDE_PIN instead of stale VALID_PIN
        pinnedRepo.claimPairing(
            lanUrl = "",
            tailscaleUrl = "https://citta.example.ts.net",
            code = "0123456789abcdef.secret",
            deviceName = "Phone",
            tlsSpkiPin = OVERRIDE_PIN,
        )
        assertEquals(listOf(OVERRIDE_PIN), observedHostPins.last())
    }

    private fun inMemorySharedPreferences(backing: MutableMap<String, Any?>): SharedPreferences {
        val loader = SharedPreferences::class.java.classLoader
        return Proxy.newProxyInstance(loader, arrayOf(SharedPreferences::class.java)) { _, method, args ->
            when (method.name) {
                "getString" -> (backing[args[0] as String] as? String) ?: (args[1] as? String)
                "getBoolean" -> (backing[args[0] as String] as? Boolean) ?: (args[1] as Boolean)
                "getLong" -> (backing[args[0] as String] as? Long) ?: (args[1] as Long)
                "getInt" -> (backing[args[0] as String] as? Int) ?: (args[1] as Int)
                "contains" -> backing.containsKey(args[0] as String)
                "getAll" -> backing.toMap()
                "edit" -> inMemoryEditor(backing)
                else -> null
            }
        } as SharedPreferences
    }

    private fun inMemoryEditor(backing: MutableMap<String, Any?>): SharedPreferences.Editor {
        val staged = mutableMapOf<String, Any?>()
        val removals = mutableSetOf<String>()
        var clearAll = false
        val loader = SharedPreferences.Editor::class.java.classLoader
        return Proxy.newProxyInstance(loader, arrayOf(SharedPreferences.Editor::class.java)) { proxy, method, args ->
            when (method.name) {
                "putString", "putBoolean", "putLong", "putInt", "putFloat" -> {
                    val key = args[0] as String
                    removals.remove(key)
                    staged[key] = args[1]
                    proxy
                }
                "remove" -> {
                    val key = args[0] as String
                    staged.remove(key)
                    removals.add(key)
                    proxy
                }
                "clear" -> {
                    clearAll = true
                    staged.clear()
                    removals.clear()
                    proxy
                }
                "apply" -> {
                    if (clearAll) backing.clear()
                    removals.forEach { backing.remove(it) }
                    staged.forEach { (k, v) ->
                        if (v == null) backing.remove(k) else backing[k] = v
                    }
                    null
                }
                "commit" -> {
                    if (clearAll) backing.clear()
                    removals.forEach { backing.remove(it) }
                    staged.forEach { (k, v) ->
                        if (v == null) backing.remove(k) else backing[k] = v
                    }
                    true
                }
                else -> proxy
            }
        } as SharedPreferences.Editor
    }
}
