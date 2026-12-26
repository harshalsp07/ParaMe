package app.parame.capture.capture

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Matrix
import android.os.SystemClock
import com.google.mediapipe.framework.image.BitmapImageBuilder
import com.google.mediapipe.tasks.core.BaseOptions
import com.google.mediapipe.tasks.core.Delegate
import com.google.mediapipe.tasks.vision.core.RunningMode
import com.google.mediapipe.tasks.vision.facelandmarker.FaceLandmarker
import com.google.mediapipe.tasks.vision.facelandmarker.FaceLandmarkerResult
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min

/** Canonical Apple ARKit-52 order matching `twin-core::timeline::ARKIT_NAMES`. */
val ARKIT_52_NAMES: List<String> = listOf(
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft", "eyeBlinkRight",
    "eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight",
    "eyeLookOutLeft", "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight",
    "eyeSquintLeft", "eyeSquintRight", "eyeWideLeft", "eyeWideRight",
    "jawForward", "jawLeft", "jawOpen", "jawRight",
    "mouthClose", "mouthDimpleLeft", "mouthDimpleRight", "mouthFrownLeft", "mouthFrownRight",
    "mouthFunnel", "mouthLeft", "mouthLowerDownLeft", "mouthLowerDownRight",
    "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight",
    "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
    "mouthSmileLeft", "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight",
    "mouthUpperUpLeft", "mouthUpperUpRight", "noseSneerLeft", "noseSneerRight", "tongueOut",
)

private val ARKIT_INDEX: Map<String, Int> = ARKIT_52_NAMES.withIndex().associate { it.value to it.index }

data class LiveFaceMetrics(
    val faceCount: Int,
    val yawDeg: Float,
    val pitchDeg: Float,
    val rollDeg: Float,
    val eyeOpenness: Float,
    val arkit52: FloatArray,
    val landmarksXYZ: FloatArray, // flattened x,y,z normalized [0..1] for 478 landmarks
    val eyeLeftYpr: FloatArray,
    val eyeRightYpr: FloatArray,
    val cropLeft: Float,
    val cropTop: Float,
    val cropRight: Float,
    val cropBottom: Float,
    val facialMatrix4x4: FloatArray? = null, // column-major 4x4 head-to-camera OpenGL matrix from MediaPipe
)

/**
 * Wraps Google MediaPipe Face Landmarker (`assets/face_landmarker.task`, Apache-2.0)
 * running real-time 478-landmark + 52-ARKit blendshape + pose matrix inference on-device.
 */
class FaceLandmarkAnalyzer(context: Context) {
    private val landmarker: FaceLandmarker

    init {
        val base = BaseOptions.builder()
            .setModelAssetPath("face_landmarker.task")
            .setDelegate(Delegate.CPU)
            .build()
        val opts = FaceLandmarker.FaceLandmarkerOptions.builder()
            .setBaseOptions(base)
            .setRunningMode(RunningMode.IMAGE)
            .setNumFaces(2)
            .setOutputFaceBlendshapes(true)
            .setOutputFacialTransformationMatrixes(true)
            .setMinFaceDetectionConfidence(0.45f)
            .setMinFacePresenceConfidence(0.45f)
            .build()
        landmarker = FaceLandmarker.createFromOptions(context, opts)
    }

    fun analyze(bitmap: Bitmap): LiveFaceMetrics? {
        val mpImage = BitmapImageBuilder(bitmap).build()
        val result: FaceLandmarkerResult = landmarker.detect(mpImage)
        val faces = result.faceLandmarks()
        if (faces.isEmpty()) return null
        val lm = faces[0]

        val xyz = FloatArray(lm.size * 3)
        var minX = 1f; var minY = 1f; var maxX = 0f; var maxY = 0f
        for (i in lm.indices) {
            val pt = lm[i]
            val px = pt.x().coerceIn(0f, 1f)
            val py = pt.y().coerceIn(0f, 1f)
            xyz[i * 3] = px
            xyz[i * 3 + 1] = py
            xyz[i * 3 + 2] = pt.z()
            if (px < minX) minX = px
            if (py < minY) minY = py
            if (px > maxX) maxX = px
            if (py > maxY) maxY = py
        }
        val padX = (maxX - minX) * 0.22f
        val padY = (maxY - minY) * 0.28f

        val arkit = FloatArray(52)
        val bsOpt = result.faceBlendshapes()
        if (bsOpt.isPresent && bsOpt.get().isNotEmpty()) {
            for (cat in bsOpt.get()[0]) {
                ARKIT_INDEX[cat.categoryName()]?.let { idx ->
                    arkit[idx] = cat.score().coerceIn(0f, 1f)
                }
            }
        }

        val blinkL = arkit[ARKIT_INDEX.getValue("eyeBlinkLeft")]
        val blinkR = arkit[ARKIT_INDEX.getValue("eyeBlinkRight")]
        val eyeOpen = (1f - max(blinkL, blinkR)).coerceIn(0f, 1f)

        val (yaw, pitch, roll) = extractPoseDeg(result)
        val matrixCopy = result.facialTransformationMatrixes()
            .takeIf { it.isPresent && it.get().isNotEmpty() && it.get()[0].size >= 16 }
            ?.get()?.get(0)?.copyOf(16)
        val eyeLYaw = (arkit[ARKIT_INDEX.getValue("eyeLookOutLeft")] - arkit[ARKIT_INDEX.getValue("eyeLookInLeft")]) * 0.45f
        val eyeLPitch = (arkit[ARKIT_INDEX.getValue("eyeLookUpLeft")] - arkit[ARKIT_INDEX.getValue("eyeLookDownLeft")]) * 0.35f
        val eyeRYaw = (arkit[ARKIT_INDEX.getValue("eyeLookInRight")] - arkit[ARKIT_INDEX.getValue("eyeLookOutRight")]) * 0.45f
        val eyeRPitch = (arkit[ARKIT_INDEX.getValue("eyeLookUpRight")] - arkit[ARKIT_INDEX.getValue("eyeLookDownRight")]) * 0.35f

        return LiveFaceMetrics(
            faceCount = faces.size,
            yawDeg = yaw,
            pitchDeg = pitch,
            rollDeg = roll,
            eyeOpenness = eyeOpen,
            arkit52 = arkit,
            landmarksXYZ = xyz,
            eyeLeftYpr = floatArrayOf(eyeLYaw, eyeLPitch, 0f),
            eyeRightYpr = floatArrayOf(eyeRYaw, eyeRPitch, 0f),
            cropLeft = max(0f, minX - padX),
            cropTop = max(0f, minY - padY),
            cropRight = min(1f, maxX + padX),
            cropBottom = min(1f, maxY + padY),
            facialMatrix4x4 = matrixCopy,
        )
    }

    private fun extractPoseDeg(result: FaceLandmarkerResult): Triple<Float, Float, Float> {
        val matOpt = result.facialTransformationMatrixes()
        if (!matOpt.isPresent || matOpt.get().isEmpty()) return Triple(0f, 0f, 0f)
        val m = matOpt.get()[0]
        if (m.size < 11) return Triple(0f, 0f, 0f)
        val r00 = m[0]; val r10 = m[1]; val r20 = m[2]
        val r21 = m[6]; val r22 = m[10]
        val sy = (-r20).coerceIn(-1f, 1f)
        val yawRad = asin(sy.toDouble())
        val cosYaw = cos(yawRad)
        val pitchRad: Double
        val rollRad: Double
        if (abs(cosYaw) > 1e-4) {
            pitchRad = atan2(r21.toDouble(), r22.toDouble())
            rollRad = atan2(r10.toDouble(), r00.toDouble())
        } else {
            pitchRad = 0.0
            rollRad = atan2(-m[4].toDouble(), m[5].toDouble())
        }
        val toDeg = (180.0 / PI).toFloat()
        return Triple(yawRad.toFloat() * toDeg, pitchRad.toFloat() * toDeg, rollRad.toFloat() * toDeg)
    }

    fun close() {
        runCatching { landmarker.close() }
    }

    companion object {
        fun rotateAndMirror(src: Bitmap, rotationDeg: Int, mirrorX: Boolean): Bitmap {
            val mat = Matrix()
            if (rotationDeg != 0) mat.postRotate(rotationDeg.toFloat())
            if (mirrorX) mat.postScale(-1f, 1f)
            return if (rotationDeg == 0 && !mirrorX) src else Bitmap.createBitmap(src, 0, 0, src.width, src.height, mat, true)
        }

        fun bitmapToRgbBytes(bmp: Bitmap, maxDim: Int = 240): Triple<ByteArray, Int, Int> {
            val scale = min(1f, maxDim.toFloat() / max(bmp.width, bmp.height).coerceAtLeast(1))
            val w = max(1, (bmp.width * scale).toInt())
            val h = max(1, (bmp.height * scale).toInt())
            val scaled = if (w == bmp.width && h == bmp.height) bmp else Bitmap.createScaledBitmap(bmp, w, h, true)
            val pixels = IntArray(w * h)
            scaled.getPixels(pixels, 0, w, 0, 0, w, h)
            val rgb = ByteArray(w * h * 3)
            for (i in pixels.indices) {
                val p = pixels[i]
                rgb[i * 3] = ((p shr 16) and 0xFF).toByte()
                rgb[i * 3 + 1] = ((p shr 8) and 0xFF).toByte()
                rgb[i * 3 + 2] = (p and 0xFF).toByte()
            }
            if (scaled !== bmp) scaled.recycle()
            return Triple(rgb, w, h)
        }

        @Suppress("unused")
        fun monotonicMs(): Double = SystemClock.uptimeMillis().toDouble()
    }
}
