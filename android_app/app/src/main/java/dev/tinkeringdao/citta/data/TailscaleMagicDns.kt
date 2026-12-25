package dev.tinkeringdao.citta.data

import okhttp3.Dns
import java.io.ByteArrayOutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.security.SecureRandom

/**
 * Direct Quad100 (`100.100.100.100:53`) RFC 1035 resolver for `*.ts.net` hostnames.
 *
 * When a Tailscale node enables Funnel on port 443/8443, public DNS publishes Funnel ingress IPs
 * that drop private Tailscale Serve ports (e.g. `:8444`). Android's default Private DNS (DoT)
 * bypasses VPN DNS and hits public DNS instead of MagicDNS. Querying `100.100.100.100:53` directly
 * inside the Tailscale tunnel resolves the true private `100.64.0.0/10` Tailnet IP while keeping
 * strict TLS SNI + Let's Encrypt X.509 hostname verification intact.
 */
object TailscaleMagicDns : Dns {
    private val QUAD100_IP = byteArrayOf(100, 100, 100, 100)
    private const val DNS_PORT = 53
    private const val UDP_TIMEOUT_MS = 750
    private val rng = SecureRandom()

    fun isTailnetCgnat(addr: InetAddress): Boolean {
        val b = addr.address
        return b.size == 4 && (b[0].toInt() and 0xFF) == 100 && ((b[1].toInt() and 0xFF) and 0xC0) == 64
    }

    fun buildDnsAQuery(hostname: String, txId: Int): ByteArray {
        val clean = hostname.trim().trimEnd('.')
        require(clean.isNotEmpty() && clean.length <= 253) { "Invalid DNS hostname length" }
        val labels = clean.split('.')
        val out = ByteArrayOutputStream(64)
        // Header: TXID, RD=0x0100, QDCOUNT=1, ANCOUNT=0, NSCOUNT=0, ARCOUNT=0
        out.write((txId ushr 8) and 0xFF)
        out.write(txId and 0xFF)
        out.write(0x01)
        out.write(0x00)
        out.write(0x00)
        out.write(0x01)
        out.write(0x00)
        out.write(0x00)
        out.write(0x00)
        out.write(0x00)
        out.write(0x00)
        out.write(0x00)
        for (label in labels) {
            val bytes = label.toByteArray(Charsets.US_ASCII)
            require(bytes.isNotEmpty() && bytes.size <= 63) { "Invalid DNS label: $label" }
            out.write(bytes.size)
            out.write(bytes)
        }
        out.write(0x00) // root terminator
        out.write(0x00)
        out.write(0x01) // QTYPE = A (1)
        out.write(0x00)
        out.write(0x01) // QCLASS = IN (1)
        return out.toByteArray()
    }

    private fun skipDnsName(buf: ByteArray, length: Int, startPos: Int): Int {
        var pos = startPos
        var jumps = 0
        var endPos = -1
        while (pos < length) {
            val lenByte = buf[pos].toInt() and 0xFF
            if (lenByte == 0) {
                return if (endPos >= 0) endPos else pos + 1
            }
            if ((lenByte and 0xC0) == 0xC0) {
                if (pos + 1 >= length) return -1
                if (endPos < 0) endPos = pos + 2
                val ptr = ((lenByte and 0x3F) shl 8) or (buf[pos + 1].toInt() and 0xFF)
                if (ptr >= length) return -1
                pos = ptr
                jumps++
                if (jumps > 16) return -1
            } else if ((lenByte and 0xC0) != 0) {
                return -1
            } else {
                pos += 1 + lenByte
                if (pos > length) return -1
            }
        }
        return -1
    }

    fun parseDnsAResponse(
        hostname: String,
        buf: ByteArray,
        length: Int,
        expectedTxId: Int,
    ): List<InetAddress> {
        if (length < 12 || length > buf.size) return emptyList()
        val rxTxId = ((buf[0].toInt() and 0xFF) shl 8) or (buf[1].toInt() and 0xFF)
        if (rxTxId != (expectedTxId and 0xFFFF)) return emptyList()
        val flags = ((buf[2].toInt() and 0xFF) shl 8) or (buf[3].toInt() and 0xFF)
        val isResponse = (flags and 0x8000) != 0
        val rcode = flags and 0x000F
        if (!isResponse || rcode != 0) return emptyList()

        val qdCount = ((buf[4].toInt() and 0xFF) shl 8) or (buf[5].toInt() and 0xFF)
        val anCount = ((buf[6].toInt() and 0xFF) shl 8) or (buf[7].toInt() and 0xFF)
        var pos = 12
        for (i in 0 until qdCount) {
            pos = skipDnsName(buf, length, pos)
            if (pos < 0 || pos + 4 > length) return emptyList()
            pos += 4 // QTYPE + QCLASS
        }

        val results = mutableListOf<InetAddress>()
        for (i in 0 until anCount) {
            pos = skipDnsName(buf, length, pos)
            if (pos < 0 || pos + 10 > length) break
            val rType = ((buf[pos].toInt() and 0xFF) shl 8) or (buf[pos + 1].toInt() and 0xFF)
            val rClass = ((buf[pos + 2].toInt() and 0xFF) shl 8) or (buf[pos + 3].toInt() and 0xFF)
            val rdLen = ((buf[pos + 8].toInt() and 0xFF) shl 8) or (buf[pos + 9].toInt() and 0xFF)
            pos += 10
            if (pos + rdLen > length) break
            if (rType == 1 && rClass == 1 && rdLen == 4) {
                val rdata = buf.copyOfRange(pos, pos + 4)
                runCatching { InetAddress.getByAddress(hostname, rdata) }.getOrNull()?.let { results.add(it) }
            }
            pos += rdLen
        }
        return results.sortedByDescending { isTailnetCgnat(it) }
    }

    private fun queryQuad100(hostname: String): List<InetAddress> {
        val txId = rng.nextInt(0x10000)
        val query = runCatching { buildDnsAQuery(hostname, txId) }.getOrNull() ?: return emptyList()
        return runCatching {
            DatagramSocket().use { sock ->
                sock.soTimeout = UDP_TIMEOUT_MS
                val resolver = InetAddress.getByAddress(QUAD100_IP)
                sock.send(DatagramPacket(query, query.size, resolver, DNS_PORT))
                val rxBuf = ByteArray(512)
                val rxPkt = DatagramPacket(rxBuf, rxBuf.size)
                sock.receive(rxPkt)
                parseDnsAResponse(hostname, rxBuf, rxPkt.length, txId)
            }
        }.getOrDefault(emptyList())
    }

    override fun lookup(hostname: String): List<InetAddress> {
        if (!hostname.trimEnd('.').endsWith(".ts.net", ignoreCase = true)) {
            return Dns.SYSTEM.lookup(hostname)
        }
        val quad100 = queryQuad100(hostname)
        if (quad100.isNotEmpty()) {
            return quad100
        }
        return Dns.SYSTEM.lookup(hostname).sortedByDescending { isTailnetCgnat(it) }
    }
}
