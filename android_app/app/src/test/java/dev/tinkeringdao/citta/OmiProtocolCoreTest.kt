package dev.tinkeringdao.citta

import dev.tinkeringdao.citta.data.CittaEndpointPolicy
import dev.tinkeringdao.citta.proto.OmiProtocolCore
import dev.tinkeringdao.citta.proto.PacketAssembler
import dev.tinkeringdao.citta.proto.RingStreamReassembler
import dev.tinkeringdao.citta.proto.SemVer
import dev.tinkeringdao.citta.proto.toHexLower
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class OmiProtocolCoreTest {

    @Test
    fun parses31ByteAnd41ByteNotifyInfoPackets() {
        val p31 = ByteBuffer.allocate(31).order(ByteOrder.BIG_ENDIAN)
            .put(OmiProtocolCore.NOTIFY_INFO.toByte())
            .putLong(524_296L)
            .putLong(526_136L)
            .putInt(1_108_152)
            .putLong(0L)
            .putShort(444.toShort())
            .array()

        val info31 = OmiProtocolCore.parseRingInfo(p31)
        assertNotNull(info31)
        assertEquals(524_296L, info31!!.readSeq)
        assertEquals(526_136L, info31.writeSeq)
        assertEquals(1_840L, info31.unreadRecords)
        assertEquals(1_108_152L, info31.capacityPackets)
        assertEquals(0L, info31.droppedPackets)
        assertEquals(444, info31.packetSize)
        assertEquals(0, info31.caps)
        assertEquals(0, info31.contractVersion)
        assertEquals(0L, info31.ringId)

        val p41 = ByteBuffer.allocate(41).order(ByteOrder.BIG_ENDIAN)
            .put(p31)
            .put(0x0F.toByte())
            .put(1.toByte())
            .putLong(0x1122334455667788L)
            .array()

        val info41 = OmiProtocolCore.parseRingInfo(p41)
        assertNotNull(info41)
        assertEquals(0x0F, info41!!.caps)
        assertEquals(1, info41.contractVersion)
        assertEquals(0x1122334455667788L, info41.ringId)
        assertEquals(1_840L, info41.unreadRecords)

        // Rejects truncated packets and wrong opcodes
        assertNull(OmiProtocolCore.parseRingInfo(p31.copyOf(30)))
        val wrongOpcode = p31.copyOf()
        wrongOpcode[0] = OmiProtocolCore.NOTIFY_DONE.toByte()
        assertNull(OmiProtocolCore.parseRingInfo(wrongOpcode))
    }

    @Test
    fun enforcesFirmwareSafetyGateOnBuildRingAdvanceCmd() {
        assertEquals(SemVer(3, 0, 21), OmiProtocolCore.parseSemver("3.0.21"))
        assertEquals(SemVer(3, 0, 24), OmiProtocolCore.parseSemver("v3.0.24-rc1"))
        assertNull(OmiProtocolCore.parseSemver(""))
        assertNull(OmiProtocolCore.parseSemver("unknown"))

        // FW < 3.0.20 MUST be rejected (opcode 0x12 was destructive file delete)
        assertFalse(OmiProtocolCore.isRingCustodySupported("2.0.10"))
        assertFalse(OmiProtocolCore.isRingCustodySupported("3.0.19"))
        assertNull(OmiProtocolCore.buildRingAdvanceCmd("2.0.10", 0L, 100L))
        assertNull(OmiProtocolCore.buildRingAdvanceCmd("3.0.19", 42L, 100L))
        assertNull(OmiProtocolCore.buildRingAdvanceCmd("", 0L, 100L))

        // FW 3.0.20..3.0.23 with ringId=0 -> 9-byte CMD_RING_ADVANCE (0x12)
        assertTrue(OmiProtocolCore.isRingCustodySupported("3.0.20"))
        val cmd9 = OmiProtocolCore.buildRingAdvanceCmd("3.0.21", 0L, 526_169L)
        assertNotNull(cmd9)
        assertEquals(9, cmd9!!.size)
        assertEquals(OmiProtocolCore.CMD_RING_ADVANCE, cmd9[0])
        assertEquals(526_169L, ByteBuffer.wrap(cmd9, 1, 8).order(ByteOrder.BIG_ENDIAN).long)

        // FW 3.0.24+ with non-zero ringId -> 17-byte CMD_RING_ADVANCE_ID (0x15)
        val cmd17 = OmiProtocolCore.buildRingAdvanceCmd("v3.0.24-rc1", 42L, 526_169L)
        assertNotNull(cmd17)
        assertEquals(17, cmd17!!.size)
        assertEquals(OmiProtocolCore.CMD_RING_ADVANCE_ID, cmd17[0])
        assertEquals(42L, ByteBuffer.wrap(cmd17, 1, 8).order(ByteOrder.BIG_ENDIAN).long)
        assertEquals(526_169L, ByteBuffer.wrap(cmd17, 9, 8).order(ByteOrder.BIG_ENDIAN).long)

        // CMD_RING_READ (0x11) -> 13-byte Big-Endian
        val readCmd = OmiProtocolCore.buildRingReadCmd(524_296L, 200)
        assertEquals(13, readCmd.size)
        assertEquals(OmiProtocolCore.CMD_RING_READ, readCmd[0])
        assertEquals(524_296L, ByteBuffer.wrap(readCmd, 1, 8).order(ByteOrder.BIG_ENDIAN).long)
        assertEquals(200, ByteBuffer.wrap(readCmd, 9, 4).order(ByteOrder.BIG_ENDIAN).int)
    }

    @Test
    fun computesCorruptBatchStepOverAcross36RecordSectors() {
        assertEquals(36L, OmiProtocolCore.computeCorruptBatchStepOver(0L, 500L))
        assertEquals(36L, OmiProtocolCore.computeCorruptBatchStepOver(10L, 500L))
        assertEquals(72L, OmiProtocolCore.computeCorruptBatchStepOver(36L, 500L))
        assertEquals(500L, OmiProtocolCore.computeCorruptBatchStepOver(490L, 500L))
    }

    @Test
    fun reassemblesSingleFragmentAndMultiFragmentAudioPackets() {
        val asm = PacketAssembler()

        // Single-fragment frames
        assertNull(asm.pushNotification(byteArrayOf(0x01, 0x00, 0x00, 0x11, 0x22)))
        val first = asm.pushNotification(byteArrayOf(0x02, 0x00, 0x00, 0x33, 0x44))
        assertArrayEquals(byteArrayOf(0x11, 0x22), first)
        assertArrayEquals(byteArrayOf(0x33, 0x44), asm.flush())
        assertNull(asm.flush())

        // Multi-fragment frame across 3 notifications
        assertNull(asm.pushNotification(byteArrayOf(0x10, 0x00, 0x00, 0xAA.toByte(), 0xBB.toByte())))
        assertNull(asm.pushNotification(byteArrayOf(0x10, 0x00, 0x01, 0xCC.toByte())))
        assertNull(asm.pushNotification(byteArrayOf(0x10, 0x00, 0x02, 0xDD.toByte())))
        val multi = asm.pushNotification(byteArrayOf(0x11, 0x00, 0x00, 0xEE.toByte()))
        assertArrayEquals(byteArrayOf(0xAA.toByte(), 0xBB.toByte(), 0xCC.toByte(), 0xDD.toByte()), multi)
        assertArrayEquals(byteArrayOf(0xEE.toByte()), asm.flush())

        // Desynced continuation fragment discards corrupt partial frame cleanly
        assertNull(asm.pushNotification(byteArrayOf(0x20, 0x00, 0x00, 0x01, 0x02)))
        assertNull(asm.pushNotification(byteArrayOf(0x20, 0x00, 0x02, 0x03))) // skipped frag 1
        assertNull(asm.flush())
    }

    @Test
    fun reassemblesVariableMtuNotifyDataInto444ByteRecords() {
        val stream = RingStreamReassembler()
        val fakeRec = ByteArray(444) { 0xAB.toByte() }
        ByteBuffer.wrap(fakeRec, 0, 4).order(ByteOrder.BIG_ENDIAN).putInt(1_795_824_600)

        val notif1 = byteArrayOf(OmiProtocolCore.NOTIFY_DATA.toByte()) + fakeRec.copyOfRange(0, 200)
        assertTrue(stream.pushNotifyData(notif1).isEmpty())

        val notif2 = byteArrayOf(OmiProtocolCore.NOTIFY_DATA.toByte()) + fakeRec.copyOfRange(200, 444)
        val recs = stream.pushNotifyData(notif2)
        assertEquals(1, recs.size)
        assertArrayEquals(fakeRec, recs[0])
    }

    @Test
    fun unpacks444ByteRingRecordWithBit31UptimeAndButtonMarkersAndSentinelSafety() {
        val payload = ByteArray(440)
        val opusBytes = "opus".toByteArray(Charsets.US_ASCII)
        payload[0] = opusBytes.size.toByte()
        opusBytes.copyInto(payload, destinationOffset = 1)
        payload[5] = OmiProtocolCore.OFFLINE_BUTTON_MARKER.toByte()
        payload[6] = 2 // DOUBLE_TAP
        val secondFrame = "frame2".toByteArray(Charsets.US_ASCII)
        payload[7] = secondFrame.size.toByte()
        secondFrame.copyInto(payload, destinationOffset = 8)
        payload[439] = 0x00 // byte-439 sentinel

        // Verify ChaCha20 XOR roundtrip matches CryptoCell-312 layout
        val key = ByteArray(32) { 0x42 }
        val encrypted = OmiProtocolCore.chacha20XorPayload(key, 99L, 7, payload)
        assertNotEquals(payload.toHexLower(), encrypted.toHexLower())
        val decrypted = OmiProtocolCore.chacha20XorPayload(key, 99L, 7, encrypted)
        assertArrayEquals(payload, decrypted)

        // Build 444B record with bit-31 cold-boot uptime = 120s while current uptime = 180s
        val rec = ByteArray(444)
        val bit31Ts = (0x8000_0000L or 120L).toInt()
        ByteBuffer.wrap(rec, 0, 4).order(ByteOrder.BIG_ENDIAN).putInt(bit31Ts)
        decrypted.copyInto(rec, destinationOffset = 4)

        val unpacked = OmiProtocolCore.unpackRingRecord(
            raw444b = rec,
            connectUtc = 1_795_824_600L,
            currentUptimeSec = 180,
        )
        assertNotNull(unpacked)
        assertTrue(unpacked!!.wasUptimeReconciled)
        assertEquals(1_795_824_540L, unpacked.timestampUtc)
        assertEquals(2, unpacked.opusFrames.size)
        assertArrayEquals(opusBytes, unpacked.opusFrames[0])
        assertArrayEquals(secondFrame, unpacked.opusFrames[1])
        assertEquals(listOf(2), unpacked.buttonMarkers)

        // Verify 6-byte [0xFE, code, ts_u32_be] offline marker variant
        val rec6 = ByteArray(444)
        ByteBuffer.wrap(rec6, 0, 4).order(ByteOrder.BIG_ENDIAN).putInt(1_795_824_600)
        rec6[4] = OmiProtocolCore.OFFLINE_BUTTON_MARKER.toByte()
        rec6[5] = 1 // SINGLE_TAP
        ByteBuffer.wrap(rec6, 6, 4).order(ByteOrder.BIG_ENDIAN).putInt(1_795_824_605)
        rec6[10] = opusBytes.size.toByte()
        opusBytes.copyInto(rec6, destinationOffset = 11)
        val unpacked6 = OmiProtocolCore.unpackRingRecord(rec6, 1_795_824_700L, 50)
        assertNotNull(unpacked6)
        assertFalse(unpacked6!!.wasUptimeReconciled)
        assertEquals(1_795_824_600L, unpacked6.timestampUtc)
        assertEquals(listOf(1), unpacked6.buttonMarkers)
        assertEquals(1, unpacked6.opusFrames.size)
        assertArrayEquals(opusBytes, unpacked6.opusFrames[0])

        // Verify byte-439 sentinel safety even when payload fills up to index 438
        val fullRec = ByteArray(444)
        ByteBuffer.wrap(fullRec, 0, 4).order(ByteOrder.BIG_ENDIAN).putInt(1_795_824_600)
        var pos = 0
        while (pos + 22 <= 439) {
            fullRec[4 + pos] = 21
            pos += 22
        }
        fullRec[4 + 439] = 0x00 // explicit sentinel at byte 439
        val unpackedFull = OmiProtocolCore.unpackRingRecord(fullRec, 1_795_824_600L, 0)
        assertNotNull(unpackedFull)
        assertEquals(19, unpackedFull!!.opusFrames.size)

        // Wrong length returns null
        assertNull(OmiProtocolCore.unpackRingRecord(ByteArray(443), 0L, 0))
    }

    @Test
    fun endpointPolicyBuildsSafeWebSocketUrls() {
        assertEquals(
            "wss://citta.example.ts.net/v1/audio/stream",
            CittaEndpointPolicy.toWebSocketUrl("https://citta.example.ts.net/", "/v1/audio/stream"),
        )
        assertEquals(
            "ws://citta.local:8000/v1/audio/stream",
            CittaEndpointPolicy.toWebSocketUrl("http://citta.local:8000", "/v1/audio/stream"),
        )
        assertNull(CittaEndpointPolicy.toWebSocketUrl("http://citta.example.ts.net", "/v1/audio/stream"))
        assertTrue(CittaEndpointPolicy.isTailscaleUrl("https://citta.example.ts.net"))
        assertFalse(CittaEndpointPolicy.isTailscaleUrl("http://citta.local:8000"))
    }
}
