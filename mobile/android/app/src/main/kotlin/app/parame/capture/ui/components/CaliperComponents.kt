package app.parame.capture.ui.components

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.parame.capture.ui.theme.LocalCaliperColors
import kotlin.math.abs
import kotlin.math.roundToInt

/** Format duration in milliseconds into compact monospace `M:SS`. */
fun formatDurationMs(durationMs: Long): String {
    val safeSec = (durationMs.coerceAtLeast(0L) / 1000L)
    val mins = safeSec / 60L
    val secs = safeSec % 60L
    return "%d:%02d".format(mins, secs)
}

/** Format byte size into crisp monospace KB / MB string. */
fun formatCompactSize(bytes: Long): String = when {
    bytes >= 1_048_576L -> "%.1f MB".format(bytes / 1_048_576.0)
    bytes >= 1_024L -> "%d KB".format((bytes / 1_024.0).roundToInt().coerceAtLeast(1))
    else -> "${bytes.coerceAtLeast(0L)} B"
}

/**
 * Stroke-matched custom vector tab icons honoring CALIPER geometry (zero emoji / dot stubs).
 * Tab keys match `CaptureTab.name`: CAPTURE, PREVIEW, PLAY, STUDIO, LIVE, EXPORT.
 */
@Composable
fun CaliperTabIcon(
    tabKey: String,
    tint: Color,
    modifier: Modifier = Modifier.size(19.dp),
) {
    Canvas(modifier = modifier) {
        val w = size.width
        val h = size.height
        val sw = size.minDimension * 0.095f
        val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
        when (tabKey) {
            "CAPTURE" -> {
                val m = w * 0.14f
                val t = w * 0.24f
                // Four viewfinder corner brackets
                drawPath(Path().apply { moveTo(m, m + t); lineTo(m, m); lineTo(m + t, m) }, tint, style = stroke)
                drawPath(Path().apply { moveTo(w - m - t, m); lineTo(w - m, m); lineTo(w - m, m + t) }, tint, style = stroke)
                drawPath(Path().apply { moveTo(m, h - m - t); lineTo(m, h - m); lineTo(m + t, h - m) }, tint, style = stroke)
                drawPath(Path().apply { moveTo(w - m - t, h - m); lineTo(w - m, h - m); lineTo(w - m, h - m - t) }, tint, style = stroke)
                drawCircle(tint, radius = w * 0.12f, center = Offset(w / 2f, h / 2f), style = stroke)
            }
            "PREVIEW" -> {
                // Isometric 3D cube wireframe
                val cx = w / 2f
                val r = w * 0.36f
                val top = Offset(cx, h * 0.12f)
                val tr = Offset(cx + r, h * 0.32f)
                val br = Offset(cx + r, h * 0.68f)
                val bot = Offset(cx, h * 0.88f)
                val bl = Offset(cx - r, h * 0.68f)
                val tl = Offset(cx - r, h * 0.32f)
                val c = Offset(cx, h * 0.50f)
                drawPath(Path().apply { moveTo(top.x, top.y); lineTo(tr.x, tr.y); lineTo(br.x, br.y); lineTo(bot.x, bot.y); lineTo(bl.x, bl.y); lineTo(tl.x, tl.y); close() }, tint, style = stroke)
                drawLine(tint, tl, c, strokeWidth = sw, cap = StrokeCap.Round)
                drawLine(tint, tr, c, strokeWidth = sw, cap = StrokeCap.Round)
                drawLine(tint, c, bot, strokeWidth = sw, cap = StrokeCap.Round)
            }
            "PLAY" -> {
                // Precision play triangle inside subtle ring
                drawCircle(tint, radius = w * 0.39f, center = Offset(w / 2f, h / 2f), style = stroke)
                val tri = Path().apply {
                    moveTo(w * 0.43f, h * 0.34f)
                    lineTo(w * 0.68f, h * 0.50f)
                    lineTo(w * 0.43f, h * 0.66f)
                    close()
                }
                drawPath(tri, tint, style = stroke)
            }
            "STUDIO" -> {
                // Dual-layer closet / studio waveform bars
                val xs = floatArrayOf(0.20f, 0.35f, 0.50f, 0.65f, 0.80f)
                val hs = floatArrayOf(0.24f, 0.48f, 0.72f, 0.42f, 0.28f)
                for (i in xs.indices) {
                    val x = w * xs[i]
                    val half = h * hs[i] * 0.5f
                    drawLine(tint, Offset(x, h * 0.5f - half), Offset(x, h * 0.5f + half), strokeWidth = sw * 1.15f, cap = StrokeCap.Round)
                }
            }
            "LIVE" -> {
                // Broadcast beacon dot + symmetric arcs
                drawCircle(tint, radius = w * 0.095f, center = Offset(w / 2f, h / 2f))
                drawArc(tint, startAngle = 140f, sweepAngle = 80f, useCenter = false, topLeft = Offset(w * 0.24f, h * 0.24f), size = Size(w * 0.52f, h * 0.52f), style = stroke)
                drawArc(tint, startAngle = -40f, sweepAngle = 80f, useCenter = false, topLeft = Offset(w * 0.24f, h * 0.24f), size = Size(w * 0.52f, h * 0.52f), style = stroke)
                drawArc(tint, startAngle = 135f, sweepAngle = 90f, useCenter = false, topLeft = Offset(w * 0.09f, h * 0.09f), size = Size(w * 0.82f, h * 0.82f), style = stroke)
                drawArc(tint, startAngle = -45f, sweepAngle = 90f, useCenter = false, topLeft = Offset(w * 0.09f, h * 0.09f), size = Size(w * 0.82f, h * 0.82f), style = stroke)
            }
            else -> {
                // EXPORT — precision upward tray arrow
                drawLine(tint, Offset(w * 0.5f, h * 0.62f), Offset(w * 0.5f, h * 0.16f), strokeWidth = sw, cap = StrokeCap.Round)
                drawPath(Path().apply { moveTo(w * 0.30f, h * 0.34f); lineTo(w * 0.5f, h * 0.15f); lineTo(w * 0.70f, h * 0.34f) }, tint, style = stroke)
                drawPath(Path().apply { moveTo(w * 0.18f, h * 0.62f); lineTo(w * 0.18f, h * 0.82f); lineTo(w * 0.82f, h * 0.82f); lineTo(w * 0.82f, h * 0.62f) }, tint, style = stroke)
            }
        }
    }
}

/** 4 corner viewfinder reticle ticks overlaid on camera/preview stages. */
@Composable
fun CaliperReticleBrackets(
    active: Boolean,
    inset: Dp = 14.dp,
    tickLength: Dp = 16.dp,
    modifier: Modifier = Modifier,
) {
    val colors = LocalCaliperColors.current
    val tickColor = if (active) colors.signal else colors.strong
    Canvas(modifier = modifier.fillMaxSize()) {
        val m = inset.toPx()
        val len = tickLength.toPx()
        val sw = 1.5.dp.toPx()
        val w = size.width
        val h = size.height
        // Top-left
        drawLine(tickColor, Offset(m, m), Offset(m + len, m), sw)
        drawLine(tickColor, Offset(m, m), Offset(m, m + len), sw)
        // Top-right
        drawLine(tickColor, Offset(w - m, m), Offset(w - m - len, m), sw)
        drawLine(tickColor, Offset(w - m, m), Offset(w - m, m + len), sw)
        // Bottom-left
        drawLine(tickColor, Offset(m, h - m), Offset(m + len, h - m), sw)
        drawLine(tickColor, Offset(m, h - m), Offset(m, h - m - len), sw)
        // Bottom-right
        drawLine(tickColor, Offset(w - m, h - m), Offset(w - m - len, h - m), sw)
        drawLine(tickColor, Offset(w - m, h - m), Offset(w - m, h - m - len), sw)
    }
}

/** 24-bar segmented VU level meter matching web `VuRibbon` visual language. */
@Composable
fun CaliperSegmentedVuMeter(
    level: Float,
    clipping: Boolean,
    active: Boolean,
    bars: Int = 24,
    modifier: Modifier = Modifier,
) {
    val colors = LocalCaliperColors.current
    val clamped = level.coerceIn(0f, 1f)
    val litCount = if (active) (clamped * bars).roundToInt() else 0
    Row(
        modifier = modifier
            .fillMaxWidth()
            .height(16.dp)
            .clip(RoundedCornerShape(4.dp))
            .background(colors.well)
            .border(1.dp, colors.hairline, RoundedCornerShape(4.dp))
            .padding(horizontal = 4.dp, vertical = 3.dp),
        horizontalArrangement = Arrangement.spacedBy(2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        for (i in 0 until bars) {
            val lit = i < litCount
            val barColor = when {
                !lit -> colors.raised
                clipping && i >= bars - 4 -> colors.error
                i >= (bars * 0.78f).toInt() -> colors.signal
                i >= (bars * 0.56f).toInt() -> colors.warn
                else -> colors.live
            }
            Box(
                modifier = Modifier
                    .weight(1f)
                    .height(10.dp)
                    .clip(RoundedCornerShape(2.dp))
                    .background(barColor),
            )
        }
    }
}

/** Compact live ARKit-52 micro-bar meter for Live Link diagnostics. */
@Composable
fun CaliperBlendshapeBar(
    label: String,
    value: Float,
    modifier: Modifier = Modifier,
) {
    val colors = LocalCaliperColors.current
    val v = abs(value).coerceIn(0f, 1f)
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(8.dp))
            .background(colors.chassis)
            .border(1.dp, colors.hairline, RoundedCornerShape(8.dp))
            .padding(horizontal = 10.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = label.uppercase(),
                color = colors.inkMuted,
                fontSize = 9.5.sp,
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.Medium,
                letterSpacing = 0.8.sp,
            )
            Text(
                text = "%.2f".format(v),
                color = if (v > 0.25f) colors.signal else colors.inkPrimary,
                fontSize = 10.5.sp,
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.SemiBold,
            )
        }
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(4.dp)
                .clip(CircleShape)
                .background(colors.well),
        ) {
            Box(
                modifier = Modifier
                    .fillMaxWidth(v.coerceAtLeast(0.02f))
                    .height(4.dp)
                    .clip(CircleShape)
                    .background(if (v > 0.45f) colors.signal else colors.live),
            )
        }
    }
}

/** Crisp monospace telemetry pill (`SHP 84`, `SYM 0.94`, `EXP 132`). */
@Composable
fun CaliperTelemetryPill(
    label: String,
    value: String,
    accent: Color? = null,
    modifier: Modifier = Modifier,
) {
    val colors = LocalCaliperColors.current
    Row(
        modifier = modifier
            .clip(RoundedCornerShape(6.dp))
            .background(colors.voidBg.copy(alpha = 0.72f))
            .border(1.dp, colors.hairline, RoundedCornerShape(6.dp))
            .padding(horizontal = 8.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(5.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            color = colors.inkMuted,
            fontSize = 9.5.sp,
            fontFamily = FontFamily.Monospace,
            letterSpacing = 0.7.sp,
        )
        Text(
            text = value,
            color = accent ?: colors.inkPrimary,
            fontSize = 10.5.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.SemiBold,
        )
    }
}

/** Format-badged export file row (`HTML`, `PLY`, `SPLAT`, `ZIP`, `GLB`, `C2PA`). */
@Composable
fun CaliperExportCard(
    badge: String,
    badgeColor: Color,
    title: String,
    subtitle: String,
    meta: String,
    onClick: () -> Unit,
) {
    val colors = LocalCaliperColors.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(colors.chassis)
            .border(1.dp, colors.hairline, RoundedCornerShape(12.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            modifier = Modifier
                .width(46.dp)
                .height(34.dp)
                .clip(RoundedCornerShape(7.dp))
                .background(badgeColor.copy(alpha = 0.14f))
                .border(1.dp, badgeColor.copy(alpha = 0.45f), RoundedCornerShape(7.dp)),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = badge,
                color = badgeColor,
                fontSize = 9.5.sp,
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.Bold,
                letterSpacing = 0.6.sp,
            )
        }
        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, color = colors.inkPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
            Text(subtitle, color = colors.inkSecondary, fontSize = 11.5.sp)
        }
        Text(
            text = meta,
            color = colors.signal,
            fontSize = 11.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.SemiBold,
        )
    }
}

/** Small live status indicator pill with dot. */
@Composable
fun CaliperStatusPill(
    label: String,
    dotColor: Color,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier = modifier
            .clip(CircleShape)
            .background(dotColor.copy(alpha = 0.12f))
            .border(1.dp, dotColor.copy(alpha = 0.35f), CircleShape)
            .padding(horizontal = 9.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(5.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            modifier = Modifier
                .size(6.dp)
                .clip(CircleShape)
                .background(dotColor),
        )
        Text(
            text = label,
            color = dotColor,
            fontSize = 10.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.SemiBold,
            letterSpacing = 0.6.sp,
        )
    }
}
