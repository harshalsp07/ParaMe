package app.parame.capture.voice

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.concurrent.thread
import kotlin.math.sqrt

/**
 * Records uncompressed 24 kHz mono 16-bit PCM WAV voice takes for ParaMe Voice Studio
 * with live RMS level + clipping indicator.
 */
class VoiceStudioRecorder(private val context: Context) {
    private val sampleRate = 24_000
    private var recorder: AudioRecord? = null
    private var worker: Thread? = null

    @Volatile
    private var recording = false

    @SuppressLint("MissingPermission")
    fun start(onLevel: (rms: Float, clipping: Boolean) -> Unit): File {
        val dir = File(context.filesDir, "voice").apply { mkdirs() }
        val outFile = File(dir, "take_${System.currentTimeMillis()}.wav")
        val minBuf = AudioRecord.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        ).coerceAtLeast(4096)

        val rec = AudioRecord(
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
            sampleRate,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            minBuf * 2,
        )
        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            rec.release()
            throw IllegalStateException("Microphone AudioRecord failed to initialize.")
        }
        recorder = rec
        recording = true
        rec.startRecording()

        worker = thread(name = "parame-wav-rec") {
            RandomAccessFile(outFile, "rw").use { raf ->
                raf.write(ByteArray(44)) // WAV header placeholder
                val buf = ShortArray(1024)
                val byteBuf = ByteBuffer.allocate(buf.size * 2).order(ByteOrder.LITTLE_ENDIAN)
                var totalPcmBytes = 0L

                while (recording) {
                    val read = rec.read(buf, 0, buf.size)
                    if (read > 0) {
                        var sumSq = 0.0
                        var clipped = false
                        byteBuf.clear()
                        for (i in 0 until read) {
                            val s = buf[i]
                            byteBuf.putShort(s)
                            val f = s / 32768.0
                            sumSq += f * f
                            if (s >= 32700 || s <= -32700) clipped = true
                        }
                        raf.write(byteBuf.array(), 0, read * 2)
                        totalPcmBytes += read * 2L
                        val rms = sqrt(sumSq / read).toFloat().coerceIn(0f, 1f)
                        onLevel(rms, clipped)
                    }
                }
                writeWavHeader(raf, totalPcmBytes)
            }
        }
        return outFile
    }

    fun stop() {
        recording = false
        runCatching { worker?.join(1000) }
        worker = null
        runCatching { recorder?.stop() }
        runCatching { recorder?.release() }
        recorder = null
    }

    private fun writeWavHeader(raf: RandomAccessFile, dataLen: Long) {
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        header.put("RIFF".toByteArray(Charsets.US_ASCII))
        header.putInt((36 + dataLen).toInt())
        header.put("WAVE".toByteArray(Charsets.US_ASCII))
        header.put("fmt ".toByteArray(Charsets.US_ASCII))
        header.putInt(16)
        header.putShort(1) // PCM
        header.putShort(1) // mono
        header.putInt(sampleRate)
        header.putInt(sampleRate * 2) // byte rate
        header.putShort(2) // block align
        header.putShort(16) // bits per sample
        header.put("data".toByteArray(Charsets.US_ASCII))
        header.putInt(dataLen.toInt())
        raf.seek(0)
        raf.write(header.array())
    }
}
