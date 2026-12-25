package dev.tinkeringdao.citta

import dev.tinkeringdao.citta.data.TailscaleMagicDns
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.net.InetAddress

class TailscaleMagicDnsTest {
    @Test
    fun parsesCompressedRfc1035ARecordPrioritizingTailnetCgnatAndRejectingMismatchOrLoops() {
        val host = "node.example.ts.net"
        val txId = 0x42A1
        val query = TailscaleMagicDns.buildDnsAQuery(host, txId)
        assertEquals(0x42.toByte(), query[0])
        assertEquals(0xA1.toByte(), query[1])

        val resp = ByteArrayOutputStream().apply { write(query) }.toByteArray()
        resp[2] = 0x81.toByte() // QR=1, RD=1
        resp[3] = 0x80.toByte() // RA=1, RCODE=0
        resp[6] = 0x00
        resp[7] = 0x02 // ANCOUNT = 2
        val fullResp = ByteArrayOutputStream().apply {
            write(resp)
            // Answer 1: pointer 0xC00C -> 198.51.100.10 (public Funnel-like IP)
            write(byteArrayOf(0xC0.toByte(), 0x0C, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x3C, 0x00, 0x04, 198.toByte(), 51, 100, 10))
            // Answer 2: pointer 0xC00C -> Tailnet CGNAT test address
            write(byteArrayOf(0xC0.toByte(), 0x0C, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x3C, 0x00, 0x04, 100, 64, 1, 2))
        }.toByteArray()

        val parsed = TailscaleMagicDns.parseDnsAResponse(host, fullResp, fullResp.size, txId)
        assertEquals(2, parsed.size)
        assertArrayEquals(byteArrayOf(100, 64, 1, 2), parsed[0].address)
        assertEquals(host, parsed[0].hostName)
        assertTrue(TailscaleMagicDns.isTailnetCgnat(parsed[0]))
        assertEquals("198.51.100.10", parsed[1].hostAddress)
        assertFalse(TailscaleMagicDns.isTailnetCgnat(parsed[1]))

        // Wrong TXID must be rejected
        assertTrue(TailscaleMagicDns.parseDnsAResponse(host, fullResp, fullResp.size, txId xor 1).isEmpty())

        // Spoofed/mismatched hostname must be rejected by strict QNAME + RR owner check
        assertTrue(TailscaleMagicDns.parseDnsAResponse("other.example.ts.net", fullResp, fullResp.size, txId).isEmpty())

        // Self-referencing DNS pointer loop must terminate safely
        val loopResp = byteArrayOf(
            0x42, 0xA1.toByte(), 0x81.toByte(), 0x80.toByte(),
            0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00,
            0xC0.toByte(), 0x0C, 0x00, 0x01, 0x00, 0x01,
        )
        assertTrue(TailscaleMagicDns.parseDnsAResponse(host, loopResp, loopResp.size, txId).isEmpty())
    }

    @Test
    fun identifiesTailnetCgnatRangeAccurately() {
        assertTrue(TailscaleMagicDns.isTailnetCgnat(InetAddress.getByAddress(byteArrayOf(100, 64, 0, 1))))
        assertTrue(TailscaleMagicDns.isTailnetCgnat(InetAddress.getByAddress(byteArrayOf(100, 127, 255.toByte(), 254.toByte()))))
        assertFalse(TailscaleMagicDns.isTailnetCgnat(InetAddress.getByAddress(byteArrayOf(100, 63, 0, 1))))
        assertFalse(TailscaleMagicDns.isTailnetCgnat(InetAddress.getByAddress(byteArrayOf(100, 128.toByte(), 0, 1))))
    }
}
