package app.parame.capture.studio

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/**
 * Pocket 3D Director Mode camera rig math + bundled commercial-safe starter scenes.
 * Pure Kotlin for deterministic 100% JVM unit testing.
 */
enum class DirectorRig(val label: String, val description: String) {
    ORBIT("Orbit", "Smooth 360° turntable reveal"),
    DOLLY_ZOOM("Dolly Zoom", "Cinematic push-in with FOV compensation"),
    HANDHELD("Vlog", "Organic handheld micro-sway"),
    BOKEH_HERO("Bokeh Hero", "Tight shallow-depth portrait sweep"),
}

data class CameraPoseKeyframe(
    val tNorm: Float,
    val yawDeg: Float,
    val pitchDeg: Float,
    val distanceMeters: Float,
    val fovDeg: Float,
    val bokehBlur: Float,
)

object DirectorRigEngine {
    val STARTER_BACKDROPS = listOf(
        "Warm Atelier" to "Sunlit studio dust motes",
        "Monsoon Studio" to "Moody evening rain glass",
        "Horizon Terrace" to "Golden sunset rim",
        "Local Daylight" to "Neutral 5500K solar mirror",
    )

    fun samplePose(rig: DirectorRig, tNorm: Float): CameraPoseKeyframe {
        val t = tNorm.coerceIn(0f, 1f)
        val rad = t * 2f * PI.toFloat()
        return when (rig) {
            DirectorRig.ORBIT -> CameraPoseKeyframe(
                tNorm = t,
                yawDeg = t * 360f,
                pitchDeg = 4f * sin(rad),
                distanceMeters = 1.65f,
                fovDeg = 44f,
                bokehBlur = 0.25f,
            )
            DirectorRig.DOLLY_ZOOM -> CameraPoseKeyframe(
                tNorm = t,
                yawDeg = -16f + 32f * t,
                pitchDeg = 2f,
                distanceMeters = 2.15f - 0.85f * t,
                fovDeg = 32f + 22f * t,
                bokehBlur = 0.45f + 0.25f * t,
            )
            DirectorRig.HANDHELD -> CameraPoseKeyframe(
                tNorm = t,
                yawDeg = 12f * sin(rad * 1.5f) + 3.5f * cos(rad * 4f),
                pitchDeg = 3f * sin(rad * 2.3f),
                distanceMeters = 1.48f + 0.12f * sin(rad),
                fovDeg = 48f,
                bokehBlur = 0.35f,
            )
            DirectorRig.BOKEH_HERO -> CameraPoseKeyframe(
                tNorm = t,
                yawDeg = -28f + 56f * t,
                pitchDeg = -3f + 6f * sin(rad * 0.5f),
                distanceMeters = 1.18f,
                fovDeg = 36f,
                bokehBlur = 0.82f,
            )
        }
    }

    fun generateStoryboard(rig: DirectorRig, frameCount: Int = 30): List<CameraPoseKeyframe> {
        val count = frameCount.coerceIn(2, 600)
        return List(count) { i -> samplePose(rig, i.toFloat() / (count - 1).toFloat()) }
    }
}
