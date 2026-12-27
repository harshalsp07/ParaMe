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
import app.parame.capture.studio.DirectorRig
import app.parame.capture.studio.DirectorRigEngine
import java.io.File
import kotlin.math.PI
import kotlin.math.sin

/**
 * Renders real 9:16 H.264 `.mp4` 3D orbit and Director Mode camera-rig reels (720x1280, 30 fps)
 * straight on-device using Android's `MediaCodec` + `MediaMuxer` from soft Gaussian splats.
 */
object ReelExporter {

    private data class FrameCamera(
        val yawRad: Float,
        val pitchRad: Float,
        val zoom: Float,
        val bokehBlur: Float,
        val badgeLabel: String,
    )

    fun exportOrbitReelMp4(
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        fxMode: String,
        preset: SceneLightPreset,
    ): File {
        val outFile = File(scan.dir, "reel_${fxMode.lowercase()}.mp4")
        return encodeFrameSequenceMp4(
            outFile = outFile,
            scan = scan,
            cloud = cloud,
            fxMode = fxMode,
            preset = preset,
            fps = 30,
            totalFrames = 120,
        ) { t ->
            FrameCamera(
                yawRad = t * 2f * PI.toFloat(),
                pitchRad = sin(t * 2f * PI.toFloat()) * 0.14f,
                zoom = 1.02f,
                bokehBlur = 0.25f,
                badgeLabel = "PARAME CAPTURE · ${fxMode.uppercase()}",
            )
        }
    }

    fun exportDirectorReelMp4(
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        rig: DirectorRig,
        fxMode: String,
        preset: SceneLightPreset,
        fps: Int = 30,
        durationSeconds: Int = 4,
    ): File {
        val safeFps = fps.coerceIn(15, 60)
        val totalFrames = (durationSeconds.coerceIn(2, 10) * safeFps)
        val outFile = File(scan.dir, DirectorRigEngine.directorOutputFileName(rig, preset.label))
        return encodeFrameSequenceMp4(
            outFile = outFile,
            scan = scan,
            cloud = cloud,
            fxMode = fxMode,
            preset = preset,
            fps = safeFps,
            totalFrames = totalFrames,
        ) { t ->
            val pose = DirectorRigEngine.samplePose(rig, t)
            FrameCamera(
                yawRad = pose.yawDeg * (PI.toFloat() / 180f),
                pitchRad = pose.pitchDeg * (PI.toFloat() / 180f),
                zoom = DirectorRigEngine.computeDirectorZoom(pose.distanceMeters, pose.fovDeg),
                bokehBlur = pose.bokehBlur,
                badgeLabel = "PARAME DIRECTOR · ${rig.label.uppercase()} · ${preset.label.uppercase()}",
            )
        }
    }

    private fun encodeFrameSequenceMp4(
        outFile: File,
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        fxMode: String,
        preset: SceneLightPreset,
        fps: Int,
        totalFrames: Int,
        cameraForT: (Float) -> FrameCamera,
    ): File {
        val width = 720
        val height = 1280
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
        val rimR = ((preset.rimHex shr 16) and 0xFF).toInt()
        val rimG = ((preset.rimHex shr 8) and 0xFF).toInt()
        val rimB = (preset.rimHex and 0xFF).toInt()
        val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                width * 0.5f,
                height * 0.45f,
                width * 0.72f,
                intArrayOf(Color.argb(68, rimR, rimG, rimB), Color.parseColor("#0B0B0A")),
                floatArrayOf(0f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        val vignettePaint = Paint(Paint.ANTI_ALIAS_FLAG)
        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#F2EFE6")
            textSize = 40f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        val metaPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#A3A096")
            textSize = 20f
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
                            codec.queueInputBuffer(
                                inIdx,
                                0,
                                0,
                                (frameIdx * 1_000_000L) / fps,
                                MediaCodec.BUFFER_FLAG_END_OF_STREAM,
                            )
                            inputDone = true
                        } else {
                            val t = if (totalFrames <= 1) 0f else frameIdx.toFloat() / (totalFrames - 1).toFloat()
                            val cam = cameraForT(t)
                            canvas.drawColor(Color.parseColor("#0B0B0A"))
                            canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), bgPaint)
                            ScanMediaExporter.drawCloudFrame(
                                canvas = canvas,
                                width = width,
                                height = height,
                                cloud = cloud,
                                yaw = cam.yawRad,
                                pitch = cam.pitchRad,
                                fxMode = fxMode,
                                preset = preset,
                                timeS = frameIdx / fps.toFloat(),
                                zoom = cam.zoom,
                                verticalBias = 0.45f,
                            )
                            // Shallow-DOF vignette wash driven by rig bokehBlur keyframe
                            val vigAlpha = (cam.bokehBlur.coerceIn(0f, 1f) * 145).toInt()
                            if (vigAlpha > 8) {
                                vignettePaint.shader = RadialGradient(
                                    width * 0.5f,
                                    height * 0.45f,
                                    width * 0.68f,
                                    intArrayOf(Color.TRANSPARENT, Color.argb(vigAlpha, 11, 11, 10)),
                                    floatArrayOf(0.55f, 1f),
                                    Shader.TileMode.CLAMP,
                                )
                                canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), vignettePaint)
                            }
                            canvas.drawCircle(64f, height - 122f, 9f, dotPaint)
                            canvas.drawText(cam.badgeLabel.take(40), 86f, height - 114f, metaPaint)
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
                    out[uvIdx++] = ((((-38 * r - 74 * g + 112 * b + 128) shr 8) + 128).coerceIn(0, 255)).toByte()
                    out[uvIdx++] = ((((112 * r - 94 * g - 18 * b + 128) shr 8) + 128).coerceIn(0, 255)).toByte()
                }
            }
        }
    }
}
