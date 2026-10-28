package app.parame.capture.buddy

import android.annotation.SuppressLint
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.view.HapticFeedbackConstants
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import app.parame.capture.sync.ParameSyncClient
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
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

/**
 * Talking-Tom-style interactive 3D Twin companion starring your REAL captured face.
 * 100% offline-capable: tactile spring reactions, props, ear-cup voice mimic with PCM FX DSP,
 * live lip-sync envelope, daily streaks, badges, and witty companion chat.
 */
@Composable
fun TalkingBuddyScreen(
    scan: SavedScanSummary?,
    cloud: ScanCloudData?,
    hasAudioPerm: Boolean,
    syncClient: ParameSyncClient? = null,
    onGoScan: () -> Unit,
) {
    val context = LocalContext.current
    val view = LocalView.current
    val scope = rememberCoroutineScope()
    val colors = LocalCaliperColors.current
    val store = remember { BuddyStore(context) }
    var useCloudBrain by remember { mutableStateOf(false) }
    var chatBusy by remember { mutableStateOf(false) }

    var stats by remember { mutableStateOf(store.checkInAndLoad()) }
    var reaction by remember { mutableStateOf(BuddyReaction.IDLE) }
    var activeProp by remember { mutableStateOf(BuddyProp.NONE) }
    var fxPreset by remember { mutableStateOf(VoiceFxPreset.HELIUM) }
    var bubbleText by remember { mutableStateOf(BuddyReaction.IDLE.quip) }

    // Tactile spring state
    var squashX by remember { mutableFloatStateOf(1f) }
    var squashY by remember { mutableFloatStateOf(1f) }
    var velX by remember { mutableFloatStateOf(0f) }
    var velY by remember { mutableFloatStateOf(0f) }
    var headTilt by remember { mutableFloatStateOf(0f) }
    var mouthOpen by remember { mutableFloatStateOf(0.08f) }
    var blushAlpha by remember { mutableFloatStateOf(0f) }
    var particleBurst by remember { mutableIntStateOf(0) }
    var animClock by remember { mutableFloatStateOf(0f) }

    // Voice mimic recorder state
    var listening by remember { mutableStateOf(false) }
    var mimicking by remember { mutableStateOf(false) }
    val recFlag = remember { AtomicBoolean(false) }
    var lastTake by remember { mutableStateOf<ShortArray?>(null) }

    // Offline mini companion chat state
    var chatInput by remember { mutableStateOf("") }

    fun triggerReaction(next: BuddyReaction, customLine: String? = null, burst: Boolean = false) {
        reaction = next
        bubbleText = customLine ?: next.quip
        stats = store.recordInteraction()
        if (burst) particleBurst++
        when (next) {
            BuddyReaction.BLUSH -> { squashX = 1.12f; squashY = 0.90f; blushAlpha = 0.85f }
            BuddyReaction.DIZZY -> { squashX = 0.92f; squashY = 1.10f; velX = 1.8f }
            BuddyReaction.HAPPY -> { squashX = 1.06f; squashY = 1.06f; mouthOpen = 0.45f }
            BuddyReaction.GRUMPY -> { squashX = 1.15f; squashY = 0.86f; headTilt = -0.25f }
            BuddyReaction.SNEEZE -> { squashX = 0.84f; squashY = 1.22f; mouthOpen = 0.72f }
            BuddyReaction.HYPER -> { velY = 2.4f; mouthOpen = 0.35f }
            BuddyReaction.PARTY -> { particleBurst++; mouthOpen = 0.55f }
            else -> { squashX = 1.08f; squashY = 0.94f }
        }
        view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
    }

    // Shake phone -> shatter/reform reaction
    DisposableEffect(Unit) {
        val sm = context.getSystemService(SensorManager::class.java)
        val accel = sm?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        val listener = object : SensorEventListener {
            private var lastShake = 0L
            override fun onSensorChanged(e: SensorEvent) {
                val mag = sqrt(e.values[0] * e.values[0] + e.values[1] * e.values[1] + e.values[2] * e.values[2])
                val now = System.currentTimeMillis()
                if (mag > 19.5f && now - lastShake > 1000L) {
                    lastShake = now
                    triggerReaction(BuddyReaction.SHATTER, burst = true)
                }
            }
            override fun onAccuracyChanged(s: Sensor?, a: Int) = Unit
        }
        accel?.let { sm.registerListener(listener, it, SensorManager.SENSOR_DELAY_UI) }
        onDispose { sm?.unregisterListener(listener) }
    }

    // 60 Hz spring & breathing loop
    LaunchedEffect(activeProp, reaction, mimicking) {
        var lastNs = 0L
        while (true) {
            withFrameNanos { ns ->
                val dt = if (lastNs == 0L) 0.016f else ((ns - lastNs) / 1_000_000_000f).coerceIn(0f, 0.04f)
                lastNs = ns
                animClock += dt
                val stiffness = 110f
                val damping = 10f
                velX += ((1f - squashX) * stiffness - velX * damping) * dt
                velY += ((1f - squashY) * stiffness - velY * damping) * dt
                squashX = (squashX + velX * dt).coerceIn(0.76f, 1.28f)
                squashY = (squashY + velY * dt).coerceIn(0.76f, 1.28f)
                headTilt *= 0.94f
                blushAlpha = (blushAlpha - dt * 0.45f).coerceAtLeast(0f)
                if (!mimicking) {
                    val targetMouth = when (activeProp) {
                        BuddyProp.SLEEP -> 0.14f + 0.06f * sin(animClock * 1.5f)
                        BuddyProp.DANCE -> 0.25f + 0.20f * kotlin.math.abs(sin(animClock * 7.2f))
                        else -> 0.06f + 0.02f * sin(animClock * 2.2f)
                    }
                    mouthOpen += (targetMouth - mouthOpen) * 0.14f
                }
            }
        }
    }

    fun playMimicWithFx(raw: ShortArray) {
        val sr = 24_000
        val processed = VoiceFxProcessor.process(raw, sr, fxPreset)
        if (processed.isEmpty()) return
        val env = VoiceFxProcessor.computeLipEnvelope(processed, sr, fps = 30)
        mimicking = true
        bubbleText = "Repeating in ${fxPreset.label} mode!"
        thread(name = "buddy-mimic-play") {
            runCatching {
                val track = AudioTrack.Builder()
                    .setAudioAttributes(
                        AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                            .build()
                    )
                    .setAudioFormat(
                        AudioFormat.Builder()
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .setSampleRate(sr)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .build()
                    )
                    .setBufferSizeInBytes((processed.size * 2).coerceAtLeast(4096))
                    .setTransferMode(AudioTrack.MODE_STATIC)
                    .build()
                track.write(processed, 0, processed.size)
                track.play()
                val totalMs = ((processed.size.toFloat() / sr) * 1000f).toLong().coerceAtLeast(250L)
                val startMs = System.currentTimeMillis()
                while (true) {
                    val elapsed = System.currentTimeMillis() - startMs
                    if (elapsed >= totalMs) break
                    val idx = ((elapsed / 1000f) * 30f).toInt().coerceIn(0, (env.size - 1).coerceAtLeast(0))
                    mouthOpen = if (env.isNotEmpty()) env[idx] else 0.15f
                    Thread.sleep(33L)
                }
                track.stop()
                track.release()
            }
            mouthOpen = 0.06f
            mimicking = false
        }
    }

    @SuppressLint("MissingPermission")
    fun toggleVoiceMimic() {
        if (!hasAudioPerm) {
            bubbleText = "Grant microphone permission to hear me mimic you!"
            return
        }
        if (listening) {
            recFlag.set(false)
            listening = false
            return
        }
        val sr = 24_000
        listening = true
        recFlag.set(true)
        bubbleText = "Listening… speak a phrase (auto-stops in 4s)!"
        thread(name = "buddy-mimic-rec") {
            val minBuf = AudioRecord.getMinBufferSize(sr, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT).coerceAtLeast(4096)
            val rec = runCatching {
                AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, sr, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, minBuf * 2)
            }.getOrNull()
            if (rec == null || rec.state != AudioRecord.STATE_INITIALIZED) {
                listening = false
                bubbleText = "Mic unavailable on this device."
                return@thread
            }
            val collected = ArrayList<Short>(sr * 4)
            val buf = ShortArray(1024)
            val started = System.currentTimeMillis()
            rec.startRecording()
            while (recFlag.get() && System.currentTimeMillis() - started < 4000L && collected.size < sr * 4) {
                val n = rec.read(buf, 0, buf.size)
                if (n > 0) {
                    for (i in 0 until n) collected.add(buf[i])
                }
            }
            runCatching { rec.stop() }
            runCatching { rec.release() }
            recFlag.set(false)
            listening = false
            if (collected.size > sr / 4) {
                val arr = collected.toShortArray()
                lastTake = arr
                playMimicWithFx(arr)
            } else {
                bubbleText = "Too short—hold and speak a full sentence!"
            }
        }
    }

    // Build point-cloud bust preview from real captured scan (or clean geometric stand-in)
    val points = remember(cloud) {
        val count = cloud?.let { (it.positions.size / 3).coerceAtMost(900) } ?: 420
        val xs = FloatArray(count)
        val ys = FloatArray(count)
        val cols = IntArray(count)
        if (cloud != null && cloud.positions.isNotEmpty()) {
            val total = cloud.positions.size / 3
            val stride = (total / count).coerceAtLeast(1)
            var mx = 0f; var my = 0f; var maxR = 0.05f
            for (i in 0 until total) { mx += cloud.positions[i * 3]; my += cloud.positions[i * 3 + 1] }
            mx /= total; my /= total
            for (i in 0 until total) {
                val r = sqrt((cloud.positions[i * 3] - mx).let { it * it } + (cloud.positions[i * 3 + 1] - my).let { it * it })
                if (r > maxR) maxR = r
            }
            for (k in 0 until count) {
                val idx = (k * stride).coerceAtMost(total - 1)
                xs[k] = (cloud.positions[idx * 3] - mx) / maxR
                ys[k] = -(cloud.positions[idx * 3 + 1] - my) / maxR
                val r = cloud.colors[idx * 3].toInt() and 0xFF
                val g = cloud.colors[idx * 3 + 1].toInt() and 0xFF
                val b = cloud.colors[idx * 3 + 2].toInt() and 0xFF
                cols[k] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        } else {
            val golden = Math.PI * (3.0 - sqrt(5.0))
            for (k in 0 until count) {
                val yy = 1f - (k.toFloat() / count) * 2f
                val rad = sqrt((1f - yy * yy).coerceAtLeast(0f))
                val th = (golden * k).toFloat()
                xs[k] = cos(th) * rad * 0.65f
                ys[k] = -yy * 0.80f
                cols[k] = if (yy > 0.35f) 0xFF332D29.toInt() else 0xFFD4A080.toInt()
            }
        }
        Triple(xs, ys, cols)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Header + Streak badge
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column {
                Text("Talking Buddy", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                Text(
                    scan?.name ?: "Offline Twin Companion · Zero Server Needed",
                    color = colors.inkSecondary,
                    fontSize = 12.sp,
                )
            }
            Box(
                modifier = Modifier
                    .clip(RoundedCornerShape(999.dp))
                    .background(colors.signalWash)
                    .border(1.dp, colors.signal, RoundedCornerShape(999.dp))
                    .padding(horizontal = 10.dp, vertical = 5.dp),
            ) {
                Text(
                    "${stats.streakDays}d streak · ${stats.unlockedBadges.size} badges",
                    fontFamily = FontFamily.Monospace,
                    fontSize = 10.sp,
                    color = colors.signal,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        }

        // Speech bubble
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(12.dp))
                .background(colors.chassis)
                .border(1.dp, if (listening || mimicking) colors.signal else colors.hairline, RoundedCornerShape(12.dp))
                .padding(12.dp),
        ) {
            Text(bubbleText, color = colors.inkPrimary, fontSize = 13.sp, lineHeight = 18.sp)
        }

        // Interactive tactile 3D buddy stage
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(275.dp)
                .clip(RoundedCornerShape(16.dp))
                .background(colors.well)
                .border(1.dp, colors.strong, RoundedCornerShape(16.dp))
                .pointerInput(Unit) {
                    detectTapGestures { offset ->
                        val nx = offset.x / size.width.toFloat()
                        val ny = offset.y / size.height.toFloat()
                        when {
                            ny < 0.28f -> triggerReaction(BuddyReaction.HAPPY)
                            ny < 0.44f && nx in 0.3f..0.7f -> triggerReaction(BuddyReaction.DIZZY)
                            nx < 0.18f || nx > 0.82f -> triggerReaction(BuddyReaction.GRUMPY)
                            else -> triggerReaction(BuddyReaction.BLUSH, burst = true)
                        }
                    }
                },
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val cx = size.width * 0.5f
                val bob = when (activeProp) {
                    BuddyProp.DANCE -> sin(animClock * 9f) * 14f
                    BuddyProp.COFFEE -> sin(animClock * 22f) * 5f
                    BuddyProp.SLEEP -> sin(animClock * 1.4f) * 4f
                    else -> sin(animClock * 2.2f) * 5f
                }
                val cy = size.height * 0.52f + bob
                val rad = size.minDimension * 0.35f

                // Ear-cup listening glow
                if (listening) {
                    drawCircle(
                        color = colors.signal.copy(alpha = 0.28f + 0.18f * sin(animClock * 8f)),
                        radius = rad * 1.28f,
                        center = Offset(cx, cy),
                    )
                }

                // Soft glowing holographic backdrop behind real captured scan splats
                drawCircle(
                    color = colors.oxide.copy(alpha = if (activeProp == BuddyProp.DANCE) 0.22f else 0.12f),
                    radius = rad * 1.15f,
                    center = Offset(cx, cy),
                )

                // Real captured scan splats with spring squash/stretch & depth fade
                val (xs, ys, cols) = points
                val dotSize = 5.8f
                for (i in xs.indices) {
                    val jitter = if (reaction == BuddyReaction.SHATTER) sin(animClock * 12f + i) * 26f else 0f
                    val px = cx + (xs[i] * rad * squashX) + jitter + headTilt * ys[i] * 28f
                    val py = cy + (ys[i] * rad * squashY) + jitter * 0.5f
                    drawCircle(Color(cols[i]).copy(alpha = 0.88f), radius = dotSize, center = Offset(px, py))
                }

                // Expressive blinking eyes & reactive brows overlay (zero uncanny stare)
                val blinkPhase = (animClock % 3.6f)
                val eyeOpen = when {
                    activeProp == BuddyProp.SLEEP -> 0.12f
                    blinkPhase > 3.44f -> 0.12f
                    reaction == BuddyReaction.HAPPY -> 0.55f
                    else -> 1f
                }
                val eyeY = cy - rad * 0.14f
                val eyeH = (rad * 0.11f * eyeOpen).coerceAtLeast(3f)
                if (activeProp != BuddyProp.SUNGLASSES) {
                    drawRoundRect(colors.voidBg.copy(alpha = 0.72f), Offset(cx - rad * 0.34f, eyeY - eyeH * 0.5f), Size(rad * 0.18f, eyeH), CornerRadius(8f, 8f))
                    drawRoundRect(colors.voidBg.copy(alpha = 0.72f), Offset(cx + rad * 0.16f, eyeY - eyeH * 0.5f), Size(rad * 0.18f, eyeH), CornerRadius(8f, 8f))
                    val browLift = if (reaction == BuddyReaction.HYPER || reaction == BuddyReaction.SNEEZE) -10f else if (reaction == BuddyReaction.GRUMPY) 7f else 0f
                    drawLine(colors.inkPrimary.copy(alpha = 0.5f), Offset(cx - rad * 0.38f, eyeY - rad * 0.16f + browLift), Offset(cx - rad * 0.14f, eyeY - rad * 0.16f - browLift * 0.4f), strokeWidth = 4f)
                    drawLine(colors.inkPrimary.copy(alpha = 0.5f), Offset(cx + rad * 0.14f, eyeY - rad * 0.16f - browLift * 0.4f), Offset(cx + rad * 0.38f, eyeY - rad * 0.16f + browLift), strokeWidth = 4f)
                }

                // Blush overlay
                if (blushAlpha > 0.02f) {
                    drawCircle(Color(0xFFFF6B8B).copy(alpha = blushAlpha * 0.45f), rad * 0.18f, Offset(cx - rad * 0.36f, cy + rad * 0.08f))
                    drawCircle(Color(0xFFFF6B8B).copy(alpha = blushAlpha * 0.45f), rad * 0.18f, Offset(cx + rad * 0.36f, cy + rad * 0.08f))
                }

                // Live lip-sync mouth indicator
                val mH = (rad * 0.22f * mouthOpen).coerceAtLeast(3f)
                drawRoundRect(
                    color = colors.voidBg.copy(alpha = 0.85f),
                    topLeft = Offset(cx - rad * 0.18f, cy + rad * 0.32f - mH * 0.5f),
                    size = Size(rad * 0.36f, mH),
                    cornerRadius = CornerRadius(12f, 12f),
                )

                // Interactive props
                if (activeProp == BuddyProp.SUNGLASSES) {
                    drawRoundRect(Color(0xFF101010), Offset(cx - rad * 0.52f, cy - rad * 0.22f), Size(rad * 0.42f, rad * 0.22f), CornerRadius(8f, 8f))
                    drawRoundRect(Color(0xFF101010), Offset(cx + rad * 0.10f, cy - rad * 0.22f), Size(rad * 0.42f, rad * 0.22f), CornerRadius(8f, 8f))
                    drawLine(colors.signal, Offset(cx - rad * 0.10f, cy - rad * 0.13f), Offset(cx + rad * 0.10f, cy - rad * 0.13f), strokeWidth = 5f)
                }
                if (activeProp == BuddyProp.PARTY_HAT) {
                    drawLine(colors.signal, Offset(cx - rad * 0.28f, cy - rad * 0.78f), Offset(cx, cy - rad * 1.25f), strokeWidth = 7f)
                    drawLine(colors.warn, Offset(cx + rad * 0.28f, cy - rad * 0.78f), Offset(cx, cy - rad * 1.25f), strokeWidth = 7f)
                    drawCircle(colors.live, radius = 9f, center = Offset(cx, cy - rad * 1.26f))
                }
                if (particleBurst > 0) {
                    for (p in 0 until 12) {
                        val ang = (p / 12f) * 6.283f + animClock * 1.2f
                        val dist = rad * (0.95f + 0.18f * sin(animClock * 5f + p))
                        drawCircle(
                            color = if (p % 2 == 0) colors.signal else colors.warn,
                            radius = 5f,
                            center = Offset(cx + cos(ang) * dist, cy + sin(ang) * dist),
                        )
                    }
                }
            }

            if (cloud == null) {
                OutlinedButton(
                    onClick = onGoScan,
                    modifier = Modifier.align(Alignment.BottomEnd).padding(10.dp),
                ) {
                    Text("Scan My Face", fontSize = 11.sp)
                }
            } else {
                Text(
                    "Tap head · forehead · cheeks · ears",
                    color = colors.inkMuted,
                    fontSize = 10.sp,
                    fontFamily = FontFamily.Monospace,
                    modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = 8.dp),
                )
            }
        }

        // Voice FX Mimic selector
        Row(
            modifier = Modifier.horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            VoiceFxPreset.entries.forEach { preset ->
                val active = preset == fxPreset
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(if (active) colors.signal else colors.chassis)
                        .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                        .clickable { fxPreset = preset }
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                ) {
                    Text(
                        preset.label,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = if (active) colors.signalInk else colors.inkSecondary,
                    )
                }
            }
        }

        // Mic mimic + Replay controls
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(
                onClick = { toggleVoiceMimic() },
                modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = if (listening) colors.error else colors.signal,
                    contentColor = colors.signalInk,
                ),
            ) {
                Text(if (listening) "Stop Listening" else "Talk & Mimic (${fxPreset.label})", fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            }
            OutlinedButton(
                onClick = { lastTake?.let { playMimicWithFx(it) } },
                enabled = lastTake != null && !listening && !mimicking,
                modifier = Modifier.heightIn(min = 48.dp),
            ) {
                Text("Replay", fontSize = 12.sp)
            }
        }

        // Props dock
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            BuddyProp.entries.forEach { prop ->
                val active = prop == activeProp
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .heightIn(min = 42.dp)
                        .clip(RoundedCornerShape(8.dp))
                        .background(if (active) colors.raised else colors.chassis)
                        .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                        .clickable {
                            activeProp = prop
                            when (prop) {
                                BuddyProp.COFFEE -> triggerReaction(BuddyReaction.HYPER)
                                BuddyProp.SUNGLASSES -> triggerReaction(BuddyReaction.COOL)
                                BuddyProp.PARTY_HAT -> triggerReaction(BuddyReaction.PARTY, burst = true)
                                BuddyProp.SLEEP -> triggerReaction(BuddyReaction.SLEEPY)
                                BuddyProp.DANCE -> triggerReaction(BuddyReaction.DANCING)
                                BuddyProp.NONE -> triggerReaction(BuddyReaction.IDLE)
                            }
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        prop.tag,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 10.sp,
                        fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                        color = if (active) colors.signal else colors.inkSecondary,
                    )
                }
            }
        }

        // Companion chat mode pill + input (offline by default; optional Cloud Memory Brain when paired)
        if (syncClient?.isPaired == true) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(if (!useCloudBrain) colors.raised else colors.chassis)
                        .border(1.dp, if (!useCloudBrain) colors.signal else colors.hairline, RoundedCornerShape(999.dp))
                        .clickable { useCloudBrain = false }
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                ) {
                    Text("Offline Buddy", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = if (!useCloudBrain) colors.signal else colors.inkSecondary)
                }
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(if (useCloudBrain) colors.raised else colors.chassis)
                        .border(1.dp, if (useCloudBrain) colors.live else colors.hairline, RoundedCornerShape(999.dp))
                        .clickable { useCloudBrain = true }
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                ) {
                    Text("Cloud Memory (@${syncClient.pairedHandle})", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = if (useCloudBrain) colors.live else colors.inkSecondary)
                }
            }
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = chatInput,
                onValueChange = { chatInput = it },
                placeholder = { Text(if (useCloudBrain) "Ask your cloud twin…" else "Ask your twin anything (offline)…", fontSize = 12.sp) },
                singleLine = true,
                modifier = Modifier.weight(1f),
            )
            Button(
                enabled = !chatBusy && chatInput.isNotBlank(),
                onClick = {
                    val prompt = chatInput.trim()
                    if (prompt.isEmpty()) return@Button
                    chatInput = ""
                    val pairedClient = syncClient
                    if (useCloudBrain && pairedClient != null && pairedClient.isPaired) {
                        chatBusy = true
                        bubbleText = "Thinking with your Memory Vault…"
                        scope.launch {
                            val res = withContext(Dispatchers.IO) { runCatching { pairedClient.chatWithTwin(prompt) } }
                            chatBusy = false
                            res.onSuccess { (reply, mood) ->
                                val nextRx = when (mood.lowercase()) {
                                    "happy", "enthusiastic" -> BuddyReaction.HAPPY
                                    "warm" -> BuddyReaction.BLUSH
                                    else -> BuddyReaction.COOL
                                }
                                triggerReaction(nextRx, customLine = reply)
                            }.onFailure {
                                triggerReaction(BuddyReaction.HAPPY, customLine = "${BuddyProgression.replyOffline(prompt)} (offline fallback)")
                            }
                        }
                    } else {
                        triggerReaction(BuddyReaction.HAPPY, customLine = BuddyProgression.replyOffline(prompt))
                    }
                },
                colors = ButtonDefaults.buttonColors(containerColor = colors.raised, contentColor = colors.inkPrimary),
            ) {
                Text(if (chatBusy) "…" else "Send", fontSize = 12.sp)
            }
        }
    }
}
