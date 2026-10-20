package app.parame.capture.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import app.parame.capture.capture.ScanCloudData
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Interactive depth-sorted 3D cloud/Gaussian viewer supporting:
 * - Drag-to-orbit + pinch-to-zoom (`toolMode = "orbit"`)
 * - 3D finger eraser ray-sphere (`toolMode = "erase"`, invokes `onEraseSphere(center, radius)`)
 * - Poke & spring ripple physics (`toolMode = "poke"`)
 * - 6 live FX modes: Natural, Hologram, Marble, Gold, Pointillist, Shatter
 * - Exact active-index masking from Rust `EraserSession`
 */
@Composable
fun RealScanCanvas(
    cloud: ScanCloudData,
    modifier: Modifier = Modifier,
    fxMode: String = "Natural",
    eraserFraction: Float = 0f,
    activeIndices: IntArray? = null,
    toolMode: String = "orbit",
    onEraseSphere: ((center: FloatArray, radius: Float) -> Unit)? = null,
    keyColor: Color = Color(0xFFF5E6C8),
    ceramic: Boolean = false,
    autoOrbit: Boolean = false,
) {
    val count = cloud.positions.size / 3
    val normalized = remember(cloud) {
        var mx = 0f; var my = 0f; var mz = 0f
        for (i in 0 until count) {
            mx += cloud.positions[i * 3]
            my += cloud.positions[i * 3 + 1]
            mz += cloud.positions[i * 3 + 2]
        }
        if (count > 0) { mx /= count; my /= count; mz /= count }
        var maxR = 0.05f
        val radii = FloatArray(count)
        for (i in 0 until count) {
            val dx = cloud.positions[i * 3] - mx
            val dy = cloud.positions[i * 3 + 1] - my
            val dz = cloud.positions[i * 3 + 2] - mz
            val r = sqrt(dx * dx + dy * dy + dz * dz)
            radii[i] = r
            if (r > maxR) maxR = r
        }
        Triple(floatArrayOf(mx, my, mz, maxR), radii, BooleanArray(count) { true })
    }

    val activeMask = remember(activeIndices, count) {
        if (activeIndices == null) null
        else BooleanArray(count).also { mask ->
            for (idx in activeIndices) {
                if (idx in 0 until count) mask[idx] = true
            }
        }
    }

    var yaw by remember { mutableFloatStateOf(0f) }
    var pitch by remember { mutableFloatStateOf(0f) }
    var zoom by remember { mutableFloatStateOf(1f) }
    var timeS by remember { mutableFloatStateOf(0f) }
    var shatter by remember { mutableFloatStateOf(0f) }
    var pokeStrength by remember { mutableFloatStateOf(0f) }
    var pokeCenter by remember { mutableStateOf(floatArrayOf(0f, 0f, 0f)) }
    var canvasW by remember { mutableFloatStateOf(1f) }
    var canvasH by remember { mutableFloatStateOf(1f) }

    LaunchedEffect(fxMode, autoOrbit, toolMode) {
        var lastNs = 0L
        while (true) {
            withFrameNanos { ns ->
                val dt = if (lastNs == 0L) 0.016f else ((ns - lastNs) / 1_000_000_000f).coerceIn(0f, 0.05f)
                lastNs = ns
                timeS += dt
                if (autoOrbit && toolMode == "orbit") yaw += dt * 0.42f
                val target = if (fxMode == "Shatter") 0.85f else 0f
                shatter += (target - shatter) * 0.12f
                if (pokeStrength > 0.002f) pokeStrength *= 0.90f
            }
        }
    }

    fun pickNearestWorldPoint(tap: Offset): FloatArray? {
        val (centerAndMax, radii, _) = normalized
        val mx = centerAndMax[0]; val my = centerAndMax[1]; val mz = centerAndMax[2]
        val maxR = centerAndMax[3]
        val cutR = maxR * (1f - eraserFraction * 0.65f)
        val cx = canvasW * 0.5f
        val cy = canvasH * 0.5f
        val scale = min(canvasW, canvasH) * 0.40f * zoom / maxR
        val cosY = cos(yaw); val sinY = sin(yaw)
        val cosP = cos(pitch); val sinP = sin(pitch)

        var bestIdx = -1
        var bestDist2 = Float.MAX_VALUE
        var bestZ = -Float.MAX_VALUE
        for (i in 0 until count) {
            if (radii[i] > cutR) continue
            if (activeMask != null && !activeMask[i]) continue
            val px = cloud.positions[i * 3] - mx
            val py = cloud.positions[i * 3 + 1] - my
            val pz = cloud.positions[i * 3 + 2] - mz
            val x1 = px * cosY - pz * sinY
            val z1 = px * sinY + pz * cosY
            val y2 = py * cosP - z1 * sinP
            val z2 = py * sinP + z1 * cosP
            val depth = (2.8f / (2.8f - z2 / maxR)).coerceIn(0.45f, 1.85f)
            val sx = cx + x1 * scale * depth
            val sy = cy - y2 * scale * depth
            val dx = sx - tap.x
            val dy = sy - tap.y
            val d2 = dx * dx + dy * dy
            if (d2 < 42f * 42f && (d2 < bestDist2 || (d2 < bestDist2 + 20f && z2 > bestZ))) {
                bestDist2 = d2
                bestZ = z2
                bestIdx = i
            }
        }
        return if (bestIdx >= 0) {
            floatArrayOf(
                cloud.positions[bestIdx * 3],
                cloud.positions[bestIdx * 3 + 1],
                cloud.positions[bestIdx * 3 + 2],
            )
        } else null
    }

    Canvas(
        modifier = modifier
            .pointerInput(toolMode, activeMask, cloud, eraserFraction) {
                if (toolMode == "orbit") {
                    detectTransformGestures { _, pan, gestureZoom, _ ->
                        yaw += pan.x * 0.01f
                        pitch = (pitch + pan.y * 0.008f).coerceIn(-0.75f, 0.75f)
                        zoom = (zoom * gestureZoom).coerceIn(0.6f, 2.5f)
                    }
                } else {
                    detectTapGestures { offset ->
                        val hit = pickNearestWorldPoint(offset) ?: return@detectTapGestures
                        if (toolMode == "erase") {
                            val maxR = normalized.first[3]
                            onEraseSphere?.invoke(hit, maxR * 0.16f)
                        } else if (toolMode == "poke") {
                            pokeCenter = hit
                            pokeStrength = 1.0f
                        }
                    }
                }
            },
    ) {
        canvasW = size.width
        canvasH = size.height

        val (centerAndMax, radii, _) = normalized
        val mx = centerAndMax[0]; val my = centerAndMax[1]; val mz = centerAndMax[2]
        val maxR = centerAndMax[3]
        val cutR = maxR * (1f - eraserFraction * 0.65f)
        val cx = size.width * 0.5f
        val cy = size.height * 0.5f
        val scale = min(size.width, size.height) * 0.40f * zoom / maxR
        val cosY = cos(yaw); val sinY = sin(yaw)
        val cosP = cos(pitch); val sinP = sin(pitch)

        val stride = (count / 3600).coerceAtLeast(1)
        val ptBase = (size.minDimension / 160f).coerceIn(3f, 8.2f)

        data class DrawPt(val sx: Float, val sy: Float, val z2: Float, val depth: Float, val idx: Int)
        val drawList = ArrayList<DrawPt>((count / stride) + 1)

        var i = 0
        while (i < count) {
            if (radii[i] <= cutR && (activeMask == null || activeMask[i])) {
                var wx = cloud.positions[i * 3]
                var wy = cloud.positions[i * 3 + 1]
                var wz = cloud.positions[i * 3 + 2]
                if (pokeStrength > 0.005f) {
                    val pdx = wx - pokeCenter[0]
                    val pdy = wy - pokeCenter[1]
                    val pdz = wz - pokeCenter[2]
                    val d = sqrt(pdx * pdx + pdy * pdy + pdz * pdz)
                    val falloff = exp(-(d * d) / (maxR * maxR * 0.12f))
                    val ripple = sin(d / maxR * 18f - timeS * 16f) * pokeStrength * falloff * maxR * 0.09f
                    wz -= ripple
                    wy += ripple * 0.35f
                }
                var px = wx - mx
                var py = wy - my
                var pz = wz - mz
                if (shatter > 0.005f) {
                    val push = shatter * 0.72f
                    px += px * push
                    py += py * push + sin(i.toFloat() * 0.7f + timeS * 2f) * shatter * 0.05f
                    pz += pz * push
                }
                val x1 = px * cosY - pz * sinY
                val z1 = px * sinY + pz * cosY
                val y2 = py * cosP - z1 * sinP
                val z2 = py * sinP + z1 * cosP
                val depth = (2.8f / (2.8f - z2 / maxR)).coerceIn(0.45f, 1.85f)
                drawList.add(DrawPt(cx + x1 * scale * depth, cy - y2 * scale * depth, z2, depth, i))
            }
            i += stride
        }
        drawList.sortBy { it.z2 }

        for (pt in drawList) {
            val r = (cloud.colors[pt.idx * 3].toInt() and 0xFF) / 255f
            val g = (cloud.colors[pt.idx * 3 + 1].toInt() and 0xFF) / 255f
            val b = (cloud.colors[pt.idx * 3 + 2].toInt() and 0xFF) / 255f
            val lum = (0.2126f * r + 0.7152f * g + 0.0722f * b).coerceIn(0.14f, 1f)

            val drawColor = when (fxMode) {
                "Hologram" -> {
                    val scan = 0.5f + 0.5f * sin(pt.sy * 0.08f - timeS * 4f)
                    Color(1f, (0.35f + 0.45f * scan).coerceIn(0f, 1f), (0.20f + 0.25f * scan).coerceIn(0f, 1f), 0.80f)
                }
                "Marble" -> {
                    val tint = if (ceramic) 0.74f else 0.96f
                    Color(lum * tint, lum * tint * 0.97f, lum * tint * 0.92f, 0.90f)
                }
                "Gold" -> Color(
                    (0.54f + lum * 0.46f).coerceIn(0f, 1f),
                    (0.36f + lum * 0.46f).coerceIn(0f, 1f),
                    (0.10f + lum * 0.26f).coerceIn(0f, 1f),
                    0.92f,
                )
                "Pointillist" -> {
                    val gain = if (pt.idx % 3 == 0) 1.15f else 0.92f
                    Color(
                        (r * keyColor.red * gain).coerceIn(0f, 1f),
                        (g * keyColor.green * gain).coerceIn(0f, 1f),
                        (b * keyColor.blue * gain).coerceIn(0f, 1f),
                        0.88f,
                    )
                }
                else -> Color(
                    (r * keyColor.red).coerceIn(0f, 1f),
                    (g * keyColor.green).coerceIn(0f, 1f),
                    (b * keyColor.blue).coerceIn(0f, 1f),
                    0.90f,
                )
            }
            val rad = if (fxMode == "Pointillist") ptBase * 0.65f * pt.depth else ptBase * pt.depth
            drawOval(
                color = drawColor,
                topLeft = Offset(pt.sx - rad * 1.1f, pt.sy - rad * 0.9f),
                size = Size(rad * 2.2f, rad * 1.8f),
            )
        }
    }
}
