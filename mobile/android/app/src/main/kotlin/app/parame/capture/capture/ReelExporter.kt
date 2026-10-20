package app.parame.capture.capture

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.graphics.Typeface
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaMuxer
import java.io.File
import kotlin.math.PI
import kotlin.math.sin

/**
 * Renders a real 9:16 H.264 `.mp4` 3D orbit reel (720x1280, 30 fps, 4s = 120 frames)
 * straight on-device using Android's `MediaCodec` + `MediaMuxer` (zero external dependencies).
 */
object ReelExporter {

    fun exportOrbitReelMp4(
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        fxMode: String,
        preset: SceneLightPreset,
    ): File {
        val width = 720
        val height = 1280
        val fps = 30
        val totalFrames = 120 // 4.0 s smooth loop
        val outFile = File(scan.dir, "reel_${fxMode.lowercase()}.mp4")
        if (outFile.exists()) outFile.delete()

        val format = MediaFormat.createVideoFormat(MediaFormat.MIMETYPE_VIDEO_AVC, width, height).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420Flexible)
            setInteger(MediaFormat.KEY_BIT_RATE, 3_500_000)
            setInteger(MediaFormat.KEY_FRAME_RATE, fps)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
        }

        val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
        val muxer = MediaMuxer(outFile.absolutePath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
        var trackIndex = -1
        var muxerStarted = false

        val frameBmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(frameBmp)
        val pixels = IntArray(width * height)
        val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                width * 0.5f,
                height * 0.45f,
                width * 0.72f,
                intArrayOf(Color.argb(64, ((preset.rimHex shr 16) and 0xFF).toInt(), ((preset.rimHex shr 8) and 0xFF).toInt(), (preset.rimHex and 0xFF).toInt()), Color.parseColor("#0B0B0A")),
                floatArrayOf(0f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#F2EFE6")
            textSize = 40f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val metaPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#A3A096")
            textSize = 22f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
        }
        val dotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#FF4A1C") }

        try {
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            codec.start()

            val bufferInfo = MediaCodec.BufferInfo()
            var inputDone = false
            var outputDone = false
            var frameIdx = 0

            while (!outputDone) {
                if (!inputDone) {
                    val inIdx = codec.dequeueInputBuffer(10_000L)
                    if (inIdx >= 0) {
                        val inBuf = codec.getInputBuffer(inIdx)
                        if (frameIdx >= totalFrames) {
                            codec.queueInputBuffer(inIdx, 0, 0, (frameIdx * 1_000_000L) / fps, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            val t = frameIdx.toFloat() / totalFrames
                            val yaw = (t * 2f * PI.toFloat())
                            val pitch = sin(t * 2f * PI.toFloat()) * 0.14f
                            canvas.drawColor(Color.parseColor("#0B0B0A"))
                            canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), bgPaint)
                            ScanMediaExporter.drawCloudFrame(
                                canvas = canvas,
                                width = width,
                                height = height,
                                cloud = cloud,
                                yaw = yaw,
                                pitch = pitch,
                                fxMode = fxMode,
                                preset = preset,
                                timeS = frameIdx / fps.toFloat(),
                                zoom = 1.02f,
                                verticalBias = 0.45f,
                            )
                            canvas.drawCircle(64f, height - 122f, 9f, dotPaint)
                            canvas.drawText("PARAME CAPTURE · ${fxMode.uppercase()}", 86f, height - 114f, metaPaint)
                            canvas.drawText(scan.name.take(24), 56f, height - 68f, titlePaint)

                            frameBmp.getPixels(pixels, 0, width, 0, 0, width, height)
                            val image = codec.getInputImage(inIdx)
                            if (image != null) {
                                fillYuv420Image(image, pixels, width, height)
                                codec.queueInputBuffer(inIdx, 0, (width * height * 3) / 2, (frameIdx * 1_000_000L) / fps, 0)
                            } else if (inBuf != null) {
                                inBuf.clear()
                                val yuv = ByteArray((width * height * 3) / 2)
                                argbToNv12(pixels, yuv, width, height)
                                inBuf.put(yuv)
                                codec.queueInputBuffer(inIdx, 0, yuv.size, (frameIdx * 1_000_000L) / fps, 0)
                            }
                            frameIdx++
                        }
                    }
                }

                val outIdx = codec.dequeueOutputBuffer(bufferInfo, 10_000L)
                when {
                    outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        check(!muxerStarted) { "Muxer format changed twice" }
                        trackIndex = muxer.addTrack(codec.outputFormat)
                        muxer.start()
                        muxerStarted = true
                    }
                    outIdx >= 0 -> {
                        val outBuf = codec.getOutputBuffer(outIdx)
                        if (outBuf != null && bufferInfo.size > 0 && muxerStarted &&
                            (bufferInfo.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0
                        ) {
                            outBuf.position(bufferInfo.offset)
                            outBuf.limit(bufferInfo.offset + bufferInfo.size)
                            muxer.writeSampleData(trackIndex, outBuf, bufferInfo)
                        }
                        codec.releaseOutputBuffer(outIdx, false)
                        if ((bufferInfo.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
                            outputDone = true
                        }
                    }
                }
            }
        } finally {
            frameBmp.recycle()
            runCatching { codec.stop() }
            runCatching { codec.release() }
            if (muxerStarted) runCatching { muxer.stop() }
            runCatching { muxer.release() }
        }
        return outFile
    }

    private fun fillYuv420Image(image: android.media.Image, argb: IntArray, w: Int, h: Int) {
        val yPlane = image.planes[0]
        val uPlane = image.planes[1]
        val vPlane = image.planes[2]
        val yBuf = yPlane.buffer
        val uBuf = uPlane.buffer
        val vBuf = vPlane.buffer
        val yRowStride = yPlane.rowStride
        val yPixStride = yPlane.pixelStride
        val uvRowStride = uPlane.rowStride
        val uvPixStride = uPlane.pixelStride

        for (y in 0 until h) {
            val rowOff = y * w
            val yBase = y * yRowStride
            for (x in 0 until w) {
                val c = argb[rowOff + x]
                val r = (c shr 16) and 0xFF
                val g = (c shr 8) and 0xFF
                val b = c and 0xFF
                val luma = (((66 * r + 129 * g + 25 * b + 128) shr 8) + 16).coerceIn(0, 255)
                yBuf.put(yBase + x * yPixStride, luma.toByte())
                if ((y and 1) == 0 && (x and 1) == 0) {
                    val u = (((-38 * r - 74 * g + 112 * b + 128) shr 8) + 128).coerceIn(0, 255)
                    val v = (((112 * r - 94 * g - 18 * b + 128) shr 8) + 128).coerceIn(0, 255)
                    val uvOff = (y shr 1) * uvRowStride + (x shr 1) * uvPixStride
                    if (uvOff < uBuf.capacity()) uBuf.put(uvOff, u.toByte())
                    if (uvOff < vBuf.capacity()) vBuf.put(uvOff, v.toByte())
                }
            }
        }
    }

    private fun argbToNv12(argb: IntArray, out: ByteArray, w: Int, h: Int) {
        val frameSize = w * h
        var yIdx = 0
        var uvIdx = frameSize
        for (y in 0 until h) {
            for (x in 0 until w) {
                val c = argb[y * w + x]
                val r = (c shr 16) and 0xFF
                val g = (c shr 8) and 0xFF
                val b = c and 0xFF
                out[yIdx++] = ((((66 * r + 129 * g + 25 * b + 128) shr 8) + 16).coerceIn(0, 255)).toByte()
                if ((y and 1) == 0 && (x and 1) == 0 && uvIdx + 1 < out.size) {
                    out[uvIdx++] = (((( -38 * r - 74 * g + 112 * b + 128) shr 8) + 128).coerceIn(0, 255)).toByte()
                    out[uvIdx++] = ((((112 * r - 94 * g - 18 * b + 128) shr 8) + 128).coerceIn(0, 255)).toByte()
                }
            }
        }
    }
}
