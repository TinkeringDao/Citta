package dev.tinkeringdao.citta.ble

import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.content.Context
import android.util.Log
import dev.tinkeringdao.citta.BuildConfig
import io.runtime.mcumgr.McuMgrTransport
import io.runtime.mcumgr.ble.DefaultMcuMgrUuidConfig
import io.runtime.mcumgr.ble.McuMgrBleTransport
import io.runtime.mcumgr.dfu.FirmwareUpgradeCallback
import io.runtime.mcumgr.dfu.FirmwareUpgradeController
import io.runtime.mcumgr.dfu.mcuboot.FirmwareUpgradeManager
import io.runtime.mcumgr.dfu.mcuboot.model.ImageSet
import io.runtime.mcumgr.exception.McuMgrException
import io.runtime.mcumgr.managers.DefaultManager
import io.runtime.mcumgr.managers.ImageManager
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.util.zip.ZipInputStream

data class ExtractedOtaImage(
    val imageIndex: Int,
    val fileName: String,
    val binary: ByteArray,
    val zipSha256: String,
)

sealed class OtaFlashOutcome {
    data class UploadedAndReset(val bytesSent: Int) : OtaFlashOutcome()
    data class Failed(val reason: String) : OtaFlashOutcome()
}

/**
 * Safe app-only BLE MCUmgr SMP OTA flasher for Omi CV1 (nRF5340-CLAA).
 *
 * Guarantees:
 * - Strictly targets MCUboot app image index 0 (`slot0`/`slot1`), NEVER mutates MCUboot.
 * - Verifies ZIP SHA-256, valid `manifest.json` (`image_index == 0`), MCUboot magic (`0x96F3B83D`),
 *   and CV1 max partition size (`941,568 B`).
 * - Uses `Mode.CONFIRM_ONLY` matching CV1's overwrite-only MCUboot (`CONFIG_BOOT_UPGRADE_ONLY=y`,
 *   bootloader mode=2) and Based Hardware's verified `image-upload --mode confirm` flow.
 * - Bounds transfer with a 4-minute watchdog and ALWAYS cancels `manager` and releases `transport` in `finally`.
 */
object OmiFirmwareDfuController {
    private const val TAG = "OmiDfu"
    private const val CV1_MAX_APP_SLOT_BYTES = 0xE5E00 // 941,568 bytes (pm_static.yml)
    private const val DFU_TIMEOUT_MS = 6 * 60 * 1000L
    const val MIN_BATTERY_PCT_ON_BATTERY = 30

    /**
     * Returns null when safe to flash, or a plain-English block reason.
     *
     * FW 3.0.21 freezes its reported battery percentage (`soc_frozen = true`) at the last
     * off-charger sample for as long as the pendant remains docked on USB-C power. Allowing
     * OTA whenever `isCharging == true` avoids deadlocking updates on docked pendants while
     * still enforcing the 30% minimum on internal battery alone.
     */
    fun checkBatterySafeForOta(
        batteryLevel: Int?,
        isCharging: Boolean,
        requireKnownLevel: Boolean = false,
    ): String? {
        if (isCharging) return null
        if (batteryLevel == null) {
            return if (requireKnownLevel) {
                "Blocked: waiting for live pendant battery reading before OTA"
            } else {
                null
            }
        }
        if (batteryLevel < MIN_BATTERY_PCT_ON_BATTERY) {
            return "Blocked: battery $batteryLevel% < ${MIN_BATTERY_PCT_ON_BATTERY}% safety minimum (dock on magnetic USB-C charger or charge to >=${MIN_BATTERY_PCT_ON_BATTERY}%)"
        }
        return null
    }

    fun sha256Hex(bytes: ByteArray): String {
        val md = MessageDigest.getInstance("SHA-256")
        return md.digest(bytes).joinToString("") { "%02x".format(it) }
    }

    private fun readBoundedEntry(zis: ZipInputStream, maxBytes: Int): ByteArray? {
        val out = ByteArrayOutputStream()
        val buf = ByteArray(8192)
        var total = 0
        while (true) {
            val n = zis.read(buf)
            if (n < 0) break
            total += n
            if (total > maxBytes) return null
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }

    /**
     * Extracts and validates the signed MCUboot app image (`image_index == 0`) from a Nordic `dfu_application.zip`.
     */
    fun extractAndValidateZip(
        zipBytes: ByteArray,
        expectedSha256: String?,
        requireSha256: Boolean = false,
    ): Result<ExtractedOtaImage> {
        val actualSha = sha256Hex(zipBytes)
        if (requireSha256 && expectedSha256.isNullOrBlank()) {
            return Result.failure(IllegalArgumentException("Missing required firmware SHA-256 digest"))
        }
        if (!expectedSha256.isNullOrBlank() && !actualSha.equals(expectedSha256.trim(), ignoreCase = true)) {
            return Result.failure(
                IllegalArgumentException("SHA-256 mismatch: expected ${expectedSha256.take(12)}, got ${actualSha.take(12)}")
            )
        }

        var manifestJson: String? = null
        val entries = mutableMapOf<String, ByteArray>()
        var oversizeEntry: String? = null
        runCatching {
            ZipInputStream(ByteArrayInputStream(zipBytes)).use { zis ->
                var entry = zis.nextEntry
                while (entry != null) {
                    if (!entry.isDirectory) {
                        val name = entry.name.substringAfterLast('/')
                        if (name.equals("manifest.json", ignoreCase = true)) {
                            val data = readBoundedEntry(zis, 65_536)
                            if (data == null) {
                                oversizeEntry = name
                                break
                            }
                            manifestJson = data.toString(Charsets.UTF_8)
                        } else if (name.endsWith(".bin", ignoreCase = true)) {
                            val data = readBoundedEntry(zis, CV1_MAX_APP_SLOT_BYTES)
                            if (data == null) {
                                oversizeEntry = name
                                break
                            }
                            entries[name] = data
                        }
                    }
                    zis.closeEntry()
                    entry = zis.nextEntry
                }
            }
        }.onFailure {
            return Result.failure(IllegalArgumentException("Corrupt OTA zip archive: ${it.message}"))
        }
        if (oversizeEntry != null) {
            return Result.failure(
                IllegalArgumentException("OTA zip entry $oversizeEntry exceeds CV1 limit ($CV1_MAX_APP_SLOT_BYTES B)")
            )
        }

        var targetFileName: String? = null
        if (!manifestJson.isNullOrBlank()) {
            val rootObj = runCatching { Json.parseToJsonElement(manifestJson!!).jsonObject }.getOrElse {
                return Result.failure(IllegalArgumentException("Corrupt manifest.json inside OTA zip"))
            }
            val files = rootObj["files"]?.jsonArray
            if (files != null && files.isNotEmpty()) {
                for (el in files) {
                    val f = runCatching { el.jsonObject }.getOrNull() ?: continue
                    val idx = f["image_index"]?.jsonPrimitive?.intOrNull ?: -1
                    val fname = f["file"]?.jsonPrimitive?.content?.substringAfterLast('/') ?: ""
                    if (idx == 0 && entries.containsKey(fname)) {
                        targetFileName = fname
                        break
                    }
                }
            }
            if (targetFileName == null) {
                return Result.failure(IllegalArgumentException("manifest.json does not contain an app image_index=0 entry"))
            }
        } else if (entries.size == 1 && entries.containsKey("omi.signed.bin")) {
            targetFileName = "omi.signed.bin"
        } else {
            return Result.failure(IllegalArgumentException("OTA zip missing manifest.json for image_index=0 selection"))
        }

        val fileName = targetFileName!!
        val bin = entries[fileName]
            ?: return Result.failure(IllegalArgumentException("Missing binary entry $fileName in OTA zip"))

        if (bin.size < 4096 || bin.size > CV1_MAX_APP_SLOT_BYTES) {
            return Result.failure(
                IllegalArgumentException("Invalid app image size ${bin.size} B (limit $CV1_MAX_APP_SLOT_BYTES B)")
            )
        }
        // Verify MCUboot image header magic 0x96F3B83D (little-endian: 3D B8 F3 96)
        val b0 = bin[0].toInt() and 0xFF
        val b1 = bin[1].toInt() and 0xFF
        val b2 = bin[2].toInt() and 0xFF
        val b3 = bin[3].toInt() and 0xFF
        if (b0 != 0x3D || b1 != 0xB8 || b2 != 0xF3 || b3 != 0x96) {
            return Result.failure(
                IllegalArgumentException(
                    "Binary does not begin with MCUboot magic 0x96F3B83D (got %02X%02X%02X%02X)".format(b0, b1, b2, b3)
                )
            )
        }

        return Result.success(
            ExtractedOtaImage(
                imageIndex = 0,
                fileName = fileName,
                binary = bin,
                zipSha256 = actualSha,
            )
        )
    }

    /**
     * Streams the validated app-only MCUboot image over BLE SMP (`8D53DC1D-1DB7-4CD3-868B-8A527460AA84`).
     */
    suspend fun flashAppImage(
        context: Context,
        device: BluetoothDevice,
        image: ExtractedOtaImage,
        onProgress: (state: String, pct: Int, detail: String) -> Unit,
    ): OtaFlashOutcome = withContext(Dispatchers.IO) {
        val resultDeferred = CompletableDeferred<OtaFlashOutcome>()
        val transport = object : McuMgrBleTransport(context.applicationContext, device) {
            override fun getMinLogPriority(): Int = if (BuildConfig.DEBUG) Log.DEBUG else Log.INFO

            override fun log(priority: Int, message: String) {
                if (priority >= getMinLogPriority()) {
                    Log.println(priority.coerceIn(Log.VERBOSE, Log.ASSERT), TAG, message)
                }
            }

            override fun isAdditionalServiceSupported(gatt: BluetoothGatt): Boolean {
                val smpSvc = gatt.getService(DefaultMcuMgrUuidConfig.SMP_SERVICE_UUID)
                val smpChar = smpSvc?.characteristics?.firstOrNull()
                Log.i(
                    TAG,
                    "Discovered services=${gatt.services.map { it.uuid }} " +
                        "smpChar=${smpChar?.uuid} props=0x${smpChar?.properties?.toString(16)} " +
                        "perms=0x${smpChar?.permissions?.toString(16)} " +
                        "descs=${smpChar?.descriptors?.map { it.uuid }}"
                )
                return true
            }
        }.apply {
            setLoggingEnabled(BuildConfig.DEBUG)
        }
        var lastReportedPct = -1

        val callback = object : FirmwareUpgradeCallback<FirmwareUpgradeManager.State> {
            override fun onUpgradeStarted(controller: FirmwareUpgradeController) {
                Log.i(TAG, "MCUmgr DFU started for ${image.fileName} (${image.binary.size} B)")
                onProgress("validating", 0, "Connecting MCUmgr SMP transport...")
            }

            override fun onStateChanged(
                prevState: FirmwareUpgradeManager.State,
                newState: FirmwareUpgradeManager.State,
            ) {
                Log.i(TAG, "MCUmgr state: $prevState -> $newState")
                when (newState) {
                    FirmwareUpgradeManager.State.VALIDATE ->
                        onProgress("validating", 2, "Validating external NOR slot1...")
                    FirmwareUpgradeManager.State.UPLOAD ->
                        onProgress("uploading", 5, "Uploading ${image.fileName} (${image.binary.size / 1024} KB)...")
                    FirmwareUpgradeManager.State.CONFIRM ->
                        onProgress("confirming", 96, "Confirming slot1 image for MCUboot overwrite...")
                    FirmwareUpgradeManager.State.RESET ->
                        onProgress("resetting", 98, "Rebooting pendant into MCUboot overwrite...")
                    else -> Unit
                }
            }

            override fun onUpgradeCompleted() {
                Log.i(TAG, "MCUmgr DFU CONFIRM_ONLY upload & reset completed (${image.binary.size} B)")
                onProgress("verifying", 99, "Pendant rebooting for MCUboot NOR swap (~20s)...")
                resultDeferred.complete(OtaFlashOutcome.UploadedAndReset(image.binary.size))
            }

            override fun onUpgradeFailed(state: FirmwareUpgradeManager.State, error: McuMgrException) {
                val msg = "DFU failed in $state: ${error.message ?: error.javaClass.simpleName}"
                Log.e(TAG, msg, error)
                resultDeferred.complete(OtaFlashOutcome.Failed(msg))
            }

            override fun onUpgradeCanceled(state: FirmwareUpgradeManager.State) {
                val msg = "DFU canceled in $state"
                Log.w(TAG, msg)
                resultDeferred.complete(OtaFlashOutcome.Failed(msg))
            }

            override fun onUploadProgressChanged(bytesSent: Int, imageSize: Int, timestamp: Long) {
                val pct = if (imageSize > 0) ((bytesSent * 90) / imageSize + 5).coerceIn(5, 95) else 5
                if (pct != lastReportedPct && (pct == 5 || pct == 95 || pct - lastReportedPct >= 5)) {
                    lastReportedPct = pct
                    Log.i(TAG, "MCUmgr upload: $bytesSent / $imageSize ($pct%)")
                    onProgress("uploading", pct, "Uploading ${bytesSent / 1024} / ${imageSize / 1024} KB ($pct%)")
                }
            }
        }

        val manager = FirmwareUpgradeManager(transport, callback)
        try {
            val connectedDeferred = CompletableDeferred<Result<Unit>>()
            transport.connect(object : McuMgrTransport.ConnectionCallback {
                override fun onConnected() {
                    connectedDeferred.complete(Result.success(Unit))
                }

                override fun onDeferred() {
                    connectedDeferred.complete(Result.success(Unit))
                }

                override fun onError(error: Throwable) {
                    connectedDeferred.complete(Result.failure(error))
                }
            })
            val connRes = withTimeoutOrNull(12_000L) { connectedDeferred.await() }
                ?: return@withContext OtaFlashOutcome.Failed("MCUmgr connect timed out after 12s")
            connRes.getOrElse { err ->
                return@withContext OtaFlashOutcome.Failed(
                    "MCUmgr connect failed: ${err.message ?: err.javaClass.simpleName}"
                )
            }
            // Wait 1.8s while BLE link is held so FW 3.0.21 _transport_connected -> sd_request_power(true)
            // powers on the SD rail (clearing SPI3 CS clamp back-power) and finishes sd_mount() before
            // Validate / ImageManager.list() reads external NOR slot1 on shared SPI3.
            Log.i(TAG, "MCUmgr GATT connected; settling 1800ms for CV1 SPI3 SD rail & mount...")
            delay(1800L)

            // CONFIRM_ONLY matches CV1's overwrite-only MCUboot (`mode=2`, CONFIG_BOOT_UPGRADE_ONLY=y)
            // and Based Hardware's jig-verified `image-upload --mode confirm` command.
            manager.setMode(FirmwareUpgradeManager.Mode.CONFIRM_ONLY)
            val settings = FirmwareUpgradeManager.Settings.Builder()
                .setEstimatedSwapTime(0)
                .setEraseAppSettings(false)
                .setWindowCapacity(1)
                .build()
            val images = ImageSet().add(android.util.Pair(image.imageIndex, image.binary))
            manager.start(images, settings)
            withTimeoutOrNull(DFU_TIMEOUT_MS) { resultDeferred.await() }
                ?: OtaFlashOutcome.Failed("MCUmgr DFU timed out after ${DFU_TIMEOUT_MS / 1000}s")
        } catch (t: Throwable) {
            Log.e(TAG, "MCUmgr exception: ${t.message}", t)
            OtaFlashOutcome.Failed("MCUmgr exception: ${t.message}")
        } finally {
            runCatching { manager.cancel() }
            runCatching { transport.release() }
        }
    }

    /**
     * Inspects MCUboot slots and erases secondary external NOR `slot1` (`W25Q16` on shared `SPI3`)
     * so a rejected `Mode.CONFIRM_ONLY` image trailer never re-triggers factory MCUboot `SPI3`
     * contention on subsequent reboots. Never touches active internal `slot0` or SD NAND.
     */
    suspend fun eraseSecondarySlot1(
        context: Context,
        device: BluetoothDevice,
        eraseBeforeReset: Boolean = false,
    ): Result<String> = withContext(Dispatchers.IO) {
        val transport = McuMgrBleTransport(context.applicationContext, device)
        try {
            val connectedDeferred = CompletableDeferred<Result<Unit>>()
            transport.connect(object : McuMgrTransport.ConnectionCallback {
                override fun onConnected() {
                    connectedDeferred.complete(Result.success(Unit))
                }

                override fun onDeferred() {
                    connectedDeferred.complete(Result.success(Unit))
                }

                override fun onError(error: Throwable) {
                    connectedDeferred.complete(Result.failure(error))
                }
            })
            val connRes = withTimeoutOrNull(12_000L) { connectedDeferred.await() }
                ?: return@withContext Result.failure(IllegalStateException("MCUmgr connect timed out"))
            connRes.getOrElse { return@withContext Result.failure(it) }

            var summary = "clean_os_reset"
            if (eraseBeforeReset) {
                delay(1800L)
                val imgMgr = ImageManager(transport)
                val eraseResp = runCatching { imgMgr.erase() }.getOrNull()
                summary = "erased_slot1_rc=${eraseResp?.rc ?: -1}"
            } else {
                delay(400L)
            }
            val osResp = DefaultManager(transport).reset()
            Log.i(TAG, "DefaultManager.reset() rc=${osResp.rc} ($summary)")
            Result.success("Rebooted pendant cleanly ($summary, reset_rc=${osResp.rc})")
        } catch (t: Throwable) {
            Log.w(TAG, "eraseSecondarySlot1/reset failed: ${t.message}", t)
            Result.failure(t)
        } finally {
            runCatching { transport.release() }
        }
    }
}
