package app.parame.capture.ui.theme

import android.app.Activity
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat

@Immutable
data class CaliperColors(
    val voidBg: Color,
    val chassis: Color,
    val well: Color,
    val raised: Color,
    val hairline: Color,
    val strong: Color,
    val inkPrimary: Color,
    val inkSecondary: Color,
    val inkMuted: Color,
    val signal: Color,
    val signalInk: Color,
    val live: Color,
    val warn: Color,
    val error: Color,
    val oxide: Color,
    val signalHover: Color,
    val signalWash: Color,
)

val ObsidianCaliper = CaliperColors(
    voidBg = Color(0xFF0B0B0A),
    chassis = Color(0xFF131311),
    well = Color(0xFF1B1B18),
    raised = Color(0xFF24231F),
    hairline = Color(0x1AF2EFE6),
    strong = Color(0x38F2EFE6),
    inkPrimary = Color(0xFFF2EFE6),
    inkSecondary = Color(0xFFA3A096),
    inkMuted = Color(0xFF8A877D),
    signal = Color(0xFFFF4A1C),
    signalInk = Color(0xFF0B0B0A),
    live = Color(0xFF78C864),
    warn = Color(0xFFF0B429),
    error = Color(0xFFFF5A4F),
    oxide = Color(0xFFC8A27A),
    signalHover = Color(0xFFFF633B),
    signalWash = Color(0x26FF4A1C),
)

val CeramicCaliper = CaliperColors(
    voidBg = Color(0xFFEFEDE6),
    chassis = Color(0xFFE6E3DA),
    well = Color(0xFFDCD8CD),
    raised = Color(0xFFF6F4EE),
    hairline = Color(0x1C161614),
    strong = Color(0x38161614),
    inkPrimary = Color(0xFF161614),
    inkSecondary = Color(0xFF4A4842),
    inkMuted = Color(0xFF5F5C55),
    signal = Color(0xFFB82B0B),
    signalInk = Color(0xFFF6F4EE),
    live = Color(0xFF2E6F22),
    warn = Color(0xFF8C5E00),
    error = Color(0xFFA61F18),
    oxide = Color(0xFF7A5634),
    signalHover = Color(0xFF9E2308),
    signalWash = Color(0x1FB82B0B),
)

/** Matches ParaMe web mechanical detent easing `cubic-bezier(0.2, 0, 0, 1)`. */
val DetentEasing = CubicBezierEasing(0.2f, 0f, 0f, 1f)

val LocalCaliperColors = staticCompositionLocalOf { ObsidianCaliper }

@Composable
fun CaliperTheme(
    ceramic: Boolean = false,
    content: @Composable () -> Unit,
) {
    val palette = if (ceramic) CeramicCaliper else ObsidianCaliper
    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            val controller = WindowCompat.getInsetsController(window, view)
            controller.isAppearanceLightStatusBars = ceramic
            controller.isAppearanceLightNavigationBars = ceramic
        }
    }
    val m3Scheme = if (ceramic) {
        lightColorScheme(
            primary = palette.signal,
            onPrimary = palette.signalInk,
            background = palette.voidBg,
            onBackground = palette.inkPrimary,
            surface = palette.chassis,
            onSurface = palette.inkPrimary,
        )
    } else {
        darkColorScheme(
            primary = palette.signal,
            onPrimary = palette.signalInk,
            background = palette.voidBg,
            onBackground = palette.inkPrimary,
            surface = palette.chassis,
            onSurface = palette.inkPrimary,
        )
    }
    CompositionLocalProvider(LocalCaliperColors provides palette) {
        MaterialTheme(colorScheme = m3Scheme, content = content)
    }
}
