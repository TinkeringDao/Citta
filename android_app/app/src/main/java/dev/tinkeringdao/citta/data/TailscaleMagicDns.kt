package dev.tinkeringdao.citta.data

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import okhttp3.Dns
import java.io.ByteArrayOutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.security.SecureRandom
import java.util.concurrent.ConcurrentHashMap

/**
 * Direct Quad100 MagicDNS (port 53) RFC 1035 resolver for `*.ts.net` hostnames.
 *
 * Security & OPSEC invariants:
 * - Quad100 lies inside RFC 6598 CGNAT space, which mobile carriers also assign when Tailscale VPN
 *   is OFF. We ONLY send UDP port 53 queries when an active `TRANSPORT_VPN` network exists, and we
 *   explicitly bind the `DatagramSocket` to that VPN network via `vpnNetwork.bindSocket(sock)` so
 *   `.ts.net` hostnames never leak in cleartext off-VPN.
 * - Validates RFC 1035 `TXID`, Question `QNAME`/`QTYPE`/`QCLASS`, and Answer owner/CNAME chain.
 */
object TailscaleMagicDns : Dns {
    private val QUAD100_IP = byteArrayOf(100, 100, 100, 100)
    private const val DNS_PORT = 53
    private const val UDP_TIMEOUT_MS = 750
    private const val CACHE_TTL_MS = 30_000L
    private val rng = SecureRandom()
    @Volatile private var appContext: Context? = null
    private val positiveCache = ConcurrentHashMap<String, Pair<Long, List<InetAddress>>>()

    fun bindContext(context: Context) {
        appContext = context.applicationContext
    }

    private fun findActiveVpnNetwork(): Network? {
        val cm = appContext?.getSystemService(ConnectivityManager::class.java) ?: return null
        val active = cm.activeNetwork
        if (active != null && cm.getNetworkCapabilities(active)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true) {
            return active
        }
        @Suppress("DEPRECATION")
        for (net in cm.allNetworks) {
            val caps = cm.getNetworkCapabilities(net) ?: continue
            if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) {
                return net
            }
        }
        return null
    }

    fun isVpnTransportActive(): Boolean = findActiveVpnNetwork() != null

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

    private fun decodeDnsName(buf: ByteArray, length: Int, startPos: Int): Pair<String, Int>? {
        var pos = startPos
        var jumps = 0
        var endPos = -1
        val labels = mutableListOf<String>()
        var totalChars = 0
        while (pos in 0 until length) {
            val lenByte = buf[pos].toInt() and 0xFF
            if (lenByte == 0) {
                val next = if (endPos >= 0) endPos else pos + 1
                return labels.joinToString(".").lowercase() to next
            }
            if ((lenByte and 0xC0) == 0xC0) {
                if (pos + 1 >= length) return null
                if (endPos < 0) endPos = pos + 2
                val ptr = ((lenByte and 0x3F) shl 8) or (buf[pos + 1].toInt() and 0xFF)
                if (ptr >= length) return null
                pos = ptr
                jumps++
                if (jumps > 16) return null
            } else if ((lenByte and 0xC0) != 0) {
                return null
            } else {
                if (pos + 1 + lenByte > length) return null
                totalChars += lenByte + 1
                if (totalChars > 255) return null
                val label = String(buf, pos + 1, lenByte, Charsets.US_ASCII)
                labels.add(label)
                pos += 1 + lenByte
            }
        }
        return null
    }

    fun parseDnsAResponse(
        hostname: String,
        buf: ByteArray,
        length: Int,
        expectedTxId: Int,
    ): List<InetAddress> {
        val expectedQName = hostname.trim().trimEnd('.').lowercase()
        if (expectedQName.isEmpty() || length < 12 || length > buf.size) return emptyList()
        val rxTxId = ((buf[0].toInt() and 0xFF) shl 8) or (buf[1].toInt() and 0xFF)
        if (rxTxId != (expectedTxId and 0xFFFF)) return emptyList()
        val flags = ((buf[2].toInt() and 0xFF) shl 8) or (buf[3].toInt() and 0xFF)
        val isResponse = (flags and 0x8000) != 0
        val rcode = flags and 0x000F
        if (!isResponse || rcode != 0) return emptyList()

        val qdCount = ((buf[4].toInt() and 0xFF) shl 8) or (buf[5].toInt() and 0xFF)
        val anCount = ((buf[6].toInt() and 0xFF) shl 8) or (buf[7].toInt() and 0xFF)
        if (qdCount < 1) return emptyList()
        var pos = 12
        val allowedOwners = mutableSetOf(expectedQName)
        for (i in 0 until qdCount) {
            val (qName, nextPos) = decodeDnsName(buf, length, pos) ?: return emptyList()
            if (nextPos + 4 > length) return emptyList()
            val qType = ((buf[nextPos].toInt() and 0xFF) shl 8) or (buf[nextPos + 1].toInt() and 0xFF)
            val qClass = ((buf[nextPos + 2].toInt() and 0xFF) shl 8) or (buf[nextPos + 3].toInt() and 0xFF)
            if (i == 0 && (qName != expectedQName || qType != 1 || qClass != 1)) {
                return emptyList()
            }
            pos = nextPos + 4
        }

        val results = mutableListOf<InetAddress>()
        for (i in 0 until anCount) {
            val (ownerName, nextPos) = decodeDnsName(buf, length, pos) ?: break
            pos = nextPos
            if (pos + 10 > length) break
            val rType = ((buf[pos].toInt() and 0xFF) shl 8) or (buf[pos + 1].toInt() and 0xFF)
            val rClass = ((buf[pos + 2].toInt() and 0xFF) shl 8) or (buf[pos + 3].toInt() and 0xFF)
            val rdLen = ((buf[pos + 8].toInt() and 0xFF) shl 8) or (buf[pos + 9].toInt() and 0xFF)
            pos += 10
            if (pos + rdLen > length) break
            if (rClass == 1 && ownerName in allowedOwners) {
                if (rType == 5) { // CNAME
                    decodeDnsName(buf, pos + rdLen, pos)?.first?.takeIf { it.isNotEmpty() }?.let {
                        allowedOwners.add(it)
                    }
                } else if (rType == 1 && rdLen == 4) { // A
                    val rdata = buf.copyOfRange(pos, pos + 4)
                    runCatching { InetAddress.getByAddress(hostname, rdata) }.getOrNull()?.let { results.add(it) }
                }
            }
            pos += rdLen
        }
        return results.sortedByDescending { isTailnetCgnat(it) }
    }

    private fun queryQuad100(hostname: String): List<InetAddress> {
        val vpnNet = findActiveVpnNetwork() ?: return emptyList()
        val cleanHost = hostname.trim().trimEnd('.').lowercase()
        val cacheKey = "${vpnNet.networkHandle}:$cleanHost"
        val nowMs = System.currentTimeMillis()
        positiveCache[cacheKey]?.let { (expiresMs, addrs) ->
            if (nowMs < expiresMs && addrs.isNotEmpty()) return addrs
        }

        val txId = rng.nextInt(0x10000)
        val query = runCatching { buildDnsAQuery(cleanHost, txId) }.getOrNull() ?: return emptyList()
        val resolved = runCatching {
            DatagramSocket().use { sock ->
                vpnNet.bindSocket(sock)
                val resolver = InetAddress.getByAddress(QUAD100_IP)
                sock.send(DatagramPacket(query, query.size, resolver, DNS_PORT))
                val rxBuf = ByteArray(512)
                val deadlineMs = System.currentTimeMillis() + UDP_TIMEOUT_MS
                while (true) {
                    val remMs = (deadlineMs - System.currentTimeMillis()).toInt()
                    if (remMs <= 0) break
                    sock.soTimeout = remMs
                    val rxPkt = DatagramPacket(rxBuf, rxBuf.size)
                    sock.receive(rxPkt)
                    val parsed = parseDnsAResponse(hostname, rxBuf, rxPkt.length, txId)
                    if (parsed.isNotEmpty()) return@use parsed
                }
                emptyList()
            }
        }.getOrDefault(emptyList())

        if (resolved.isNotEmpty()) {
            positiveCache[cacheKey] = (nowMs + CACHE_TTL_MS) to resolved
        }
        return resolved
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
