package app.parame.capture.buddy

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.tanh

/**
 * Pure-Kotlin offline PCM16 voice FX processor powering Talking Buddy voice mimic mode.
 * Zero cloud dependency, zero external native libs, 100% JVM unit-testable.
 */
enum class VoiceFxPreset(val label: String, val subtitle: String) {
    ORIGINAL("Natural", "Your clean voice"),
    HELIUM("Helium", "Chipmunk high pitch"),
    TRAILER("Trailer", "Deep movie voice"),
    ROBOT("Robot", "Sci-fi ring mod"),
    HOLOGRAM("Hologram", "Echoing twin beam"),
}

object VoiceFxProcessor {

    /**
     * Applies [preset] to mono signed 16-bit PCM samples at [sampleRate] Hz.
     * Always returns a finite, soft-clipped ShortArray safe for AudioTrack playback.
     */
    fun process(samples: ShortArray, sampleRate: Int, preset: VoiceFxPreset): ShortArray {
        if (samples.isEmpty()) return ShortArray(0)
        val sr = sampleRate.coerceIn(8_000, 48_000)
        return when (preset) {
            VoiceFxPreset.ORIGINAL -> normalizeGentle(samples)
            VoiceFxPreset.HELIUM -> pitchResample(samples, ratio = 1.52f)
            VoiceFxPreset.TRAILER -> deepTrailer(samples)
            VoiceFxPreset.ROBOT -> robotRingMod(samples, sr, carrierHz = 42.0)
            VoiceFxPreset.HOLOGRAM -> echoHologram(samples, sr)
        }
    }

    /** Computes a normalized `[0..1]` amplitude envelope at [fps] Hz for live Talking Buddy lip-sync. */
    fun computeLipEnvelope(samples: ShortArray, sampleRate: Int, fps: Int = 30): FloatArray {
        if (samples.isEmpty()) return FloatArray(0)
        val sr = sampleRate.coerceIn(8_000, 48_000)
        val window = (sr / fps.coerceIn(10, 60)).coerceAtLeast(1)
        val frames = ((samples.size + window - 1) / window).coerceAtLeast(1)
        val env = FloatArray(frames)
        var peak = 0.01f
        for (f in 0 until frames) {
            val start = f * window
            val end = (start + window).coerceAtMost(samples.size)
            var sum = 0.0
            for (i in start until end) {
                val v = abs(samples[i].toFloat() / 32768f)
                sum += v * v
            }
            val rms = kotlin.math.sqrt(sum / (end - start).coerceAtLeast(1)).toFloat()
            env[f] = rms
            if (rms > peak) peak = rms
        }
        val gain = (1f / peak).coerceAtMost(6f)
        for (i in env.indices) {
            env[i] = (env[i] * gain).coerceIn(0f, 1f)
        }
        return env
    }

    /** Wraps mono PCM16 into a valid 44-byte RIFF/WAVE payload. */
    fun wrapWav(samples: ShortArray, sampleRate: Int): ByteArray {
        val dataLen = samples.size * 2
        val buf = ByteBuffer.allocate(44 + dataLen).order(ByteOrder.LITTLE_ENDIAN)
        buf.put("RIFF".toByteArray(Charsets.US_ASCII))
        buf.putInt(36 + dataLen)
        buf.put("WAVE".toByteArray(Charsets.US_ASCII))
        buf.put("fmt ".toByteArray(Charsets.US_ASCII))
        buf.putInt(16)
        buf.putShort(1) // PCM
        buf.putShort(1) // mono
        buf.putInt(sampleRate)
        buf.putInt(sampleRate * 2)
        buf.putShort(2)
        buf.putShort(16)
        buf.put("data".toByteArray(Charsets.US_ASCII))
        buf.putInt(dataLen)
        for (s in samples) buf.putShort(s)
        return buf.array()
    }

    /** Parses a mono PCM16 WAV file back to ShortArray (returns empty on malformed input). */
    fun readWavPcm16(wavBytes: ByteArray): Pair<Int, ShortArray> {
        if (wavBytes.size < 44) return 24_000 to ShortArray(0)
        val bb = ByteBuffer.wrap(wavBytes).order(ByteOrder.LITTLE_ENDIAN)
        val riff = String(wavBytes, 0, 4, Charsets.US_ASCII)
        val wave = String(wavBytes, 8, 4, Charsets.US_ASCII)
        if (riff != "RIFF" || wave != "WAVE") return 24_000 to ShortArray(0)
        val sampleRate = bb.getInt(24).coerceIn(8_000, 48_000)
        val count = ((wavBytes.size - 44) / 2).coerceAtLeast(0)
        val out = ShortArray(count)
        for (i in 0 until count) {
            out[i] = bb.getShort(44 + i * 2)
        }
        return sampleRate to out
    }

    private fun normalizeGentle(samples: ShortArray): ShortArray {
        var peak = 1
        for (s in samples) {
            val a = abs(s.toInt())
            if (a > peak) peak = a
        }
        val gain = (28_000f / peak).coerceIn(0.5f, 3.0f)
        return ShortArray(samples.size) { i -> clamp16(samples[i] * gain) }
    }

    private fun pitchResample(samples: ShortArray, ratio: Float): ShortArray {
        val outLen = (samples.size / ratio).roundToInt().coerceAtLeast(1)
        val out = ShortArray(outLen)
        for (i in 0 until outLen) {
            val src = i * ratio
            val i0 = src.toInt().coerceIn(0, samples.lastIndex)
            val i1 = (i0 + 1).coerceAtMost(samples.lastIndex)
            val frac = src - i0
            val mixed = samples[i0] * (1f - frac) + samples[i1] * frac
            out[i] = clamp16(mixed * 1.05f)
        }
        return out
    }

    private fun deepTrailer(samples: ShortArray): ShortArray {
        val lowered = pitchResample(samples, ratio = 0.72f)
        var lp = 0f
        return ShortArray(lowered.size) { i ->
            val x = lowered[i] / 32768f
            lp += (x - lp) * 0.42f
            val warm = tanh(((x * 0.65f + lp * 0.75f) * 1.65f).toDouble()).toFloat()
            clamp16(warm * 30_000f)
        }
    }

    private fun robotRingMod(samples: ShortArray, sampleRate: Int, carrierHz: Double): ShortArray {
        val delaySamples = (sampleRate * 0.011).toInt().coerceAtLeast(16)
        val out = ShortArray(samples.size)
        for (i in samples.indices) {
            val carrier = sin(2.0 * PI * carrierHz * i / sampleRate)
            val mod = samples[i] * (0.35 + 0.65 * carrier)
            val comb = if (i >= delaySamples) out[i - delaySamples] * 0.34 else 0.0
            out[i] = clamp16((mod + comb).toFloat())
        }
        return out
    }

    private fun echoHologram(samples: ShortArray, sampleRate: Int): ShortArray {
        val tap1 = (sampleRate * 0.095).toInt().coerceAtLeast(120)
        val tap2 = (sampleRate * 0.21).toInt().coerceAtLeast(240)
        val out = ShortArray(samples.size + tap2)
        for (i in out.indices) {
            val dry = if (i < samples.size) samples[i].toFloat() else 0f
            val e1 = if (i >= tap1 && i - tap1 < samples.size) samples[i - tap1] * 0.46f else 0f
            val e2 = if (i >= tap2 && i - tap2 < samples.size) samples[i - tap2] * 0.26f else 0f
            val shimmer = 0.90f + 0.10f * cos(2.0 * PI * 3.5 * i / sampleRate).toFloat()
            out[i] = clamp16((dry + e1 + e2) * shimmer)
        }
        return out
    }

    private fun clamp16(v: Float): Short =
        v.roundToInt().coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt()).toShort()
}
