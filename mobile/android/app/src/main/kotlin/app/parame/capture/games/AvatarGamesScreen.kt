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
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.rememberScrollState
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
import app.parame.capture.buddy.BuddyProgression
import app.parame.capture.buddy.BuddyStore
import app.parame.capture.buddy.TalkingBuddyScreen
import app.parame.capture.capture.LiveFaceMetrics
import app.parame.capture.capture.LiveFaceTrackerPip
import app.parame.capture.capture.SavedScanSummary
import app.parame.capture.capture.ScanCloudData
import app.parame.capture.sync.ParameSyncClient
import app.parame.capture.ui.theme.LocalCaliperColors
import kotlinx.coroutines.delay
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

private enum class PlayMode(val label: String) {
    BUDDY("Buddy"),
    BROW_HOP("Brow-Hop"),
    NO_LAUGH("No Laugh"),
    SPLAT_POP("Splat Pop"),
    AR_DESK("AR Desk"),
    SMASH("Smash"),
    BLINK("No Blink"),
    BLITZ("Expr Blitz"),
    BEAT("Beat"),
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
    syncClient: ParameSyncClient? = null,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    onEnsureCameraHost: () -> Unit,
) {
    val context = LocalContext.current
    val colors = LocalCaliperColors.current
    val prefs = remember { context.getSharedPreferences("parame_games", Context.MODE_PRIVATE) }
    val buddyStore = remember { BuddyStore(context) }
    var mode by remember { mutableStateOf(PlayMode.BUDDY) }

    Column(
        modifier = Modifier.fillMaxSize().padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Column {
            Text("Play & Buddy", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
            Text("Offline Talking Buddy, face-controlled arcade games & viral FX.", color = colors.inkSecondary, fontSize = 12.5.sp)
        }

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
                .clip(RoundedCornerShape(10.dp))
                .background(colors.chassis)
                .border(1.dp, colors.hairline, RoundedCornerShape(10.dp))
                .padding(3.dp),
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            PlayMode.entries.forEach { m ->
                val active = m == mode
                Box(
                    modifier = Modifier
                        .heightIn(min = 40.dp)
                        .clip(RoundedCornerShape(7.dp))
                        .background(if (active) colors.signal else Color.Transparent)
                        .clickable { mode = m }
                        .padding(horizontal = 12.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        m.label,
                        fontSize = 11.sp,
                        fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                        color = if (active) colors.signalInk else colors.inkSecondary,
                    )
                }
            }
        }

        val gameMod = Modifier.weight(1f).fillMaxWidth()
        when (mode) {
            PlayMode.BUDDY -> TalkingBuddyScreen(
                scan = scan,
                cloud = cloud,
                hasAudioPerm = hasAudioPerm,
                syncClient = syncClient,
                onGoScan = onEnsureCameraHost,
            )
            PlayMode.BROW_HOP -> BrowHopGame(
                modifier = gameMod,
                cloud = cloud,
                liveMetrics = liveMetrics,
                hasCameraPerm = hasCameraPerm,
                onLiveFace = onLiveFace,
                bestScore = buddyStore.load().bestBrowHop,
                onNewBest = { buddyStore.recordBrowHop(it) },
                onShare = { sc -> shareScore(context, "ParaMe Brow-Hop", "I cleared $sc gates in Brow-Hop on ParaMe Capture!") },
            )
            PlayMode.NO_LAUGH -> TryNotToLaughGame(
                modifier = gameMod,
                liveMetrics = liveMetrics,
                hasCameraPerm = hasCameraPerm,
                onLiveFace = onLiveFace,
                bestMs = buddyStore.load().bestNoLaughMs,
                onNewBest = { buddyStore.recordNoLaughMs(it) },
                onShare = { ms -> shareScore(context, "ParaMe Try Not To Laugh", "I kept a poker face for ${"%.1f".format(ms / 1000.0)}s!") },
            )
            PlayMode.SPLAT_POP -> MouthCatchSplatPopGame(
                modifier = gameMod,
                liveMetrics = liveMetrics,
                hasCameraPerm = hasCameraPerm,
                onLiveFace = onLiveFace,
                bestScore = buddyStore.load().bestSplatPop,
                onNewBest = { buddyStore.recordSplatPop(it) },
            )
            PlayMode.AR_DESK -> ArDeskBuddyMode(
                modifier = gameMod,
                cloud = cloud,
                scanName = scan?.name,
            )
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

/**
 * Game 5: Brow-Hop / Blink-Dash endless arcade runner.
 * Raise your eyebrows, blink, OR tap anywhere to hop over neon gates!
 */
@Composable
private fun BrowHopGame(
    modifier: Modifier = Modifier,
    cloud: ScanCloudData?,
    liveMetrics: LiveFaceMetrics?,
    hasCameraPerm: Boolean,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    bestScore: Int,
    onNewBest: (Int) -> Unit,
    onShare: (Int) -> Unit,
) {
    val colors = LocalCaliperColors.current
    val latest by rememberUpdatedState(liveMetrics)
    var running by remember { mutableStateOf(false) }
    var score by remember { mutableIntStateOf(0) }
    var localBest by remember { mutableIntStateOf(bestScore) }
    var playerY by remember { mutableFloatStateOf(0.55f) }
    var velY by remember { mutableFloatStateOf(0f) }
    var wallX by remember { mutableFloatStateOf(1.1f) }
    var gapY by remember { mutableFloatStateOf(0.45f) }
    var status by remember { mutableStateOf("Raise brows, blink, or tap to jump!") }
    val miniAvatar = remember(cloud) {
        if (cloud == null || cloud.positions.isEmpty()) return@remember null
        val total = cloud.positions.size / 3
        val take = total.coerceAtMost(140)
        val stride = (total / take).coerceAtLeast(1)
        var mx = 0f; var my = 0f; var maxR = 0.05f
        for (i in 0 until total) { mx += cloud.positions[i * 3]; my += cloud.positions[i * 3 + 1] }
        mx /= total; my /= total
        for (i in 0 until total) {
            val r = sqrt((cloud.positions[i * 3] - mx).let { it * it } + (cloud.positions[i * 3 + 1] - my).let { it * it })
            if (r > maxR) maxR = r
        }
        val xs = FloatArray(take); val ys = FloatArray(take); val cols = IntArray(take)
        for (k in 0 until take) {
            val idx = (k * stride).coerceAtMost(total - 1)
            xs[k] = (cloud.positions[idx * 3] - mx) / maxR
            ys[k] = -(cloud.positions[idx * 3 + 1] - my) / maxR
            val r = cloud.colors[idx * 3].toInt() and 0xFF
            val g = cloud.colors[idx * 3 + 1].toInt() and 0xFF
            val b = cloud.colors[idx * 3 + 2].toInt() and 0xFF
            cols[k] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
        }
        Triple(xs, ys, cols)
    }

    fun jump() {
        velY = -0.92f
    }

    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        var lastNs = 0L
        var browCooldown = 0f
        while (running) {
            withFrameNanos { ns ->
                val dt = if (lastNs == 0L) 0.016f else ((ns - lastNs) / 1_000_000_000f).coerceIn(0f, 0.04f)
                lastNs = ns
                browCooldown = (browCooldown - dt).coerceAtLeast(0f)
                val bs = latest?.arkit52
                if (bs != null && bs.size >= 10 && browCooldown <= 0f) {
                    val browUp = bs[2]
                    val blink = kotlin.math.max(bs[8], bs[9])
                    if (browUp > 0.36f || blink > 0.62f) {
                        jump()
                        browCooldown = 0.28f
                    }
                }
                velY += 2.2f * dt
                playerY = (playerY + velY * dt).coerceIn(0.06f, 0.94f)
                wallX -= 0.56f * dt
                if (wallX < -0.12f) {
                    wallX = 1.12f
                    gapY = 0.24f + Random.nextFloat() * 0.52f
                    score++
                    if (score > localBest) { localBest = score; onNewBest(score) }
                }
                val hitX = wallX in 0.16f..0.28f
                val inGap = playerY in (gapY - 0.16f)..(gapY + 0.16f)
                if (hitX && !inGap) {
                    running = false
                    status = "Bonk! Final score $score · Best $localBest"
                }
            }
        }
    }

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (hasCameraPerm && running) {
            LiveFaceTrackerPip(hasCameraPerm = hasCameraPerm, onMetrics = onLiveFace, modifier = Modifier.fillMaxWidth().height(90.dp).clip(RoundedCornerShape(10.dp)))
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text("SCORE $score", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, color = colors.signal)
            Text("BEST $localBest", fontFamily = FontFamily.Monospace, color = colors.inkSecondary)
        }
        Box(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .clip(RoundedCornerShape(14.dp))
                .background(colors.well)
                .border(1.dp, colors.strong, RoundedCornerShape(14.dp))
                .clickable { if (running) jump() },
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val wx = wallX * size.width
                val gapTop = (gapY - 0.16f) * size.height
                val gapBot = (gapY + 0.16f) * size.height
                drawRect(colors.signal, Offset(wx, 0f), Size(28f, gapTop.coerceAtLeast(0f)))
                drawRect(colors.signal, Offset(wx, gapBot), Size(28f, (size.height - gapBot).coerceAtLeast(0f)))
                val px = size.width * 0.22f
                val py = playerY * size.height
                drawCircle(colors.live.copy(alpha = 0.22f), radius = 32f, center = Offset(px, py))
                if (miniAvatar != null) {
                    val (xs, ys, cols) = miniAvatar
                    val tilt = (velY * 0.22f).coerceIn(-0.35f, 0.35f)
                    for (k in xs.indices) {
                        drawCircle(
                            Color(cols[k]),
                            radius = 2.6f,
                            center = Offset(px + xs[k] * 24f + tilt * ys[k] * 14f, py + ys[k] * 24f),
                        )
                    }
                } else {
                    drawCircle(colors.live, radius = 22f, center = Offset(px, py))
                }
            }
            Text(status, color = colors.inkSecondary, fontSize = 11.5.sp, modifier = Modifier.align(Alignment.BottomCenter).padding(10.dp))
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = {
                    score = 0; playerY = 0.5f; velY = 0f; wallX = 1.1f; running = !running
                    status = if (running) "Jump through neon gaps!" else "Paused"
                },
                modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text(if (running) "Stop Brow-Hop" else "Start Brow-Hop", fontWeight = FontWeight.SemiBold)
            }
            if (!running && localBest > 0) {
                OutlinedButton(onClick = { onShare(localBest) }, modifier = Modifier.heightIn(min = 48.dp)) {
                    Text("Share", fontSize = 12.sp)
                }
            }
        }
    }
}

/**
 * Game 6: Try Not To Laugh challenge — even a tiny smirk breaks your streak!
 */
@Composable
private fun TryNotToLaughGame(
    modifier: Modifier = Modifier,
    liveMetrics: LiveFaceMetrics?,
    hasCameraPerm: Boolean,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    bestMs: Long,
    onNewBest: (Long) -> Unit,
    onShare: (Long) -> Unit,
) {
    val colors = LocalCaliperColors.current
    val latest by rememberUpdatedState(liveMetrics)
    var running by remember { mutableStateOf(false) }
    var elapsedMs by remember { mutableLongStateOf(0L) }
    var localBest by remember { mutableLongStateOf(bestMs) }
    var jokeIdx by remember { mutableIntStateOf(0) }
    var smilePct by remember { mutableIntStateOf(0) }
    var message by remember { mutableStateOf("Keep a poker face while the jokes fly!") }

    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        val start = System.currentTimeMillis()
        var lastJokeSwitch = start
        while (running) {
            delay(40L)
            val now = System.currentTimeMillis()
            elapsedMs = now - start
            if (now - lastJokeSwitch >= 3500L) {
                lastJokeSwitch = now
                jokeIdx = (jokeIdx + 1) % BuddyProgression.TRY_NOT_TO_LAUGH_JOKES.size
            }
            val bs = latest?.arkit52
            if (bs != null && bs.size >= 45) {
                val smile = ((bs[43] + bs[44]) * 0.5f).coerceIn(0f, 1f)
                smilePct = (smile * 100).toInt()
                if (smile > 0.30f) {
                    running = false
                    if (elapsedMs > localBest) { localBest = elapsedMs; onNewBest(elapsedMs) }
                    message = "Busted! You smirked at ${"%.1f".format(elapsedMs / 1000.0)}s!"
                }
            }
        }
    }

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (hasCameraPerm && running) {
            LiveFaceTrackerPip(hasCameraPerm = hasCameraPerm, onMetrics = onLiveFace, modifier = Modifier.fillMaxWidth().height(120.dp).clip(RoundedCornerShape(10.dp)))
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text("STREAK ${"%.1f".format(elapsedMs / 1000.0)}s", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, color = colors.signal)
            Text("SMIRK $smilePct% · BEST ${"%.1f".format(localBest / 1000.0)}s", fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = colors.inkSecondary)
        }
        Box(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .clip(RoundedCornerShape(14.dp))
                .background(colors.chassis)
                .border(1.dp, if (smilePct > 20) colors.error else colors.strong, RoundedCornerShape(14.dp))
                .padding(20.dp),
            contentAlignment = Alignment.Center,
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    if (running) BuddyProgression.TRY_NOT_TO_LAUGH_JOKES[jokeIdx] else message,
                    color = colors.inkPrimary,
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold,
                )
                Text("MediaPipe tracks mouthSmileLeft/Right > 30%", fontFamily = FontFamily.Monospace, fontSize = 10.sp, color = colors.inkMuted)
                Box(modifier = Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(99.dp)).background(colors.well)) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth((smilePct / 30f).coerceIn(0f, 1f))
                            .height(8.dp)
                            .background(if (smilePct > 20) colors.error else colors.live),
                    )
                }
            }
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = {
                    elapsedMs = 0L; jokeIdx = Random.nextInt(BuddyProgression.TRY_NOT_TO_LAUGH_JOKES.size)
                    running = !running
                },
                modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text(if (running) "Give Up" else "Start No-Laugh Challenge", fontWeight = FontWeight.SemiBold)
            }
            if (!running && localBest > 0L) {
                OutlinedButton(onClick = { onShare(localBest) }, modifier = Modifier.heightIn(min = 48.dp)) {
                    Text("Share", fontSize = 12.sp)
                }
            }
        }
    }
}

/**
 * Game 7: Mouth-Catch Splat Pop — open your mouth (jawOpen) and steer left/right to catch orbs!
 */
@Composable
private fun MouthCatchSplatPopGame(
    modifier: Modifier = Modifier,
    liveMetrics: LiveFaceMetrics?,
    hasCameraPerm: Boolean,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    bestScore: Int,
    onNewBest: (Int) -> Unit,
) {
    val colors = LocalCaliperColors.current
    val latest by rememberUpdatedState(liveMetrics)
    var running by remember { mutableStateOf(false) }
    var score by remember { mutableIntStateOf(0) }
    var localBest by remember { mutableIntStateOf(bestScore) }
    var playerX by remember { mutableFloatStateOf(0.5f) }
    var mouthOpen by remember { mutableFloatStateOf(0f) }
    var orbX by remember { mutableFloatStateOf(0.5f) }
    var orbY by remember { mutableFloatStateOf(0f) }
    var isBomb by remember { mutableStateOf(false) }

    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        var lastNs = 0L
        while (running) {
            withFrameNanos { ns ->
                val dt = if (lastNs == 0L) 0.016f else ((ns - lastNs) / 1_000_000_000f).coerceIn(0f, 0.04f)
                lastNs = ns
                latest?.let { m ->
                    playerX = (0.5f + m.yawDeg / 45f).coerceIn(0.1f, 0.9f)
                    if (m.arkit52.size > 24) mouthOpen = m.arkit52[24]
                }
                orbY += 0.48f * dt
                if (orbY > 0.78f && orbY < 0.92f && kotlin.math.abs(orbX - playerX) < 0.14f) {
                    if (isBomb) {
                        if (mouthOpen > 0.35f) {
                            running = false
                        }
                    } else if (mouthOpen > 0.25f) {
                        score += 5
                        if (score > localBest) { localBest = score; onNewBest(score) }
                        orbY = 0f; orbX = 0.15f + Random.nextFloat() * 0.7f; isBomb = Random.nextFloat() < 0.28f
                    }
                }
                if (orbY > 1.05f) {
                    orbY = 0f; orbX = 0.15f + Random.nextFloat() * 0.7f; isBomb = Random.nextFloat() < 0.28f
                }
            }
        }
    }

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (hasCameraPerm && running) {
            LiveFaceTrackerPip(hasCameraPerm = hasCameraPerm, onMetrics = onLiveFace, modifier = Modifier.fillMaxWidth().height(90.dp).clip(RoundedCornerShape(10.dp)))
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text("SCORE $score", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold, color = colors.signal)
            Text("BEST $localBest", fontFamily = FontFamily.Monospace, color = colors.inkSecondary)
        }
        Box(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .clip(RoundedCornerShape(14.dp))
                .background(colors.well)
                .border(1.dp, colors.strong, RoundedCornerShape(14.dp))
                .pointerInput(Unit) {
                    detectDragGestures { change, _ ->
                        playerX = (change.position.x / size.width.toFloat()).coerceIn(0.1f, 0.9f)
                        mouthOpen = 0.65f
                    }
                },
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                drawCircle(
                    color = if (isBomb) colors.error else colors.warn,
                    radius = 22f,
                    center = Offset(orbX * size.width, orbY * size.height),
                )
                drawCircle(
                    color = if (mouthOpen > 0.25f) colors.live else colors.inkMuted,
                    radius = 24f + mouthOpen * 22f,
                    center = Offset(playerX * size.width, size.height * 0.85f),
                    style = Stroke(width = 6f),
                )
            }
            Text("Tilt head or drag · open mouth to catch gold orbs, dodge red!", color = colors.inkMuted, fontSize = 10.5.sp, modifier = Modifier.align(Alignment.BottomCenter).padding(8.dp))
        }
        Button(
            onClick = { score = 0; orbY = 0f; running = !running },
            modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
            colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
        ) {
            Text(if (running) "Stop Splat Pop" else "Start Splat Pop", fontWeight = FontWeight.SemiBold)
        }
    }
}

/**
 * Game 8: AR Mini-Me Desk Buddy — tabletop holographic twin scaled at 15 cm with gyro parallax.
 */
@Composable
private fun ArDeskBuddyMode(
    modifier: Modifier = Modifier,
    cloud: ScanCloudData?,
    scanName: String?,
) {
    val context = LocalContext.current
    val colors = LocalCaliperColors.current
    var placed by remember { mutableStateOf(false) }
    var dancing by remember { mutableStateOf(true) }
    var scaleFactor by remember { mutableFloatStateOf(1f) }
    var phase by remember { mutableFloatStateOf(0f) }
    var parallaxX by remember { mutableFloatStateOf(0f) }
    var parallaxY by remember { mutableFloatStateOf(0f) }

    val holoCloud = remember(cloud) {
        if (cloud == null || cloud.positions.isEmpty()) return@remember null
        val total = cloud.positions.size / 3
        val take = total.coerceAtMost(750)
        val stride = (total / take).coerceAtLeast(1)
        var mx = 0f; var my = 0f; var mz = 0f; var maxR = 0.05f
        for (i in 0 until total) {
            mx += cloud.positions[i * 3]; my += cloud.positions[i * 3 + 1]; mz += cloud.positions[i * 3 + 2]
        }
        mx /= total; my /= total; mz /= total
        for (i in 0 until total) {
            val dx = cloud.positions[i * 3] - mx
            val dy = cloud.positions[i * 3 + 1] - my
            val dz = cloud.positions[i * 3 + 2] - mz
            val r = sqrt(dx * dx + dy * dy + dz * dz)
            if (r > maxR) maxR = r
        }
        val xs = FloatArray(take); val ys = FloatArray(take); val zs = FloatArray(take)
        for (k in 0 until take) {
            val idx = (k * stride).coerceAtMost(total - 1)
            xs[k] = (cloud.positions[idx * 3] - mx) / maxR
            ys[k] = -(cloud.positions[idx * 3 + 1] - my) / maxR
            zs[k] = (cloud.positions[idx * 3 + 2] - mz) / maxR
        }
        Triple(xs, ys, zs)
    }

    DisposableEffect(Unit) {
        val sm = context.getSystemService(SensorManager::class.java)
        val accel = sm?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        val listener = object : SensorEventListener {
            override fun onSensorChanged(e: SensorEvent) {
                parallaxX = (-e.values[0] / 9.8f).coerceIn(-0.45f, 0.45f)
                parallaxY = ((e.values[1] - 4.5f) / 9.8f).coerceIn(-0.25f, 0.25f)
            }
            override fun onAccuracyChanged(s: Sensor?, a: Int) = Unit
        }
        accel?.let { sm.registerListener(listener, it, SensorManager.SENSOR_DELAY_UI) }
        onDispose { sm?.unregisterListener(listener) }
    }

    LaunchedEffect(dancing) {
        while (true) {
            withFrameNanos {
                if (dancing) phase += 0.055f
            }
        }
    }

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .clip(RoundedCornerShape(14.dp))
                .background(colors.well)
                .border(1.dp, if (placed) colors.live else colors.strong, RoundedCornerShape(14.dp))
                .clickable { placed = true },
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val cx = size.width * 0.5f + parallaxX * 36f
                val floorY = size.height * 0.76f + parallaxY * 18f
                // Tabletop AR placement reticle ring + holographic projection cone
                drawOval(
                    color = if (placed) colors.live.copy(alpha = 0.55f) else colors.signal.copy(alpha = 0.65f),
                    topLeft = Offset(cx - 115f * scaleFactor, floorY - 26f * scaleFactor),
                    size = Size(230f * scaleFactor, 52f * scaleFactor),
                    style = Stroke(width = 4f),
                )
                val bob = if (dancing) sin(phase * 2f) * 12f else 0f
                val holoR = 88f * scaleFactor
                val bustCy = floorY - holoR * 1.18f + bob
                val yaw = if (dancing) phase * 0.65f + parallaxX * 0.9f else parallaxX * 1.2f
                val cosY = cos(yaw); val sinY = sin(yaw)

                if (holoCloud != null) {
                    val (xs, ys, zs) = holoCloud
                    for (k in xs.indices) {
                        val rx = xs[k] * cosY - zs[k] * sinY
                        val rz = xs[k] * sinY + zs[k] * cosY
                        val depth = (2.6f / (2.6f - rz)).coerceIn(0.6f, 1.5f)
                        val px = cx + rx * holoR * depth
                        val py = bustCy + ys[k] * holoR * depth
                        val scan = 0.55f + 0.45f * sin(py * 0.16f - phase * 6f)
                        drawCircle(
                            color = (if (placed) colors.live else colors.oxide).copy(alpha = 0.72f * scan),
                            radius = 3.2f * depth,
                            center = Offset(px, py),
                        )
                    }
                } else {
                    drawCircle(
                        color = colors.oxide.copy(alpha = 0.25f),
                        radius = holoR * 1.10f,
                        center = Offset(cx, bustCy),
                    )
                    drawCircle(
                        color = colors.signal.copy(alpha = 0.75f),
                        radius = holoR * 0.85f,
                        center = Offset(cx, bustCy),
                        style = Stroke(width = 3f),
                    )
                }
            }
            Text(
                if (placed) "${scanName ?: "Mini-Me"} anchored · ${(15 * scaleFactor).toInt()} cm hologram · tilt phone" else "Tap surface reticle to place Mini-Me on your desk",
                color = colors.inkPrimary,
                fontFamily = FontFamily.Monospace,
                fontSize = 10.5.sp,
                modifier = Modifier.align(Alignment.BottomCenter).padding(12.dp),
            )
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { scaleFactor = if (scaleFactor > 1.2f) 0.75f else scaleFactor + 0.25f }, modifier = Modifier.weight(1f)) {
                Text("Size ${(15 * scaleFactor).toInt()} cm", fontSize = 12.sp)
            }
            Button(
                onClick = { dancing = !dancing },
                modifier = Modifier.weight(1f),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text(if (dancing) "Pause Dance" else "Dance!", fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            }
        }
    }
}
