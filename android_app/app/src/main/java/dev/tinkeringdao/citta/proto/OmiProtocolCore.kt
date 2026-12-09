package dev.tinkeringdao.citta.proto

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID

/**
 * Pure-Kotlin binary protocol core for Based Hardware Omi Consumer CV1 (nRF5340, FW 3.0.20+).
 *
 * Implements:
 * 1. Canonical BLE GATT UUIDs and opcodes for live audio, settings, battery, DIS, button, haptic,
 *    time sync, telemetry, and Gen-3 SD NAND Ring Custody storage.
 * 2. Semver safety gate rejecting `CMD_RING_ADVANCE` on FW < 3.0.20 (where 0x12 deleted files).
 * 3. Big-Endian 31-byte and 41-byte `NOTIFY_INFO (0x02)` parsing, `CMD_RING_READ (0x11)`,
 *    version-gated `CMD_RING_ADVANCE (0x12, 9B)` / `CMD_RING_ADVANCE_ID (0x15, 17B)`,
 *    and 36-record corrupt-sector step-over arithmetic.
 * 4. Fragment reassembly for live `19B10001` BLE audio packets (`PacketAssembler`) and
 *    variable-MTU `NOTIFY_DATA (0x03)` SD streams (`RingStreamReassembler`).
 * 5. 444-byte Gen-3 SD NAND record unpacking with bit-31 cold-boot uptime reconciliation,
 *    byte-439 `0x00` sentinel safety, and `0xFE` offline button marker extraction.
 * 6. RFC 7539 / CryptoCell-312 compatible ChaCha20 XOR stream cipher over 440-byte payloads.
 */
object OmiProtocolCore {
    // Primary BLE GATT Services & Characteristics
    val AUDIO_SERVICE_UUID: UUID = UUID.fromString("19B10000-E8F2-537E-4F6C-D104768A1214")
    val AUDIO_DATA_STREAM_UUID: UUID = UUID.fromString("19B10001-E8F2-537E-4F6C-D104768A1214")
    val AUDIO_CODEC_UUID: UUID = UUID.fromString("19B10002-E8F2-537E-4F6C-D104768A1214")

    val SETTINGS_SERVICE_UUID: UUID = UUID.fromString("19B10010-E8F2-537E-4F6C-D104768A1214")
    val CHARGING_STATE_UUID: UUID = UUID.fromString("19B10013-E8F2-537E-4F6C-D104768A1214")
    val CAPTURE_MUTE_UUID: UUID = UUID.fromString("19B10015-E8F2-537E-4F6C-D104768A1214")

    val TIME_SYNC_SERVICE_UUID: UUID = UUID.fromString("19B10030-E8F2-537E-4F6C-D104768A1214")
    val TIME_SYNC_WRITE_UUID: UUID = UUID.fromString("19B10031-E8F2-537E-4F6C-D104768A1214")

    val TELEMETRY_SERVICE_UUID: UUID = UUID.fromString("19B10040-E8F2-537E-4F6C-D104768A1214")
    val DEVICE_TELEMETRY_UUID: UUID = UUID.fromString("19B10041-E8F2-537E-4F6C-D104768A1214")

    val BATTERY_SERVICE_UUID: UUID = UUID.fromString("0000180F-0000-1000-8000-00805F9B34FB")
    val BATTERY_LEVEL_UUID: UUID = UUID.fromString("00002A19-0000-1000-8000-00805F9B34FB")

    val DEVICE_INFO_SERVICE_UUID: UUID = UUID.fromString("0000180A-0000-1000-8000-00805F9B34FB")
    val DIS_FIRMWARE_REV_UUID: UUID = UUID.fromString("00002A26-0000-1000-8000-00805F9B34FB")

    val BUTTON_SERVICE_UUID: UUID = UUID.fromString("23BA7924-0000-1000-7450-346EAC492E92")
    val BUTTON_TRIGGER_UUID: UUID = UUID.fromString("23BA7925-0000-1000-7450-346EAC492E92")

    val HAPTIC_SERVICE_UUID: UUID = UUID.fromString("CAB1AB95-2EA5-4F4D-BB56-874B72CFC984")
    val HAPTIC_PLAY_UUID: UUID = UUID.fromString("CAB1AB96-2EA5-4F4D-BB56-874B72CFC984")

    val STORAGE_SERVICE_UUID: UUID = UUID.fromString("30295780-4301-EABD-2904-2849ADFEAE43")
    val STORAGE_DATA_CTRL_UUID: UUID = UUID.fromString("30295781-4301-EABD-2904-2849ADFEAE43")
    val STORAGE_STATUS_UUID: UUID = UUID.fromString("30295782-4301-EABD-2904-2849ADFEAE43")

    val CCCD_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805F9B34FB")

    // SD NAND Ring Record Geometry
    const val RING_RECORD_BYTES: Int = 444
    const val RING_HEADER_BYTES: Int = 4
    const val RING_PAYLOAD_BYTES: Int = 440
    const val RING_CORRUPT_BATCH_SIZE: Long = 36L

    // Storage Control Commands (30295781)
    const val CMD_STOP_SYNC: Byte = 0x03
    const val CMD_RING_INFO: Byte = 0x10
    const val CMD_RING_READ: Byte = 0x11
    const val CMD_RING_ADVANCE: Byte = 0x12
    const val CMD_CUSTODY_ENABLE: Byte = 0x14
    const val CMD_RING_ADVANCE_ID: Byte = 0x15

    // Storage Notifications (30295781)
    const val NOTIFY_ACK: Int = 0x01
    const val NOTIFY_INFO: Int = 0x02
    const val NOTIFY_DATA: Int = 0x03
    const val NOTIFY_DONE: Int = 0x04
    const val NOTIFY_READ_BEGIN: Int = 0x05
    const val NOTIFY_LIVE_MARK: Int = 0x06

    const val OFFLINE_BUTTON_MARKER: Int = 0xFE

    private const val BIT31_UPTIME_MASK: Long = 0x8000_0000L
    private const val BIT31_VALUE_MASK: Long = 0x7FFF_FFFFL

    private val MIN_RING_CUSTODY_FW = SemVer(3, 0, 20)

    /** Parses `major.minor.patch` firmware revision strings (e.g. `"3.0.21"`, `"v3.0.24-rc1"`). */
    fun parseSemver(fwRev: String): SemVer? {
        val cleaned = fwRev.trim().removePrefix("v").removePrefix("V")
        if (cleaned.isEmpty()) return null
        val core = cleaned.split('-', '+', ' ').firstOrNull()?.takeIf { it.isNotEmpty() } ?: return null
        val parts = core.split('.')
        if (parts.size < 2) return null
        val major = parts[0].toIntOrNull()?.takeIf { it >= 0 } ?: return null
        val minor = parts[1].toIntOrNull()?.takeIf { it >= 0 } ?: return null
        val patch = (parts.getOrNull(2) ?: "0").toIntOrNull()?.takeIf { it >= 0 } ?: return null
        return SemVer(major, minor, patch)
    }

    /** Safety gate: FW < 3.0.20 used opcode `0x12` as destructive file delete. */
    fun isRingCustodySupported(fwRev: String): Boolean {
        val parsed = parseSemver(fwRev) ?: return false
        return parsed >= MIN_RING_CUSTODY_FW
    }

    /** Parses 31-byte (FW 3.0.20..3.0.23) or 41-byte (FW 3.0.24+) Big-Endian `NOTIFY_INFO (0x02)`. */
    fun parseRingInfo(raw: ByteArray): RingInfo? {
        if (raw.size < 31 || (raw[0].toInt() and 0xFF) != NOTIFY_INFO) return null
        val bb = ByteBuffer.wrap(raw).order(ByteOrder.BIG_ENDIAN)
        bb.get() // opcode 0x02
        val readSeq = bb.long
        val writeSeq = bb.long
        val capacityPackets = bb.int.toLong() and 0xFFFF_FFFFL
        val droppedPackets = bb.long
        val packetSize = bb.short.toInt() and 0xFFFF

        val caps: Int
        val contractVersion: Int
        val ringId: Long
        if (raw.size >= 41) {
            caps = raw[31].toInt() and 0xFF
            contractVersion = raw[32].toInt() and 0xFF
            ringId = ByteBuffer.wrap(raw, 33, 8).order(ByteOrder.BIG_ENDIAN).long
        } else {
            caps = 0
            contractVersion = 0
            ringId = 0L
        }

        return RingInfo(
            readSeq = readSeq,
            writeSeq = writeSeq,
            capacityPackets = capacityPackets,
            droppedPackets = droppedPackets,
            packetSize = packetSize,
            caps = caps,
            contractVersion = contractVersion,
            ringId = ringId,
        )
    }

    /** Builds 1-byte `CMD_RING_INFO (0x10)` request. */
    fun buildRingInfoCmd(): ByteArray = byteArrayOf(CMD_RING_INFO)

    /** Builds 3-byte `CMD_CUSTODY_ENABLE (0x14)` request. */
    fun buildCustodyEnableCmd(version: Int = 1, capsMask: Int = 0x0F): ByteArray =
        byteArrayOf(CMD_CUSTODY_ENABLE, (version and 0xFF).toByte(), (capsMask and 0xFF).toByte())

    /** Builds 13-byte Big-Endian `CMD_RING_READ (0x11)`. */
    fun buildRingReadCmd(startSeq: Long, maxPackets: Int): ByteArray =
        ByteBuffer.allocate(13)
            .order(ByteOrder.BIG_ENDIAN)
            .put(CMD_RING_READ)
            .putLong(startSeq)
            .putInt(maxPackets)
            .array()

    /**
     * Builds version-gated `CMD_RING_ADVANCE (0x12, 9B)` or `CMD_RING_ADVANCE_ID (0x15, 17B)`.
     * Returns `null` if firmware is below 3.0.20 to prevent destructive legacy `0x12` deletion.
     */
    fun buildRingAdvanceCmd(fwRev: String, ringId: Long, newReadSeq: Long): ByteArray? {
        if (!isRingCustodySupported(fwRev)) return null
        return if (ringId != 0L) {
            ByteBuffer.allocate(17)
                .order(ByteOrder.BIG_ENDIAN)
                .put(CMD_RING_ADVANCE_ID)
                .putLong(ringId)
                .putLong(newReadSeq)
                .array()
        } else {
            ByteBuffer.allocate(9)
                .order(ByteOrder.BIG_ENDIAN)
                .put(CMD_RING_ADVANCE)
                .putLong(newReadSeq)
                .array()
        }
    }

    /** Steps past exactly one corrupt 36-record SD sector batch without skipping newer valid batches. */
    fun computeCorruptBatchStepOver(effStartSeq: Long, writeSeq: Long): Long {
        if (effStartSeq < 0L || writeSeq <= 0L) return writeSeq.coerceAtLeast(0L)
        val nextBoundary = ((effStartSeq / RING_CORRUPT_BATCH_SIZE) + 1L) * RING_CORRUPT_BATCH_SIZE
        return minOf(nextBoundary, writeSeq)
    }

    /** Builds 4-byte Little-Endian UTC epoch payload for `TIME_SYNC_WRITE_UUID (19B10031)`. */
    fun buildRtcSyncPayload(nowUtcSec: Long): ByteArray =
        ByteBuffer.allocate(4)
            .order(ByteOrder.LITTLE_ENDIAN)
            .putInt((nowUtcSec and 0xFFFF_FFFFL).toInt())
            .array()

    /** Parses an 8-byte, 4-byte, or 1-byte button gesture notification from `23BA7925`. */
    fun parseButtonEventCode(raw: ByteArray): Int? {
        if (raw.isEmpty()) return null
        if (raw.size >= 4) {
            val le = ByteBuffer.wrap(raw, 0, 4).order(ByteOrder.LITTLE_ENDIAN).int
            if (le in 1..5) return le
            val be = ByteBuffer.wrap(raw, 0, 4).order(ByteOrder.BIG_ENDIAN).int
            if (be in 1..5) return be
            return le
        }
        return raw[0].toInt() and 0xFF
    }

    /** Extracts `current_uptime_sec` (u32 LE at bytes 14..17) from `19B10041` telemetry. */
    fun parseTelemetryUptimeSec(raw: ByteArray): Int? {
        if (raw.size < 18) return null
        return ByteBuffer.wrap(raw, 14, 4).order(ByteOrder.LITTLE_ENDIAN).int
    }

    /**
     * Unpacks a 444-byte Gen-3 SD NAND ring record with bit-31 cold-boot uptime reconciliation,
     * `0x00` byte-439 sentinel safety, and `0xFE` offline button marker extraction.
     */
    fun unpackRingRecord(
        raw444b: ByteArray,
        connectUtc: Long,
        currentUptimeSec: Int,
    ): UnpackedRingRecord? {
        if (raw444b.size != RING_RECORD_BYTES) return null

        val rawTs = ByteBuffer.wrap(raw444b, 0, 4).order(ByteOrder.BIG_ENDIAN).int.toLong() and 0xFFFF_FFFFL
        val timestampUtc: Long
        val wasUptimeReconciled: Boolean
        if ((rawTs and BIT31_UPTIME_MASK) != 0L) {
            val recUptime = rawTs and BIT31_VALUE_MASK
            val curUp = currentUptimeSec.toLong() and 0xFFFF_FFFFL
            timestampUtc = if (recUptime <= curUp) {
                (connectUtc - (curUp - recUptime)).coerceAtLeast(0L)
            } else {
                connectUtc
            }
            wasUptimeReconciled = true
        } else {
            timestampUtc = rawTs
            wasUptimeReconciled = false
        }

        val payload = raw444b.copyOfRange(RING_HEADER_BYTES, RING_RECORD_BYTES)
        val opusFrames = mutableListOf<ByteArray>()
        val buttonMarkers = mutableListOf<Int>()
        var offset = 0

        while (offset < RING_PAYLOAD_BYTES) {
            val lenByte = payload[offset].toInt() and 0xFF
            // Byte-439 0x00 sentinel (or earlier zero-padding) cleanly terminates record traversal
            if (lenByte == 0x00) {
                break
            }
            if (lenByte == OFFLINE_BUTTON_MARKER) {
                if (offset + 1 < RING_PAYLOAD_BYTES) {
                    buttonMarkers.add(payload[offset + 1].toInt() and 0xFF)
                }
                offset += if (isSixByteButtonMarker(payload, offset)) 6 else 2
                continue
            }
            val frameLen = lenByte
            if (offset + 1 + frameLen > RING_PAYLOAD_BYTES) {
                break
            }
            opusFrames.add(payload.copyOfRange(offset + 1, offset + 1 + frameLen))
            offset += 1 + frameLen
        }

        return UnpackedRingRecord(
            timestampUtc = timestampUtc,
            wasUptimeReconciled = wasUptimeReconciled,
            opusFrames = opusFrames,
            buttonMarkers = buttonMarkers,
        )
    }

    private fun isSixByteButtonMarker(payload: ByteArray, offset: Int): Boolean {
        if (offset + 6 > payload.size) return false
        val b2 = payload[offset + 2].toInt() and 0xFF
        val tsVal = ByteBuffer.wrap(payload, offset + 2, 4).order(ByteOrder.BIG_ENDIAN).int.toLong() and 0xFFFF_FFFFL
        if (b2 == 0x00) {
            if (tsVal != 0L) return true
            for (i in (offset + 6) until payload.size) {
                if (payload[i].toInt() != 0) return true
            }
            return false
        }
        if (b2 > 240 && b2 != OFFLINE_BUTTON_MARKER) return true
        return tsVal >= 1_000_000_000L && reachesZeroPaddingTail(payload, offset + 6)
    }

    private fun reachesZeroPaddingTail(payload: ByteArray, start: Int): Boolean {
        var pos = start
        if (pos > payload.size) return false
        while (pos < payload.size) {
            val fl = payload[pos].toInt() and 0xFF
            if (fl == 0x00) {
                for (i in pos until payload.size) {
                    if (payload[i].toInt() != 0) return false
                }
                return true
            }
            if (fl == OFFLINE_BUTTON_MARKER) {
                return reachesZeroPaddingTail(payload, pos + 6) || reachesZeroPaddingTail(payload, pos + 2)
            }
            if (fl > 240 || pos + 1 + fl > payload.size) return false
            pos += 1 + fl
        }
        return true
    }

    /**
     * RFC 7539 / CryptoCell-312 compatible ChaCha20 XOR stream cipher over a 440-byte payload.
     * Nonce layout: `[ringId: u64 BE][recordSeq: u32 BE]`, initial block counter = 0.
     */
    fun chacha20XorPayload(
        key: ByteArray,
        ringId: Long,
        recordSeq: Int,
        payload: ByteArray,
    ): ByteArray {
        require(key.size == 32) { "ChaCha20 key must be 32 bytes" }
        require(payload.size == RING_PAYLOAD_BYTES) { "Payload must be $RING_PAYLOAD_BYTES bytes" }

        val nonce = ByteBuffer.allocate(12)
            .order(ByteOrder.BIG_ENDIAN)
            .putLong(ringId)
            .putInt(recordSeq)
            .array()

        val out = ByteArray(RING_PAYLOAD_BYTES)
        var counter = 0
        var pos = 0
        while (pos < RING_PAYLOAD_BYTES) {
            val block = chacha20Block(key, counter, nonce)
            val take = minOf(RING_PAYLOAD_BYTES - pos, 64)
            for (i in 0 until take) {
                out[pos + i] = (payload[pos + i].toInt() xor block[i].toInt()).toByte()
            }
            pos += take
            counter += 1
        }
        return out
    }

    private fun quarterRound(state: IntArray, a: Int, b: Int, c: Int, d: Int) {
        state[a] += state[b]
        state[d] = Integer.rotateLeft(state[d] xor state[a], 16)

        state[c] += state[d]
        state[b] = Integer.rotateLeft(state[b] xor state[c], 12)

        state[a] += state[b]
        state[d] = Integer.rotateLeft(state[d] xor state[a], 8)

        state[c] += state[d]
        state[b] = Integer.rotateLeft(state[b] xor state[c], 7)
    }

    private fun chacha20Block(key: ByteArray, counter: Int, nonce: ByteArray): ByteArray {
        val initial = IntArray(16)
        initial[0] = 0x61707865
        initial[1] = 0x3320646e
        initial[2] = 0x79622d32
        initial[3] = 0x6b206574
        val keyBuf = ByteBuffer.wrap(key).order(ByteOrder.LITTLE_ENDIAN)
        for (i in 0 until 8) {
            initial[4 + i] = keyBuf.int
        }
        initial[12] = counter
        val nonceBuf = ByteBuffer.wrap(nonce).order(ByteOrder.LITTLE_ENDIAN)
        initial[13] = nonceBuf.int
        initial[14] = nonceBuf.int
        initial[15] = nonceBuf.int

        val working = initial.copyOf()
        repeat(10) {
            quarterRound(working, 0, 4, 8, 12)
            quarterRound(working, 1, 5, 9, 13)
            quarterRound(working, 2, 6, 10, 14)
            quarterRound(working, 3, 7, 11, 15)
            quarterRound(working, 0, 5, 10, 15)
            quarterRound(working, 1, 6, 11, 12)
            quarterRound(working, 2, 7, 8, 13)
            quarterRound(working, 3, 4, 9, 14)
        }

        val out = ByteBuffer.allocate(64).order(ByteOrder.LITTLE_ENDIAN)
        for (i in 0 until 16) {
            out.putInt(working[i] + initial[i])
        }
        return out.array()
    }
}

data class SemVer(
    val major: Int,
    val minor: Int,
    val patch: Int,
) : Comparable<SemVer> {
    override fun compareTo(other: SemVer): Int {
        if (major != other.major) return major.compareTo(other.major)
        if (minor != other.minor) return minor.compareTo(other.minor)
        return patch.compareTo(other.patch)
    }
}

data class RingInfo(
    val readSeq: Long,
    val writeSeq: Long,
    val capacityPackets: Long,
    val droppedPackets: Long,
    val packetSize: Int,
    val caps: Int,
    val contractVersion: Int,
    val ringId: Long,
) {
    val unreadRecords: Long
        get() = (writeSeq - readSeq).coerceAtLeast(0L)
}

data class UnpackedRingRecord(
    val timestampUtc: Long,
    val wasUptimeReconciled: Boolean,
    val opusFrames: List<ByteArray>,
    val buttonMarkers: List<Int>,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is UnpackedRingRecord) return false
        if (timestampUtc != other.timestampUtc) return false
        if (wasUptimeReconciled != other.wasUptimeReconciled) return false
        if (buttonMarkers != other.buttonMarkers) return false
        if (opusFrames.size != other.opusFrames.size) return false
        return opusFrames.indices.all { opusFrames[it].contentEquals(other.opusFrames[it]) }
    }

    override fun hashCode(): Int {
        var result = timestampUtc.hashCode()
        result = 31 * result + wasUptimeReconciled.hashCode()
        result = 31 * result + buttonMarkers.hashCode()
        for (frame in opusFrames) {
            result = 31 * result + frame.contentHashCode()
        }
        return result
    }
}

/**
 * Stateful BLE audio packet defragmenter for `19B10001` (`[pkt_num: u16 LE][frag_idx: u8][payload...]`).
 */
class PacketAssembler {
    private var currentPkt: Int = -1
    private var expectedFrag: Int = 0
    private val buf = ArrayList<Byte>(256)

    /**
     * Feeds one raw BLE notification. Returns any completed previous Opus frame when a new
     * packet starts (`frag_idx == 0`), or call [flush] when the stream pauses.
     */
    fun pushNotification(raw: ByteArray): ByteArray? {
        if (raw.size <= 3) return null
        val pktNum = (raw[0].toInt() and 0xFF) or ((raw[1].toInt() and 0xFF) shl 8)
        val fragIdx = raw[2].toInt() and 0xFF

        return if (fragIdx == 0) {
            val completed = if (buf.isNotEmpty()) buf.toByteArray() else null
            buf.clear()
            currentPkt = pktNum
            expectedFrag = 1
            for (i in 3 until raw.size) {
                buf.add(raw[i])
            }
            completed
        } else if (currentPkt == pktNum && fragIdx == expectedFrag) {
            for (i in 3 until raw.size) {
                buf.add(raw[i])
            }
            if (expectedFrag < 255) expectedFrag += 1
            null
        } else {
            // Desynced fragment: discard partial corrupt packet cleanly
            reset()
            null
        }
    }

    fun flush(): ByteArray? {
        currentPkt = -1
        expectedFrag = 0
        if (buf.isEmpty()) return null
        val out = buf.toByteArray()
        buf.clear()
        return out
    }

    fun reset() {
        buf.clear()
        currentPkt = -1
        expectedFrag = 0
    }
}

/** Reassembles variable-MTU `NOTIFY_DATA (0x03)` BLE notifications into exact 444-byte SD records. */
class RingStreamReassembler {
    private var buf = ByteArray(0)

    fun pushNotifyData(notification: ByteArray): List<ByteArray> {
        if (notification.size <= 1 || (notification[0].toInt() and 0xFF) != OmiProtocolCore.NOTIFY_DATA) {
            return emptyList()
        }
        val chunkLen = notification.size - 1
        val merged = ByteArray(buf.size + chunkLen)
        buf.copyInto(merged, destinationOffset = 0)
        notification.copyInto(merged, destinationOffset = buf.size, startIndex = 1, endIndex = notification.size)

        val recordBytes = OmiProtocolCore.RING_RECORD_BYTES
        val count = merged.size / recordBytes
        if (count == 0) {
            buf = merged
            return emptyList()
        }

        val out = ArrayList<ByteArray>(count)
        for (i in 0 until count) {
            val start = i * recordBytes
            out.add(merged.copyOfRange(start, start + recordBytes))
        }
        val remainderStart = count * recordBytes
        buf = if (remainderStart < merged.size) {
            merged.copyOfRange(remainderStart, merged.size)
        } else {
            ByteArray(0)
        }
        return out
    }

    fun clear() {
        buf = ByteArray(0)
    }
}

fun ByteArray.toHexLower(): String {
    val chars = CharArray(size * 2)
    val hex = "0123456789abcdef"
    for (i in indices) {
        val v = this[i].toInt() and 0xFF
        chars[i * 2] = hex[v ushr 4]
        chars[i * 2 + 1] = hex[v and 0x0F]
    }
    return String(chars)
}
