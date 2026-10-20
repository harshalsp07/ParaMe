package app.parame.capture.games

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.view.HapticFeedbackConstants
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.parame.capture.capture.LiveFaceMetrics
import app.parame.capture.capture.LiveFaceTrackerPip
import app.parame.capture.capture.SavedScanSummary
import app.parame.capture.capture.ScanCloudData
import app.parame.capture.ui.theme.LocalCaliperColors
import kotlinx.coroutines.delay
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

private enum class PlayMode(val label: String) {
    SMASH("Face Smash"),
    BLINK("Don't Blink"),
    BLITZ("Expr Blitz"),
    BEAT("Beat Drop"),
}

private data class BlitzChallenge(
    val title: String,
    val cue: String,
    val matcher: (FloatArray) -> Float,
    val threshold: Float = 0.42f,
)

// Indices match canonical alphabetical ARKit-52 order in FaceLandmarkAnalyzer.kt
private val BLITZ_CHALLENGES = listOf(
    BlitzChallenge("Big Smile", "Show a wide smile", { (it[43] + it[44]) * 0.5f }, 0.48f),
    BlitzChallenge("Jaw Drop", "Open your mouth wide", { it[24] }, 0.48f),
    BlitzChallenge("Raise Brows", "Look surprised", { it[2] }, 0.42f),
    BlitzChallenge("Kiss / Pucker", "Pucker your lips", { it[37] }, 0.42f),
    BlitzChallenge("Wink", "Wink either eye", { kotlin.math.max(it[8], it[9]) }, 0.55f),
    BlitzChallenge("Furrow Brows", "Focus / frown brows", { (it[0] + it[1]) * 0.5f }, 0.36f),
)

private fun shareScore(context: Context, title: String, text: String) {
    val intent = Intent(Intent.ACTION_SEND).apply {
        type = "text/plain"
        putExtra(Intent.EXTRA_SUBJECT, title)
        putExtra(Intent.EXTRA_TEXT, text)
    }
    context.startActivity(Intent.createChooser(intent, "Share score"))
}

@Composable
fun AvatarGamesScreen(
    scan: SavedScanSummary?,
    cloud: ScanCloudData?,
    liveMetrics: LiveFaceMetrics?,
    hasAudioPerm: Boolean,
    hasCameraPerm: Boolean,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    onEnsureCameraHost: () -> Unit,
) {
    val context = LocalContext.current
    val colors = LocalCaliperColors.current
    val prefs = remember { context.getSharedPreferences("parame_games", Context.MODE_PRIVATE) }
    var mode by remember { mutableStateOf(PlayMode.SMASH) }

    Column(
        modifier = Modifier.fillMaxSize().padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Column {
            Text("Play & Trends", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
            Text("Games & viral shaders driven by your real scan, sensors & mic.", color = colors.inkSecondary, fontSize = 12.5.sp)
        }

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(10.dp))
                .background(colors.chassis)
                .border(1.dp, colors.hairline, RoundedCornerShape(10.dp))
                .padding(3.dp),
        ) {
            PlayMode.entries.forEach { m ->
                val active = m == mode
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .heightIn(min = 40.dp)
                        .clip(RoundedCornerShape(7.dp))
                        .background(if (active) colors.raised else Color.Transparent)
                        .clickable { mode = m },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        m.label,
                        fontSize = 10.5.sp,
                        fontWeight = if (active) FontWeight.SemiBold else FontWeight.Medium,
                        color = if (active) colors.inkPrimary else colors.inkSecondary,
                    )
                }
            }
        }

        val gameMod = Modifier.weight(1f).fillMaxWidth()
        when (mode) {
            PlayMode.SMASH -> FaceSmashGame(modifier = gameMod, cloud = cloud, onGoScan = onEnsureCameraHost)
            PlayMode.BLINK -> DontBlinkGame(
                modifier = gameMod,
                liveMetrics = liveMetrics,
                hasCameraPerm = hasCameraPerm,
                onLiveFace = onLiveFace,
                bestMs = prefs.getLong("best_blink_ms", 0L),
                onNewBest = { prefs.edit().putLong("best_blink_ms", it).apply() },
                onShare = { ms -> shareScore(context, "ParaMe Don't Blink", "I lasted ${"%.2f".format(ms / 1000.0)}s in Don't Blink on ParaMe Capture!") },
                onGoScan = onEnsureCameraHost,
            )
            PlayMode.BLITZ -> ExpressionBlitzGame(
                modifier = gameMod,
                liveMetrics = liveMetrics,
                hasCameraPerm = hasCameraPerm,
                onLiveFace = onLiveFace,
                bestScore = prefs.getInt("best_blitz_score", 0),
                onNewBest = { prefs.edit().putInt("best_blitz_score", it).apply() },
                onShare = { sc -> shareScore(context, "ParaMe Expression Blitz", "I scored $sc in 15s on ParaMe Expression Blitz!") },
                onGoScan = onEnsureCameraHost,
            )
            PlayMode.BEAT -> BeatDropVisualizer(
                modifier = gameMod,
                cloud = cloud,
                scanName = scan?.name,
                hasAudioPerm = hasAudioPerm,
            )
        }
    }
}

/**
 * Game 1: Real Accelerometer Shake-to-Smash Physics on your real captured 3D face.
 */
@Composable
private fun FaceSmashGame(modifier: Modifier = Modifier, cloud: ScanCloudData?, onGoScan: () -> Unit) {
    val context = LocalContext.current
    val view = LocalView.current
    val colors = LocalCaliperColors.current

    val count = cloud?.let { (it.positions.size / 3).coerceAtMost(1400) } ?: 640
    val stride = cloud?.let { ((it.positions.size / 3) / count).coerceAtLeast(1) } ?: 1

    val base = remember(cloud) {
        val bx = FloatArray(count)
        val by = FloatArray(count)
        val cols = IntArray(count)
        if (cloud != null && cloud.positions.isNotEmpty()) {
            var mx = 0f; var my = 0f; var maxR = 0.05f
            val total = cloud.positions.size / 3
            for (i in 0 until total) { mx += cloud.positions[i * 3]; my += cloud.positions[i * 3 + 1] }
            mx /= total; my /= total
            for (i in 0 until total) {
                val r = sqrt((cloud.positions[i * 3] - mx).let { it * it } + (cloud.positions[i * 3 + 1] - my).let { it * it })
                if (r > maxR) maxR = r
            }
            for (k in 0 until count) {
                val idx = (k * stride).coerceAtMost(total - 1)
                bx[k] = (cloud.positions[idx * 3] - mx) / maxR
                by[k] = -(cloud.positions[idx * 3 + 1] - my) / maxR
                val r = cloud.colors[idx * 3].toInt() and 0xFF
                val g = cloud.colors[idx * 3 + 1].toInt() and 0xFF
                val b = cloud.colors[idx * 3 + 2].toInt() and 0xFF
                cols[k] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        } else {
            val g = Math.PI * (3.0 - sqrt(5.0))
            for (k in 0 until count) {
                val yy = 1f - (k.toFloat() / count) * 2f
                val rad = sqrt((1f - yy * yy).coerceAtLeast(0f))
                val th = (g * k).toFloat()
                bx[k] = cos(th) * rad * 0.68f
                by[k] = -yy * 0.85f
                cols[k] = if (yy > 0.35f) 0xFF2E2A26.toInt() else 0xFFC89678.toInt()
            }
        }
        Triple(bx, by, cols)
    }

    val ox = remember(cloud) { FloatArray(count) }
    val oy = remember(cloud) { FloatArray(count) }
    val vx = remember(cloud) { FloatArray(count) }
    val vy = remember(cloud) { FloatArray(count) }
    var smashed by remember { mutableStateOf(false) }
    var tiltX by remember { mutableFloatStateOf(0f) }
    var tiltY by remember { mutableFloatStateOf(0.8f) }
    var frameTick by remember { mutableIntStateOf(0) }

    fun triggerSmash(power: Float = 1f) {
        smashed = true
        for (i in 0 until count) {
            val ang = Random.nextFloat() * 6.283f
            val spd = (0.4f + Random.nextFloat() * 1.4f) * power
            vx[i] = cos(ang) * spd
            vy[i] = sin(ang) * spd - 0.5f * power
        }
        view.performHapticFeedback(HapticFeedbackConstants.CONFIRM)
    }

    DisposableEffect(Unit) {
        val sm = context.getSystemService(SensorManager::class.java)
        val accel = sm?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        val listener = object : SensorEventListener {
            private var lastShake = 0L
            override fun onSensorChanged(e: SensorEvent) {
                val ax = e.values[0]; val ay = e.values[1]; val az = e.values[2]
                tiltX = (-ax / 9.8f).coerceIn(-1f, 1f)
                tiltY = (ay / 9.8f).coerceIn(-1f, 1f)
                val mag = sqrt(ax * ax + ay * ay + az * az)
                val now = System.currentTimeMillis()
                if (mag > 19.5f && now - lastShake > 450L) {
                    lastShake = now
                    triggerSmash(1.25f)
                }
            }
            override fun onAccuracyChanged(s: Sensor?, a: Int) = Unit
        }
        accel?.let { sm.registerListener(listener, it, SensorManager.SENSOR_DELAY_GAME) }
        onDispose { sm?.unregisterListener(listener) }
    }

    LaunchedEffect(Unit) {
        var lastNs = 0L
        while (true) {
            withFrameNanos { ns ->
                val dt = if (lastNs == 0L) 0.016f else ((ns - lastNs) / 1_000_000_000f).coerceIn(0f, 0.04f)
                lastNs = ns
                for (i in 0 until count) {
                    if (smashed) {
                        vx[i] += tiltX * 1.9f * dt
                        vy[i] += tiltY * 1.9f * dt
                        vx[i] *= 0.985f
                        vy[i] *= 0.985f
                        ox[i] += vx[i] * dt
                        oy[i] += vy[i] * dt
                        if (ox[i] < -1.25f || ox[i] > 1.25f) { ox[i] = ox[i].coerceIn(-1.25f, 1.25f); vx[i] *= -0.55f }
                        if (oy[i] < -1.25f || oy[i] > 1.25f) { oy[i] = oy[i].coerceIn(-1.25f, 1.25f); vy[i] *= -0.55f }
                    } else {
                        ox[i] += (0f - ox[i]) * 0.14f
                        oy[i] += (0f - oy[i]) * 0.14f
                        vx[i] *= 0.8f
                        vy[i] *= 0.8f
                    }
                }
                frameTick++
            }
        }
    }

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .clip(RoundedCornerShape(14.dp))
                .background(colors.chassis)
                .border(1.dp, colors.hairline, RoundedCornerShape(14.dp)),
        ) {
            Canvas(
                modifier = Modifier.fillMaxSize().pointerInput(Unit) {
                    detectDragGestures { _, drag ->
                        val mag = sqrt(drag.x * drag.x + drag.y * drag.y)
                        if (mag > 28f) triggerSmash((mag / 40f).coerceIn(0.8f, 1.8f))
                    }
                },
            ) {
                val _tick = frameTick
                val (bx, by, cols) = base
                val cx = size.width * 0.5f
                val cy = size.height * 0.5f
                val s = kotlin.math.min(size.width, size.height) * 0.36f
                val r = (size.minDimension / 135f).coerceIn(3f, 7f)
                for (i in 0 until count) {
                    drawOval(
                        color = Color(cols[i]),
                        topLeft = Offset(cx + (bx[i] + ox[i]) * s - r, cy + (by[i] + oy[i]) * s - r),
                        size = Size(r * 2f, r * 1.8f),
                    )
                }
            }
            Text(
                text = if (smashed) "Tilt phone to swirl particles!" else "Shake phone or swipe hard to smash",
                color = colors.inkSecondary,
                fontSize = 11.5.sp,
                modifier = Modifier.align(Alignment.BottomStart).padding(12.dp),
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Button(
                onClick = { if (smashed) smashed = false else triggerSmash(1.2f) },
                modifier = Modifier.weight(1f).heightIn(min = 50.dp),
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text(if (smashed) "Snap back" else "Smash face", fontWeight = FontWeight.SemiBold)
            }
            if (cloud == null) {
                OutlinedButton(onClick = onGoScan, modifier = Modifier.heightIn(min = 50.dp), shape = RoundedCornerShape(12.dp)) {
                    Text("Scan me", color = colors.inkPrimary)
                }
            }
        }
    }
}

/**
 * Game 2: "Don't Blink!" real MediaPipe eye-blink staring contest challenge.
 */
@Composable
private fun DontBlinkGame(
    modifier: Modifier = Modifier,
    liveMetrics: LiveFaceMetrics?,
    hasCameraPerm: Boolean,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    bestMs: Long,
    onNewBest: (Long) -> Unit,
    onShare: (Long) -> Unit,
    onGoScan: () -> Unit,
) {
    val view = LocalView.current
    val colors = LocalCaliperColors.current
    val latestMetrics by rememberUpdatedState(liveMetrics)
    val latestBestMs by rememberUpdatedState(bestMs)
    var running by remember { mutableStateOf(false) }
    var elapsedMs by remember { mutableLongStateOf(0L) }
    var lastResultMs by remember { mutableLongStateOf(0L) }
    var failedMsg by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        val start = System.currentTimeMillis()
        var lastTickS = 0L
        while (running) {
            elapsedMs = System.currentTimeMillis() - start
            val sec = elapsedMs / 5000L
            if (sec > lastTickS) {
                lastTickS = sec
                view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
            }
            val m = latestMetrics
            if (m != null && m.eyeOpenness < 0.36f && elapsedMs > 400L) {
                running = false
                lastResultMs = elapsedMs
                failedMsg = "YOU BLINKED!"
                if (elapsedMs > latestBestMs) onNewBest(elapsedMs)
                view.performHapticFeedback(HapticFeedbackConstants.CONFIRM)
            }
            delay(33L)
        }
    }

    Column(
        modifier = modifier.clip(RoundedCornerShape(14.dp)).background(colors.chassis)
            .border(1.dp, if (failedMsg != null) colors.signal else colors.hairline, RoundedCornerShape(14.dp)).padding(20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.SpaceBetween,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.Top,
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp), modifier = Modifier.weight(1f)) {
                Text("DON'T BLINK CHALLENGE", color = colors.inkSecondary, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)
                Text(
                    text = liveMetrics?.let { "Eyes open: ${(it.eyeOpenness * 100).toInt()}%" }
                        ?: if (hasCameraPerm) "Center face in PiP camera" else "Camera permission off — manual stop",
                    color = colors.inkSecondary,
                    fontSize = 11.5.sp,
                )
            }
            LiveFaceTrackerPip(
                hasCameraPerm = hasCameraPerm,
                onMetrics = onLiveFace,
            )
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(
                text = "%.2fs".format((if (running) elapsedMs else lastResultMs) / 1000.0),
                color = if (failedMsg != null) colors.signal else colors.inkPrimary,
                fontSize = 54.sp,
                fontWeight = FontWeight.Bold,
                fontFamily = FontFamily.Monospace,
            )
            failedMsg?.let { Text(it, color = colors.signal, fontWeight = FontWeight.Bold, fontSize = 15.sp) }
            Spacer(Modifier.height(6.dp))
            Text("Best: ${"%.2f".format(bestMs / 1000.0)}s", color = colors.live, fontSize = 13.sp, fontFamily = FontFamily.Monospace)
        }

        Column(verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            Button(
                onClick = {
                    if (!running) { failedMsg = null; elapsedMs = 0L; running = true }
                    else { running = false; lastResultMs = elapsedMs; if (elapsedMs > bestMs) onNewBest(elapsedMs) }
                },
                modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text(if (running) "I blinked (stop)" else "Start staring contest", fontWeight = FontWeight.SemiBold)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (lastResultMs > 0L) {
                    OutlinedButton(onClick = { onShare(lastResultMs) }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(10.dp)) {
                        Text("Share score", color = colors.inkPrimary)
                    }
                }
                if (!hasCameraPerm) {
                    OutlinedButton(onClick = onGoScan, modifier = Modifier.weight(1f), shape = RoundedCornerShape(10.dp)) {
                        Text("Allow camera", color = colors.inkPrimary)
                    }
                }
            }
        }
    }
}

/**
 * Game 3: "Expression Blitz" — 15-second rapid-fire ARKit-52 face-mimic arcade game.
 */
@Composable
private fun ExpressionBlitzGame(
    modifier: Modifier = Modifier,
    liveMetrics: LiveFaceMetrics?,
    hasCameraPerm: Boolean,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    bestScore: Int,
    onNewBest: (Int) -> Unit,
    onShare: (Int) -> Unit,
    onGoScan: () -> Unit,
) {
    val view = LocalView.current
    val colors = LocalCaliperColors.current
    val latestMetrics by rememberUpdatedState(liveMetrics)
    val latestBestScore by rememberUpdatedState(bestScore)
    var playing by remember { mutableStateOf(false) }
    var timeLeftMs by remember { mutableLongStateOf(15_000L) }
    var score by remember { mutableIntStateOf(0) }
    var streak by remember { mutableIntStateOf(1) }
    var challengeIdx by remember { mutableIntStateOf(0) }
    val challenge = BLITZ_CHALLENGES[challengeIdx % BLITZ_CHALLENGES.size]
    val liveMatch = liveMetrics?.let { challenge.matcher(it.arkit52) } ?: 0f

    LaunchedEffect(playing) {
        if (!playing) return@LaunchedEffect
        val end = System.currentTimeMillis() + 15_000L
        var holdFrames = 0
        while (playing) {
            val rem = (end - System.currentTimeMillis()).coerceAtLeast(0L)
            timeLeftMs = rem
            if (rem == 0L) {
                playing = false
                if (score > latestBestScore) onNewBest(score)
                break
            }
            val current = BLITZ_CHALLENGES[challengeIdx % BLITZ_CHALLENGES.size]
            val valNow = latestMetrics?.let { current.matcher(it.arkit52) } ?: 0f
            if (valNow >= current.threshold) {
                holdFrames++
                if (holdFrames >= 2) {
                    score += 100 * streak
                    streak = (streak + 1).coerceAtMost(5)
                    challengeIdx = (challengeIdx + 1) % BLITZ_CHALLENGES.size
                    holdFrames = 0
                    view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                }
            } else {
                holdFrames = 0
            }
            delay(50L)
        }
    }

    Column(
        modifier = modifier.clip(RoundedCornerShape(14.dp)).background(colors.chassis)
            .border(1.dp, colors.hairline, RoundedCornerShape(14.dp)).padding(20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.SpaceBetween,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.Top,
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("${(timeLeftMs / 1000.0).let { "%.1f".format(it) }}s", color = colors.signal, fontSize = 24.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
                Text("Score $score · ×$streak", color = colors.inkPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, fontFamily = FontFamily.Monospace)
                Text("Best: $bestScore", color = colors.live, fontSize = 12.sp, fontFamily = FontFamily.Monospace)
            }
            LiveFaceTrackerPip(
                hasCameraPerm = hasCameraPerm,
                onMetrics = onLiveFace,
            )
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(challenge.title, color = colors.inkPrimary, fontSize = 30.sp, fontWeight = FontWeight.Bold)
            Text(challenge.cue, color = colors.inkSecondary, fontSize = 13.5.sp)
            Box(modifier = Modifier.fillMaxWidth().height(12.dp).clip(RoundedCornerShape(99.dp)).background(colors.well)) {
                Box(
                    modifier = Modifier.fillMaxWidth((liveMatch / challenge.threshold).coerceIn(0f, 1f)).height(12.dp)
                        .background(if (liveMatch >= challenge.threshold) colors.live else colors.signal),
                )
            }
        }
        Column(verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            Button(
                onClick = {
                    if (!playing) { score = 0; streak = 1; timeLeftMs = 15_000L; challengeIdx = Random.nextInt(BLITZ_CHALLENGES.size); playing = true }
                    else { score += 100 * streak; challengeIdx = (challengeIdx + 1) % BLITZ_CHALLENGES.size }
                },
                modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text(if (playing) "Next pose (manual)" else "Start 15s blitz", fontWeight = FontWeight.SemiBold)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (score > 0 && !playing) {
                    OutlinedButton(onClick = { onShare(score) }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(10.dp)) {
                        Text("Share score", color = colors.inkPrimary)
                    }
                }
                if (!hasCameraPerm) {
                    OutlinedButton(onClick = onGoScan, modifier = Modifier.weight(1f), shape = RoundedCornerShape(10.dp)) {
                        Text("Allow camera", color = colors.inkPrimary)
                    }
                }
            }
        }
    }
}

/**
 * Trend 4: "Beat-Drop Head Bob" — live microphone RMS visualizer driving your real 3D face
 * (zero audio saved to disk).
 */
@SuppressLint("MissingPermission")
@Composable
private fun BeatDropVisualizer(
    modifier: Modifier = Modifier,
    cloud: ScanCloudData?,
    scanName: String?,
    hasAudioPerm: Boolean,
) {
    val colors = LocalCaliperColors.current
    var active by remember { mutableStateOf(false) }
    var energy by remember { mutableFloatStateOf(0f) }
    var phase by remember { mutableFloatStateOf(0f) }

    DisposableEffect(active, hasAudioPerm) {
        if (!active || !hasAudioPerm) return@DisposableEffect onDispose {}
        val sr = 16_000
        val minBuf = AudioRecord.getMinBufferSize(sr, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT).coerceAtLeast(2048)
        val rec = runCatching {
            AudioRecord(MediaRecorder.AudioSource.MIC, sr, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, minBuf)
        }.getOrNull() ?: return@DisposableEffect onDispose {}
        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            rec.release()
            return@DisposableEffect onDispose {}
        }
        val keep = AtomicBoolean(true)
        rec.startRecording()
        val worker = thread(name = "parame-beat") {
            val buf = ShortArray(512)
            while (keep.get()) {
                val n = rec.read(buf, 0, buf.size)
                if (n > 0) {
                    var sum = 0.0
                    for (i in 0 until n) { val f = buf[i] / 32768.0; sum += f * f }
                    val rms = sqrt(sum / n).toFloat().coerceIn(0f, 1f)
                    energy = (energy * 0.65f + (rms * 3.8f).coerceIn(0f, 1f) * 0.35f)
                }
            }
            runCatching { rec.stop(); rec.release() }
        }
        onDispose { keep.set(false); runCatching { worker.join(400) } }
    }

    LaunchedEffect(Unit) {
        while (true) {
            withFrameNanos { phase += 0.045f }
        }
    }

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(
            modifier = Modifier.fillMaxWidth().weight(1f).clip(RoundedCornerShape(14.dp))
                .background(colors.chassis).border(1.dp, colors.hairline, RoundedCornerShape(14.dp)),
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val cx = size.width * 0.5f
                val cy = size.height * 0.5f
                val pulse = 1f + energy * 0.42f
                val baseR = kotlin.math.min(size.width, size.height) * 0.24f

                for (k in 0..2) {
                    val rr = baseR * (1.0f + k * 0.28f + energy * 0.55f)
                    drawCircle(
                        color = colors.signal.copy(alpha = (0.55f - k * 0.14f) * (0.25f + energy)),
                        radius = rr,
                        center = Offset(cx, cy),
                        style = Stroke(width = 3f + energy * 8f),
                    )
                }
                if (cloud != null && cloud.positions.size >= 3) {
                    val total = cloud.positions.size / 3
                    val stride = (total / 1400).coerceAtLeast(1)
                    var mx = 0f; var my = 0f; var maxR = 0.05f
                    var i = 0
                    while (i < total) { mx += cloud.positions[i * 3]; my += cloud.positions[i * 3 + 1]; i += stride }
                    val n = (total / stride).coerceAtLeast(1)
                    mx /= n; my /= n
                    i = 0
                    while (i < total) {
                        val r = sqrt((cloud.positions[i * 3] - mx).let { it * it } + (cloud.positions[i * 3 + 1] - my).let { it * it })
                        if (r > maxR) maxR = r; i += stride
                    }
                    val s = baseR * 1.45f * pulse / maxR
                    val bobY = -energy * 36f
                    val swayX = sin(phase) * energy * 18f
                    i = 0
                    while (i < total) {
                        val r = cloud.colors[i * 3].toInt() and 0xFF
                        val g = cloud.colors[i * 3 + 1].toInt() and 0xFF
                        val b = cloud.colors[i * 3 + 2].toInt() and 0xFF
                        drawCircle(
                            color = Color(r, g, b, 225),
                            radius = 4.2f + energy * 2.5f,
                            center = Offset(cx + swayX + (cloud.positions[i * 3] - mx) * s, cy + bobY - (cloud.positions[i * 3 + 1] - my) * s),
                        )
                        i += stride
                    }
                } else {
                    drawCircle(color = colors.oxide, radius = baseR * 0.7f * pulse, center = Offset(cx, cy))
                }
            }
            Text(
                text = scanName ?: "Play music or clap near mic",
                color = colors.inkSecondary,
                fontSize = 11.5.sp,
                modifier = Modifier.align(Alignment.BottomStart).padding(12.dp),
            )
        }
        Button(
            onClick = { active = !active },
            enabled = hasAudioPerm,
            modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
            shape = RoundedCornerShape(12.dp),
            colors = ButtonDefaults.buttonColors(containerColor = if (active) colors.well else colors.signal, contentColor = if (active) colors.inkPrimary else colors.signalInk),
        ) {
            Text(if (active) "Stop Beat-Drop" else if (hasAudioPerm) "Start Beat-Drop mic" else "Grant Mic permission", fontWeight = FontWeight.SemiBold)
        }
    }
}
