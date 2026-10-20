package app.parame.capture.capture

data class HardwareBudget(
    val tier: String,
    val maxGaussians: Int,
    val draftMaxPx: Int,
    val balancedMaxPx: Int,
    val studioMaxPx: Int,
    val checkpointEverySteps: Int = 500,
)

/**
 * Picks conservative mobile 3DGS training caps from total device RAM so mid-range phones
 * never hit aggressive Android `lmkd` OOM kills during `brush-android` training.
 */
fun computeHardwareBudget(totalRamMb: Long): HardwareBudget = when {
    totalRamMb >= 11_000L -> HardwareBudget(
        tier = "flagship",
        maxGaussians = 350_000,
        draftMaxPx = 720,
        balancedMaxPx = 1024,
        studioMaxPx = 1280,
    )
    totalRamMb >= 7_500L -> HardwareBudget(
        tier = "balanced",
        maxGaussians = 200_000,
        draftMaxPx = 720,
        balancedMaxPx = 896,
        studioMaxPx = 1024,
    )
    else -> HardwareBudget(
        tier = "compact",
        maxGaussians = 150_000,
        draftMaxPx = 640,
        balancedMaxPx = 720,
        studioMaxPx = 896,
    )
}

data class CameraLockState(
    val facingRearStudio: Boolean = true,
    val focalLengthMmEquiv: Float = 48f,
    val aeLocked: Boolean = true,
    val awbLocked: Boolean = true,
    val focusDistanceDiopters: Float? = null,
)

data class ExpressionSegment(
    val label: String,
    val durationMs: Long,
    val cue: String,
)

/** Expanded 5-7 s micro-script fixing closed-eyelid stretching, teeth, and gaze tracking. */
val EXPRESSION_MICRO_SCRIPT = listOf(
    ExpressionSegment("neutral", 900L, "Look straight, relax your face"),
    ExpressionSegment("eyes_closed", 800L, "Close both eyes gently"),
    ExpressionSegment("phoneme_eee_ahhh", 1500L, "Say eee, then ahhh"),
    ExpressionSegment("gaze_4_corners", 1500L, "Glance left, right, up, down"),
    ExpressionSegment("smile_brows", 1500L, "Smile warmly and raise brows"),
)

enum class SceneLightPreset(val label: String, val subtitle: String, val keyHex: Long, val rimHex: Long) {
    ATELIER("Atelier", "Warm soft studio key", 0xFFF5E6C8, 0xFFC8A27A),
    MONSOON("Monsoon", "Overcast glass fill", 0xFFD7D4C8, 0xFFA0988A),
    TERRACE("Terrace", "Late sunset rim", 0xFFF0B429, 0xFFFF4A1C),
    DAYLIGHT("Daylight", "Neutral 5500K daylight", 0xFFF2EFE6, 0xFFC8C3B6),
}

enum class CaptureTab(val label: String) {
    CAPTURE("Scan"),
    PREVIEW("3D"),
    PLAY("Play"),
    STUDIO("Closet"),
    LIVE("Live"),
    EXPORT("Export"),
}
