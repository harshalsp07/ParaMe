package app.parame.capture.ui.screens

import android.Manifest
import android.app.ActivityManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CaptureRequest
import android.media.MediaPlayer
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.HapticFeedbackConstants
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.OptIn
import androidx.camera.camera2.interop.Camera2CameraInfo
import androidx.camera.camera2.interop.Camera2Interop
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.core.CameraSelector
import androidx.camera.core.FocusMeteringAction
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.core.SurfaceOrientedMeteringPointFactory
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import app.parame.capture.brush.BrushNative
import app.parame.capture.brush.BrushProgressCallback
import app.parame.capture.brush.VulkanGpuInfo
import app.parame.capture.capture.CaptureTab
import app.parame.capture.capture.CapturedBinFrame
import app.parame.capture.capture.EXPRESSION_MICRO_SCRIPT
import app.parame.capture.capture.FaceLandmarkAnalyzer
import app.parame.capture.capture.GaussianSplatCloud
import app.parame.capture.capture.ImuTracker
import app.parame.capture.capture.LiveFaceMetrics
import app.parame.capture.capture.LiveFaceTrackerPip
import app.parame.capture.capture.ReelExporter
import app.parame.capture.capture.SavedScanSummary
import app.parame.capture.capture.ScanBuilder
import app.parame.capture.capture.ScanCloudData
import app.parame.capture.capture.ScanMediaExporter
import app.parame.capture.capture.SceneLightPreset
import app.parame.capture.capture.computeHardwareBudget
import app.parame.capture.games.AvatarGamesScreen
import app.parame.capture.livelink.DiscoveredLiveReceiver
import app.parame.capture.livelink.LiveLinkMdnsBrowser
import app.parame.capture.livelink.LiveLinkStreamer
import app.parame.capture.nativebridge.ParameNative
import app.parame.capture.sfm.SfmNative
import app.parame.capture.sync.ParameSyncClient
import app.parame.capture.sync.QrScannerOverlay
import app.parame.capture.train.SplatTrainingService
import app.parame.capture.trust.HardwareProvenanceSigner
import app.parame.capture.trust.ProofVerificationResult
import app.parame.capture.ui.RealScanCanvas
import app.parame.capture.ui.RealSplatGlView
import app.parame.capture.ui.components.CaliperBlendshapeBar
import app.parame.capture.ui.components.CaliperExportCard
import app.parame.capture.ui.components.CaliperReticleBrackets
import app.parame.capture.ui.components.CaliperSegmentedVuMeter
import app.parame.capture.ui.components.CaliperStatusPill
import app.parame.capture.ui.components.CaliperTabIcon
import app.parame.capture.ui.components.CaliperTelemetryPill
import app.parame.capture.ui.components.formatDurationMs
import app.parame.capture.ui.theme.CaliperTheme
import app.parame.capture.ui.theme.DetentEasing
import app.parame.capture.ui.theme.LocalCaliperColors
import app.parame.capture.voice.VoiceStudioRecorder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin
import app.parame.capture.BuildConfig
import app.parame.capture.ui.components.ChipAction
import app.parame.capture.ui.components.SettingRow
import app.parame.capture.ui.components.SettingRowMini
import app.parame.capture.ui.components.ShareRow
import app.parame.capture.ui.components.TOTAL_HALO_BINS
import app.parame.capture.ui.components.ToggleRow
import app.parame.capture.ui.components.angleBinIndex
import app.parame.capture.ui.components.formatBytes
import app.parame.capture.ui.components.shareFile

@Composable
fun RealStudioScreen(
    scans: List<SavedScanSummary>,
    activeScan: SavedScanSummary?,
    hasAudioPerm: Boolean,
    voiceRecorder: VoiceStudioRecorder,
    onRequestAudio: () -> Unit,
    onSelectScan: (SavedScanSummary) -> Unit,
    onScansChanged: (SavedScanSummary?) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val colors = LocalCaliperColors.current
    var recording by remember { mutableStateOf(false) }
    var micLevel by remember { mutableFloatStateOf(0f) }
    var clipping by remember { mutableStateOf(false) }
    var lastWav by remember { mutableStateOf<File?>(null) }
    val mainHandler = remember { Handler(Looper.getMainLooper()) }
    var voiceError by remember { mutableStateOf<String?>(null) }
    var voiceTakes by remember { mutableStateOf(ScanBuilder.loadVoiceTakes(context)) }
    var playingPath by remember { mutableStateOf<String?>(null) }
    var playingDurMs by remember { mutableStateOf(0L) }
    val activePlayer = remember { mutableStateOf<MediaPlayer?>(null) }
    DisposableEffect(Unit) {
        onDispose {
            runCatching { activePlayer.value?.stop() }
            runCatching { activePlayer.value?.release() }
            activePlayer.value = null
        }
    }
    val stopPlayback = {
        runCatching { activePlayer.value?.stop() }
        runCatching { activePlayer.value?.release() }
        activePlayer.value = null
        playingPath = null
        playingDurMs = 0L
    }
    var renamingScan by remember { mutableStateOf<SavedScanSummary?>(null) }
    var renameText by remember { mutableStateOf("") }
    var deletingScan by remember { mutableStateOf<SavedScanSummary?>(null) }
    var studioSubTab by remember { mutableStateOf("closet") }

    if (studioSubTab != "closet") {
        Column(modifier = Modifier.fillMaxSize()) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(colors.chassis)
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                listOf(
                    "closet" to "Closet",
                    "forge" to "3D Forge",
                    "body" to "Full Body",
                    "extras" to "Creative",
                ).forEach { (id, label) ->
                    val active = studioSubTab == id
                    Text(
                        text = label,
                        color = if (active) colors.signal else colors.inkSecondary,
                        fontSize = 11.5.sp,
                        fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(if (active) colors.raised else Color.Transparent)
                            .clickable { studioSubTab = id }
                            .padding(horizontal = 10.dp, vertical = 6.dp),
                    )
                }
            }
            Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
                when (studioSubTab) {
                    "forge" -> AssetForgeScreen()
                    "body" -> FullBodyStudioScreen()
                    else -> CreativeStudioExtrasScreen()
                }
            }
        }
        return
    }

    val hwBudget = remember {
        val am = context.getSystemService(ActivityManager::class.java)
        val memInfo = ActivityManager.MemoryInfo()
        am?.getMemoryInfo(memInfo)
        val totalMb = (memInfo.totalMem / (1024L * 1024L)).coerceAtLeast(4096L)
        totalMb to computeHardwareBudget(totalMb)
    }

    renamingScan?.let { target ->
        AlertDialog(
            onDismissRequest = { renamingScan = null },
            containerColor = colors.chassis,
            title = { Text("Rename look", color = colors.inkPrimary) },
            text = {
                OutlinedTextField(
                    value = renameText,
                    onValueChange = { renameText = it },
                    singleLine = true,
                    label = { Text("Look name") },
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    val chosen = renameText
                    renamingScan = null
                    scope.launch {
                        val updated = withContext(Dispatchers.IO) { ScanBuilder.renameScan(target, chosen) }
                        onScansChanged(if (activeScan?.scanId == target.scanId) updated else activeScan)
                    }
                }) { Text("Save", color = colors.signal) }
            },
            dismissButton = {
                TextButton(onClick = { renamingScan = null }) { Text("Cancel", color = colors.inkSecondary) }
            },
        )
    }

    deletingScan?.let { target ->
        AlertDialog(
            onDismissRequest = { deletingScan = null },
            containerColor = colors.chassis,
            title = { Text("Delete scan?", color = colors.inkPrimary) },
            text = { Text("Removes ${target.name} and its local files from this phone.", color = colors.inkSecondary) },
            confirmButton = {
                TextButton(onClick = {
                    deletingScan = null
                    scope.launch {
                        withContext(Dispatchers.IO) { ScanBuilder.deleteScan(target) }
                        onScansChanged(if (activeScan?.scanId == target.scanId) null else activeScan)
                    }
                }) { Text("Delete", color = colors.signal) }
            },
            dismissButton = {
                TextButton(onClick = { deletingScan = null }) { Text("Cancel", color = colors.inkSecondary) }
            },
        )
    }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Column {
            Text("Twin Closet", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
            Text("${scans.size} saved scan(s) on this phone.", color = colors.inkSecondary, fontSize = 13.sp)
        }

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            ChipAction("3D Forge") { studioSubTab = "forge" }
            ChipAction("Full Body (LHM++)") { studioSubTab = "body" }
            ChipAction("AR / Music / Snap") { studioSubTab = "extras" }
        }

        SettingRow(
            "Device budget: ${hwBudget.second.tier.uppercase()}",
            "${hwBudget.first / 1024} GB RAM · Draft ${hwBudget.second.draftMaxPx}p / Balanced ${hwBudget.second.balancedMaxPx}p / Studio ${hwBudget.second.studioMaxPx}p",
            "${hwBudget.second.maxGaussians / 1000}k",
        )

        if (scans.isEmpty()) {
            SettingRow("No scans saved yet", "Use Capture → Build to save real 3D models on disk.", "0")
        } else {
            scans.forEach { scan ->
                val thumb = remember(scan.thumbnailFile.absolutePath) {
                    if (scan.thumbnailFile.isFile) BitmapFactory.decodeFile(scan.thumbnailFile.absolutePath) else null
                }
                DisposableEffect(thumb) {
                    onDispose { thumb?.recycle() }
                }
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .background(if (scan.scanId == activeScan?.scanId) colors.raised else colors.chassis)
                        .border(1.dp, if (scan.scanId == activeScan?.scanId) colors.signal else colors.hairline, RoundedCornerShape(12.dp))
                        .clickable { onSelectScan(scan) }
                        .padding(10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        if (thumb != null) {
                            Image(
                                bitmap = thumb.asImageBitmap(),
                                contentDescription = scan.name,
                                contentScale = ContentScale.Crop,
                                modifier = Modifier.size(54.dp).clip(RoundedCornerShape(8.dp)),
                            )
                        }
                        Column(modifier = Modifier.weight(1f)) {
                            Text(scan.name, color = colors.inkPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                            Text("${scan.pointCount} pts · ${scan.frameCount} angles · GLB ${formatBytes(scan.glbFile.length())}", color = colors.inkSecondary, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                        }
                        Text(scan.grade, color = colors.live, fontSize = 13.sp, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(
                            "Rename",
                            color = colors.inkSecondary,
                            fontSize = 11.5.sp,
                            modifier = Modifier.clickable { renameText = scan.name; renamingScan = scan }.padding(vertical = 2.dp, horizontal = 4.dp),
                        )
                        Text(
                            "Delete",
                            color = colors.signal,
                            fontSize = 11.5.sp,
                            modifier = Modifier.clickable { deletingScan = scan }.padding(vertical = 2.dp, horizontal = 4.dp),
                        )
                    }
                }
            }
        }

        HorizontalDivider(color = colors.hairline)
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("Pocket Voice Studio", color = colors.inkPrimary, fontSize = 18.sp, fontWeight = FontWeight.Bold)
                    Text("24 kHz mono 16-bit PCM WAV takes · audition inline.", color = colors.inkSecondary, fontSize = 12.sp)
                }
                CaliperStatusPill(
                    label = when {
                        recording -> "REC"
                        playingPath != null -> "PLAY"
                        else -> "READY"
                    },
                    dotColor = when {
                        recording -> colors.signal
                        playingPath != null -> colors.live
                        else -> colors.inkMuted
                    },
                )
            }

            CaliperSegmentedVuMeter(
                level = micLevel,
                clipping = clipping,
                active = recording,
                bars = 24,
            )

            voiceError?.let { Text(it, color = colors.signal, fontSize = 11.5.sp) }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Button(
                    onClick = {
                        if (!hasAudioPerm) { onRequestAudio(); return@Button }
                        voiceError = null
                        if (!recording) {
                            runCatching {
                                voiceRecorder.start { rms, clip ->
                                    mainHandler.post {
                                        micLevel = rms
                                        clipping = clip
                                    }
                                }
                            }.onSuccess { wav ->
                                lastWav = wav
                                recording = true
                            }.onFailure { err ->
                                voiceError = err.message ?: "Could not start microphone recording."
                            }
                        } else {
                            voiceRecorder.stop()
                            recording = false
                            micLevel = 0f
                            voiceTakes = ScanBuilder.loadVoiceTakes(context)
                        }
                    },
                    modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = if (recording) colors.well else colors.signal, contentColor = if (recording) colors.inkPrimary else colors.signalInk),
                ) {
                    Text(if (recording) "Stop WAV" else "Record WAV", fontWeight = FontWeight.SemiBold)
                }
                if (lastWav != null && !recording) {
                    OutlinedButton(
                        onClick = { shareFile(context, lastWav!!, "audio/wav") },
                        modifier = Modifier.heightIn(min = 48.dp),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Text("Share", color = colors.inkPrimary)
                    }
                }
            }
            if (voiceTakes.isNotEmpty()) {
                voiceTakes.take(5).forEach { wav ->
                    val isPlayingThis = playingPath == wav.absolutePath
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(if (isPlayingThis) colors.raised else colors.chassis)
                            .border(1.dp, if (isPlayingThis) colors.live else colors.hairline, RoundedCornerShape(10.dp))
                            .padding(horizontal = 10.dp, vertical = 10.dp),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Box(
                            modifier = Modifier
                                .size(34.dp)
                                .clip(CircleShape)
                                .background(if (isPlayingThis) colors.live else colors.well)
                                .border(1.dp, if (isPlayingThis) colors.live else colors.strong, CircleShape)
                                .clickable {
                                    voiceError = null
                                    if (isPlayingThis) {
                                        stopPlayback()
                                    } else {
                                        stopPlayback()
                                        runCatching {
                                            MediaPlayer().apply {
                                                setDataSource(wav.absolutePath)
                                                prepare()
                                                setOnCompletionListener {
                                                    mainHandler.post { stopPlayback() }
                                                }
                                                setOnErrorListener { _, _, _ ->
                                                    mainHandler.post {
                                                        voiceError = "Playback failed for ${wav.name}"
                                                        stopPlayback()
                                                    }
                                                    true
                                                }
                                                playingDurMs = duration.toLong().coerceAtLeast(0L)
                                                playingPath = wav.absolutePath
                                                start()
                                            }
                                        }.onSuccess { mp ->
                                            activePlayer.value = mp
                                        }.onFailure { err ->
                                            voiceError = err.message ?: "Could not play WAV take."
                                            stopPlayback()
                                        }
                                    }
                                },
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = if (isPlayingThis) "■" else "▶",
                                color = if (isPlayingThis) Color(0xFF0B0B0A) else colors.inkPrimary,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                        Column(modifier = Modifier.weight(1f)) {
                            Text(wav.name, color = colors.inkPrimary, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)
                            Text(
                                text = if (isPlayingThis && playingDurMs > 0L) {
                                    "Playing · ${formatDurationMs(playingDurMs)} · ${formatBytes(wav.length())}"
                                } else {
                                    formatBytes(wav.length())
                                },
                                color = if (isPlayingThis) colors.live else colors.inkSecondary,
                                fontSize = 10.5.sp,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                            if (activeScan != null) {
                                Text("Card", color = colors.oxide, fontSize = 11.5.sp, fontWeight = FontWeight.Medium, modifier = Modifier.clickable {
                                    voiceError = null
                                    scope.launch {
                                        val res = withContext(Dispatchers.IO) {
                                            runCatching { ScanBuilder.buildTalkingPostcard(activeScan, wav) }
                                        }
                                        res.onSuccess { card -> shareFile(context, card, "text/html") }
                                            .onFailure { err -> voiceError = err.message ?: "Talking card failed" }
                                    }
                                })
                            }
                            Text("Share", color = colors.live, fontSize = 11.5.sp, fontWeight = FontWeight.Medium, modifier = Modifier.clickable { shareFile(context, wav, "audio/wav") })
                            Text("Del", color = colors.signal, fontSize = 11.5.sp, fontWeight = FontWeight.Medium, modifier = Modifier.clickable {
                                if (isPlayingThis) stopPlayback()
                                wav.delete()
                                if (lastWav?.absolutePath == wav.absolutePath) lastWav = null
                                voiceTakes = ScanBuilder.loadVoiceTakes(context)
                            })
                        }
                    }
                }
            }
        }
    }
}

