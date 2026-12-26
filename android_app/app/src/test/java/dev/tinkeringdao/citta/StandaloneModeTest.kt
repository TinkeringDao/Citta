package dev.tinkeringdao.citta

import dev.tinkeringdao.citta.standalone.OmiOpusDecoder
import dev.tinkeringdao.citta.standalone.OnDeviceExtractor
import dev.tinkeringdao.citta.standalone.OnDeviceModelArtifact
import dev.tinkeringdao.citta.standalone.OnDeviceModelManager
import dev.tinkeringdao.citta.standalone.OnDeviceModelSpec
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder

class StandaloneModeTest {
    @Test
    fun onDeviceExtractor_extractsWakeTodosFirstPersonAndWaitingOnCleanly() {
        val transcript = "Hey Citta, remind me to renew the passport next Tuesday. " +
            "I need to send the invoice tomorrow. " +
            "Sam promised to send the final CAD drawing."
        val res = OnDeviceExtractor.extract(transcript, ownerName = "Alex")

        assertEquals(2, res.todos.size)
        assertTrue(res.todos[0].title.contains("renew the passport", ignoreCase = true))
        assertEquals("next Tuesday", res.todos[0].dueHint)
        assertTrue(res.todos[1].title.contains("send the invoice", ignoreCase = true))
        assertEquals("tomorrow", res.todos[1].dueHint)

        assertEquals(1, res.waitingOn.size)
        assertEquals("Sam", res.waitingOn[0].person)
        assertTrue(res.waitingOn[0].item.contains("final CAD drawing", ignoreCase = true))
    }

    @Test
    fun onDeviceExtractor_foldsGermanUmlautsAndSanitizesFts5Query() {
        assertEquals("fuer muenchen strasse oeffnen", OnDeviceExtractor.normalizeGerman("Für München Straße öffnen"))
        val q = OnDeviceExtractor.sanitizeFtsQuery("Büro: (passwort) OR \"test\"?")
        assertTrue(q.contains("\"buero\""))
        assertTrue(q.contains("\"passwort\""))
        assertTrue(q.contains("\"test\""))
    }

    @Test
    fun omiOpusDecoder_buildsValidRfc7845OpusHeadAndComputesRms() {
        val head = OmiOpusDecoder.buildOpusHead(sampleRateHz = 16_000, channels = 1)
        assertEquals(19, head.size)
        assertEquals("OpusHead", String(head, 0, 8, Charsets.US_ASCII))
        assertEquals(1.toByte(), head[8])
        assertEquals(1.toByte(), head[9])
        val rate = ByteBuffer.wrap(head, 12, 4).order(ByteOrder.LITTLE_ENDIAN).int
        assertEquals(16_000, rate)

        assertEquals(0f, OmiOpusDecoder.computeRms(FloatArray(0)), 0.0001f)
        assertEquals(0.5f, OmiOpusDecoder.computeRms(floatArrayOf(0.5f, -0.5f, 0.5f, -0.5f)), 0.0001f)
    }

    @Test
    fun onDeviceModelManager_rejectsNonHttpsUrlsAndSanitizesModelPaths() = runTest {
        val tmpRoot = File(System.getProperty("java.io.tmpdir"), "citta_model_mgr_test_${System.nanoTime()}")
        try {
            val mgr = OnDeviceModelManager(tmpRoot)
            val badSpec = OnDeviceModelSpec(
                id = "../evil/model",
                stage = "asr",
                displayName = "Bad",
                description = "Bad",
                totalSizeMb = 1,
                artifacts = listOf(
                    OnDeviceModelArtifact("a.bin", "http://insecure.example/a.bin", "", 1),
                ),
            )
            assertEquals(tmpRoot, mgr.modelDir(badSpec.id).parentFile)
            val result = mgr.downloadModel(badSpec)
            assertTrue(result.isFailure)
        } finally {
            tmpRoot.deleteRecursively()
        }
    }
}
