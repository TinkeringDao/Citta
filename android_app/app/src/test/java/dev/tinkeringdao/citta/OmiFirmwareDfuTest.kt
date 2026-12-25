package dev.tinkeringdao.citta

import dev.tinkeringdao.citta.ble.OmiFirmwareDfuController
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class OmiFirmwareDfuTest {

    private fun buildZip(binBytes: ByteArray, includeManifest: Boolean = true): ByteArray {
        val baos = ByteArrayOutputStream()
        ZipOutputStream(baos).use { zos ->
            if (includeManifest) {
                zos.putNextEntry(ZipEntry("manifest.json"))
                val manifest = """{"format-version":0,"files":[{"image_index":0,"file":"omi.signed.bin"}]}"""
                zos.write(manifest.toByteArray(Charsets.UTF_8))
                zos.closeEntry()
            }
            zos.putNextEntry(ZipEntry("omi.signed.bin"))
            zos.write(binBytes)
            zos.closeEntry()
        }
        return baos.toByteArray()
    }

    private fun makeValidMcubootImage(size: Int = 8192): ByteArray {
        val buf = ByteArray(size) { 0x5A }
        // MCUboot magic 0x96F3B83D (LE: 3D B8 F3 96)
        buf[0] = 0x3D
        buf[1] = 0xB8.toByte()
        buf[2] = 0xF3.toByte()
        buf[3] = 0x96.toByte()
        return buf
    }

    @Test
    fun extractAndValidateZip_acceptsValidMcubootImageAndVerifiesSha256() {
        val img = makeValidMcubootImage(16384)
        val zip = buildZip(img)
        val sha = OmiFirmwareDfuController.sha256Hex(zip)

        val res = OmiFirmwareDfuController.extractAndValidateZip(zip, sha)
        assertTrue(res.isSuccess)
        val extracted = res.getOrThrow()
        assertEquals(0, extracted.imageIndex)
        assertEquals("omi.signed.bin", extracted.fileName)
        assertEquals(16384, extracted.binary.size)
        assertEquals(sha, extracted.zipSha256)
    }

    @Test
    fun extractAndValidateZip_rejectsShaMismatchBadMagicAndOversize() {
        val validZip = buildZip(makeValidMcubootImage(8192))
        assertTrue(OmiFirmwareDfuController.extractAndValidateZip(validZip, "0".repeat(64)).isFailure)

        val badMagic = ByteArray(8192) { 0x11 }
        assertTrue(OmiFirmwareDfuController.extractAndValidateZip(buildZip(badMagic), null).isFailure)

        val oversize = makeValidMcubootImage(0xE5E01)
        assertTrue(OmiFirmwareDfuController.extractAndValidateZip(buildZip(oversize), null).isFailure)
    }

    @Test
    fun extractAndValidateZip_selectsStringImageIndexZeroFromMultiCoreNordicManifest() {
        val appImg = makeValidMcubootImage(16384)
        val netImg = makeValidMcubootImage(8192)
        val baos = ByteArrayOutputStream()
        ZipOutputStream(baos).use { zos ->
            zos.putNextEntry(ZipEntry("manifest.json"))
            val manifest = """
                {
                  "format-version": 1,
                  "files": [
                    {"image_index": "1", "file": "ipc_radio.bin"},
                    {"image_index": "0", "file": "omi.signed.bin"}
                  ]
                }
            """.trimIndent()
            zos.write(manifest.toByteArray(Charsets.UTF_8))
            zos.closeEntry()
            zos.putNextEntry(ZipEntry("ipc_radio.bin"))
            zos.write(netImg)
            zos.closeEntry()
            zos.putNextEntry(ZipEntry("omi.signed.bin"))
            zos.write(appImg)
            zos.closeEntry()
        }
        val zip = baos.toByteArray()
        val sha = OmiFirmwareDfuController.sha256Hex(zip)
        val res = OmiFirmwareDfuController.extractAndValidateZip(zip, sha, requireSha256 = true)
        assertTrue(res.isSuccess)
        val extracted = res.getOrThrow()
        assertEquals(0, extracted.imageIndex)
        assertEquals("omi.signed.bin", extracted.fileName)
        assertEquals(16384, extracted.binary.size)
    }

    @Test
    fun checkBatterySafeForOta_allowsDockedChargingDespiteFrozenSoc() {
        assertNull(OmiFirmwareDfuController.checkBatterySafeForOta(batteryLevel = 1, isCharging = true))
        assertNull(OmiFirmwareDfuController.checkBatterySafeForOta(batteryLevel = null, isCharging = true, requireKnownLevel = true))
        assertNull(OmiFirmwareDfuController.checkBatterySafeForOta(batteryLevel = 30, isCharging = false))
        assertNull(OmiFirmwareDfuController.checkBatterySafeForOta(batteryLevel = null, isCharging = false))
        assertNotNull(OmiFirmwareDfuController.checkBatterySafeForOta(batteryLevel = null, isCharging = false, requireKnownLevel = true))

        val blocked = OmiFirmwareDfuController.checkBatterySafeForOta(batteryLevel = 29, isCharging = false)
        assertNotNull(blocked)
        assertTrue(blocked!!.contains("30%"))
    }
}
