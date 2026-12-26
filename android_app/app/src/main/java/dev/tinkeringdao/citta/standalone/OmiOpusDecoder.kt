package dev.tinkeringdao.citta.standalone

import android.media.MediaCodec
import android.media.MediaFormat
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

/**
 * Zero-native-dependency Android `MediaCodec` (`audio/opus`) decoder that converts Omi CV1
 * BLE and Gen-3 SD ring Opus packets into 16 kHz mono normalized `FloatArray` PCM chunks
 * ready for on-device Silero VAD and `sherpa-onnx` ASR.
 */
class OmiOpusDecoder(
    private val sampleRateHz: Int = 16_000,
    private val channelCount: Int = 1,
) : AutoCloseable {
    private var codec: MediaCodec? = null
    private var ptsUs: Long = 0L

    fun start() {
        if (codec != null) return
        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, sampleRateHz, channelCount).apply {
            setByteBuffer("csd-0", ByteBuffer.wrap(buildOpusHead(sampleRateHz, channelCount)))
            setByteBuffer("csd-1", ByteBuffer.wrap(longToLeBytes(3_840_000L))) // 3.84 ms pre-skip ns
            setByteBuffer("csd-2", ByteBuffer.wrap(longToLeBytes(80_000_000L))) // 80 ms seek pre-roll ns
        }
        val decoder = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS)
        decoder.configure(format, null, null, 0)
        decoder.start()
        codec = decoder
    }

    fun decodeFrames(opusFrames: List<ByteArray>): FloatArray {
        if (opusFrames.isEmpty()) return FloatArray(0)
        start()
        val dec = codec ?: return FloatArray(0)
        val outSamples = ArrayList<Float>(opusFrames.size * 320)
        val info = MediaCodec.BufferInfo()

        for (frame in opusFrames) {
            if (frame.isEmpty()) continue
            val inIdx = dec.dequeueInputBuffer(10_000L)
            if (inIdx >= 0) {
                val inBuf = dec.getInputBuffer(inIdx)
                if (inBuf != null) {
                    inBuf.clear()
                    inBuf.put(frame)
                    dec.queueInputBuffer(inIdx, 0, frame.size, ptsUs, 0)
                    ptsUs += 20_000L // 20 ms Opus frame
                }
            }
            drainOutput(dec, info, outSamples)
        }
        drainOutput(dec, info, outSamples)

        val result = FloatArray(outSamples.size)
        for (i in outSamples.indices) {
            result[i] = outSamples[i]
        }
        return result
    }

    private fun drainOutput(
        dec: MediaCodec,
        info: MediaCodec.BufferInfo,
        outSamples: MutableList<Float>,
    ) {
        while (true) {
            val outIdx = dec.dequeueOutputBuffer(info, 2_000L)
            if (outIdx < 0) break
            val outBuf = dec.getOutputBuffer(outIdx)
            if (outBuf != null && info.size >= 2) {
                outBuf.position(info.offset)
                outBuf.limit(info.offset + info.size)
                val shortBuf = outBuf.order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
                while (shortBuf.hasRemaining()) {
                    outSamples.add(shortBuf.get().toFloat() / 32768.0f)
                }
            }
            dec.releaseOutputBuffer(outIdx, false)
        }
    }

    override fun close() {
        runCatching { codec?.stop() }
        runCatching { codec?.release() }
        codec = null
    }

    companion object {
        /** Builds an RFC 7845 19-byte `OpusHead` header for Android MediaCodec `csd-0`. */
        fun buildOpusHead(sampleRateHz: Int = 16_000, channels: Int = 1): ByteArray {
            val buf = ByteBuffer.allocate(19).order(ByteOrder.LITTLE_ENDIAN)
            buf.put("OpusHead".toByteArray(Charsets.US_ASCII))
            buf.put(1.toByte()) // Version
            buf.put(channels.coerceIn(1, 2).toByte())
            buf.putShort(0) // Pre-skip
            buf.putInt(sampleRateHz)
            buf.putShort(0) // Output gain
            buf.put(0.toByte()) // Channel mapping family 0
            return buf.array()
        }

        fun longToLeBytes(value: Long): ByteArray =
            ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putLong(value).array()

        fun computeRms(samples: FloatArray): Float {
            if (samples.isEmpty()) return 0f
            var sumSq = 0.0
            for (s in samples) {
                sumSq += (s * s).toDouble()
            }
            return sqrt(sumSq / samples.size).toFloat()
        }
    }
}
