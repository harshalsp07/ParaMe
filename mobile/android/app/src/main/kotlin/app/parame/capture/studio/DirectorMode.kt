package app.parame.capture.studio

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.tan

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

    private const val REF_DISTANCE_M = 1.65f
    private const val REF_FOV_DEG = 44f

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

    /**
     * Converts virtual camera distance + vertical FOV into a normalized 2D splat zoom multiplier.
     */
    fun computeDirectorZoom(distanceMeters: Float, fovDeg: Float): Float {
        val safeDist = distanceMeters.coerceIn(0.6f, 4.0f)
        val safeFov = fovDeg.coerceIn(20f, 85f)
        val refTan = tan((REF_FOV_DEG * 0.5f) * PI.toFloat() / 180f)
        val curTan = tan((safeFov * 0.5f) * PI.toFloat() / 180f)
        val fovGain = refTan / curTan.coerceAtLeast(0.05f)
        val distGain = REF_DISTANCE_M / safeDist
        return (distGain * fovGain).coerceIn(0.65f, 2.20f)
    }

    fun directorOutputFileName(rig: DirectorRig, backdropLabel: String): String {
        val rigSlug = rig.name.lowercase().replace(Regex("[^a-z0-9]+"), "_").trim('_')
        val bgSlug = backdropLabel.lowercase().replace(Regex("[^a-z0-9]+"), "_").trim('_').ifEmpty { "atelier" }
        return "director_${rigSlug}_${bgSlug}.mp4"
    }

    fun clampBackdropIndex(index: Int): Int = index.coerceIn(0, STARTER_BACKDROPS.lastIndex)

    private fun escapeJson(raw: String): String =
        raw.replace("\\", "\\\\")
            .replace("\"", "\\\"")
            .replace("\n", "\\n")
            .replace("\r", "\\r")

    fun directorStoryboardJson(
        scanId: String,
        rig: DirectorRig,
        backdropLabel: String,
        keyframes: List<CameraPoseKeyframe>,
    ): String {
        val sb = StringBuilder()
        sb.append("{\n")
        sb.append("  \"scan_id\": \"").append(escapeJson(scanId)).append("\",\n")
        sb.append("  \"rig\": \"").append(rig.name).append("\",\n")
        sb.append("  \"backdrop\": \"").append(escapeJson(backdropLabel)).append("\",\n")
        sb.append("  \"keyframes\": [\n")
        keyframes.forEachIndexed { idx, p ->
            sb.append("    {\"t\": ").append(p.tNorm)
                .append(", \"yaw_deg\": ").append(p.yawDeg)
                .append(", \"pitch_deg\": ").append(p.pitchDeg)
                .append(", \"dist_m\": ").append(p.distanceMeters)
                .append(", \"fov_deg\": ").append(p.fovDeg)
                .append(", \"bokeh\": ").append(p.bokehBlur)
                .append("}")
            if (idx != keyframes.lastIndex) sb.append(",")
            sb.append("\n")
        }
        sb.append("  ]\n")
        sb.append("}\n")
        return sb.toString()
    }
}
