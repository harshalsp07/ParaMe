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
fun RealPreviewFxScreen(
    scan: SavedScanSummary?,
    cloud: ScanCloudData?,
    splats: GaussianSplatCloud?,
    ceramic: Boolean,
    onGoCapture: () -> Unit,
    onExport: () -> Unit,
    onScanUpdated: (SavedScanSummary) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val colors = LocalCaliperColors.current
    val mainHandler = remember { Handler(Looper.getMainLooper()) }
    val modes = ScanMediaExporter.STICKER_STYLES
    var selectedMode by remember { mutableStateOf("Natural") }
    var selectedPreset by remember { mutableStateOf(SceneLightPreset.ATELIER) }
    var toolMode by remember { mutableStateOf("orbit") }
    var compareBefore by remember { mutableStateOf(false) }
    var eraserPct by remember { mutableFloatStateOf(0f) }
    var savingCrop by remember { mutableStateOf(false) }
    var exportingMedia by remember { mutableStateOf(false) }
    var rebuildingSfm by remember { mutableStateOf(false) }
    var sfmPct by remember { mutableIntStateOf(0) }
    var statusMsg by remember { mutableStateOf<String?>(null) }

    // Real Rust EraserSession handle lifecycle bound to active scan cloud
    var eraserSessionId by remember { mutableStateOf(0L) }
    var activeIndices by remember { mutableStateOf<IntArray?>(null) }
    var erasedCount by remember { mutableIntStateOf(0) }

    DisposableEffect(cloud) {
        val sid = if (cloud != null && cloud.positions.isNotEmpty()) {
            ParameNative.eraserCreate(cloud.positions)
        } else 0L
        eraserSessionId = sid
        activeIndices = null
        erasedCount = 0
        onDispose {
            if (sid > 0L) ParameNative.eraserDestroy(sid)
        }
    }

    val beforeThumb = remember(scan?.thumbnailFile?.absolutePath, compareBefore) {
        if (compareBefore && scan?.thumbnailFile?.isFile == true) {
            BitmapFactory.decodeFile(scan.thumbnailFile.absolutePath)
        } else null
    }
    DisposableEffect(beforeThumb) {
        onDispose { beforeThumb?.recycle() }
    }

    val hasUnsavedEdits = eraserPct > 0.01f || erasedCount > 0

    Column(
        modifier = Modifier.fillMaxSize().padding(18.dp),
        verticalArrangement = Arrangement.SpaceBetween,
    ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = scan?.let { "${it.name} · Grade ${it.grade}" } ?: "No scan saved yet",
                    color = colors.inkPrimary,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Text(
                    text = when {
                        activeIndices != null -> "${activeIndices!!.size} splats"
                        splats != null && scan != null && scan.sfmRegisteredFrames > 0 ->
                            "${splats.count} · ${scan.sfmRegisteredFrames}/${scan.frameCount} cams · ${"%.2f".format(scan.sfmReprojErrPx)}px"
                        splats != null -> "${splats.count} splats"
                        scan != null -> "${scan.pointCount} pts"
                        else -> "0 pts"
                    },
                    color = if (erasedCount > 0) colors.signal else colors.inkSecondary,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 11.sp,
                )
            }

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
                .padding(vertical = 12.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(colors.chassis)
                .border(1.dp, colors.hairline, RoundedCornerShape(14.dp)),
            contentAlignment = Alignment.Center,
        ) {
            if (rebuildingSfm) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                    modifier = Modifier.padding(24.dp),
                ) {
                    CircularProgressIndicator(color = colors.signal, strokeWidth = 2.5.dp, modifier = Modifier.size(28.dp))
                    Text(statusMsg ?: "Running neural matting & OpenCV SfM…", color = colors.inkPrimary, fontSize = 14.sp, fontWeight = FontWeight.Medium)
                    Box(modifier = Modifier.fillMaxWidth(0.8f).height(5.dp).clip(CircleShape).background(colors.well)) {
                        Box(modifier = Modifier.fillMaxWidth((sfmPct / 100f).coerceIn(0f, 1f)).height(5.dp).background(colors.signal))
                    }
                }
            } else if (splats != null) {
                RealSplatGlView(
                    splats = splats,
                    modifier = Modifier.fillMaxSize(),
                    fxMode = selectedMode,
                    preset = selectedPreset,
                    ceramic = ceramic,
                    autoOrbit = false,
                    eraserFraction = eraserPct,
                    activeIndices = activeIndices,
                    toolMode = toolMode,
                    onEraseSphere = { center, radius ->
                        if (eraserSessionId > 0L) {
                            val removed = ParameNative.eraserApplySphere(eraserSessionId, center, radius)
                            if (removed > 0) {
                                val kept = ParameNative.eraserActiveIndices(eraserSessionId)
                                activeIndices = kept
                                erasedCount = (splats.count - kept.size).coerceAtLeast(0)
                                statusMsg = "Erased $removed splats (tap Undo to revert)"
                            }
                        }
                    },
                )
                if (compareBefore && beforeThumb != null) {
                    Image(
                        bitmap = beforeThumb.asImageBitmap(),
                        contentDescription = "Original frontal capture",
                        contentScale = ContentScale.Crop,
                        modifier = Modifier
                            .align(Alignment.TopEnd)
                            .padding(10.dp)
                            .size(width = 96.dp, height = 124.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .border(1.5.dp, colors.signal, RoundedCornerShape(10.dp)),
                    )
                }
                Text(
                    text = when (toolMode) {
                        "erase" -> "Tap floaters to erase (Rust 3D sphere)"
                        "poke" -> "Tap face to trigger spring ripple"
                        else -> "3D Gaussian Splats (${splats.count}) · Drag · Pinch · Double-tap reset"
                    },
                    color = colors.inkSecondary,
                    fontSize = 10.5.sp,
                    modifier = Modifier.align(Alignment.BottomStart).padding(12.dp),
                )
            } else if (cloud != null) {
                RealScanCanvas(
                    cloud = cloud,
                    modifier = Modifier.fillMaxSize(),
                    fxMode = selectedMode,
                    eraserFraction = eraserPct,
                    activeIndices = activeIndices,
                    toolMode = toolMode,
                    onEraseSphere = { center, radius ->
                        if (eraserSessionId > 0L) {
                            val removed = ParameNative.eraserApplySphere(eraserSessionId, center, radius)
                            if (removed > 0) {
                                val kept = ParameNative.eraserActiveIndices(eraserSessionId)
                                activeIndices = kept
                                erasedCount = (cloud.positions.size / 3 - kept.size).coerceAtLeast(0)
                                statusMsg = "Erased $removed pts (tap Undo to revert)"
                            }
                        }
                    },
                    keyColor = Color(selectedPreset.keyHex),
                    ceramic = ceramic,
                    autoOrbit = true,
                )
                Text(
                    text = "Drag to orbit · Pinch to zoom",
                    color = colors.inkSecondary,
                    fontSize = 11.sp,
                    modifier = Modifier.align(Alignment.BottomStart).padding(12.dp),
                )
            } else {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                    modifier = Modifier.padding(24.dp),
                ) {
                    Text("Capture your real face first", color = colors.inkPrimary, fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
                    Text("Turn on sweep in Capture, rotate your head gently, then tap Build.", color = colors.inkSecondary, fontSize = 12.5.sp)
                    Button(
                        onClick = onGoCapture,
                        colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Text("Open Capture", fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }

        Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
            // Tool switch: Orbit / Erase / Poke / 2D / Rebuild SfM
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                listOf("orbit" to "Orbit", "erase" to "Erase", "poke" to "Poke").forEach { (id, label) ->
                    val active = toolMode == id
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = 36.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .background(if (active) colors.signal else colors.chassis)
                            .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                            .clickable { toolMode = id },
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(label, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = if (active) colors.signalInk else colors.inkSecondary)
                    }
                }
                Box(
                    modifier = Modifier
                        .weight(0.9f)
                        .heightIn(min = 36.dp)
                        .clip(RoundedCornerShape(8.dp))
                        .background(if (compareBefore) colors.raised else colors.chassis)
                        .border(1.dp, if (compareBefore) colors.oxide else colors.hairline, RoundedCornerShape(8.dp))
                        .clickable { compareBefore = !compareBefore },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(if (compareBefore) "Hide" else "Photo", fontSize = 11.sp, color = if (compareBefore) colors.oxide else colors.inkSecondary)
                }
                if (scan != null && SfmNative.isAvailable) {
                    Box(
                        modifier = Modifier
                            .weight(1.2f)
                            .heightIn(min = 36.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .background(colors.chassis)
                            .border(1.dp, colors.live, RoundedCornerShape(8.dp))
                            .clickable(enabled = !rebuildingSfm) {
                                rebuildingSfm = true
                                sfmPct = 2
                                statusMsg = "Starting neural matting + OpenCV SfM…"
                                val s = scan
                                scope.launch {
                                    val (res, updated) = withContext(Dispatchers.IO) {
                                        runCatching {
                                            ScanBuilder.runNeuralSfmOnScan(
                                                context = context,
                                                scan = s,
                                                useMasksForSfm = (s.captureMode != "orbit"),
                                                onProgress = { pct, stage ->
                                                    mainHandler.post { sfmPct = pct; statusMsg = stage }
                                                },
                                            )
                                        }.getOrElse { err ->
                                            app.parame.capture.sfm.SfmRunResult(ok = false, error = err.message ?: "SfM failed") to s
                                        }
                                    }
                                    rebuildingSfm = false
                                    if (res.ok) {
                                        statusMsg = "SfM OK: ${res.registeredFrames}/${res.totalFrames} cams, ${res.sparsePoints + res.densePoints} real pts (${"%.2f".format(res.meanReprojErrPx)} px)"
                                        onScanUpdated(updated)
                                    } else {
                                        statusMsg = res.error.ifBlank { "SfM failed" }
                                    }
                                }
                            },
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(if (scan.sfmRegisteredFrames > 0) "Re-SfM" else "Run SfM", fontSize = 11.sp, fontWeight = FontWeight.Medium, color = colors.live)
                    }
                }
            }

            if (toolMode == "erase" && eraserSessionId > 0L) {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(
                        onClick = {
                            if (ParameNative.eraserUndo(eraserSessionId)) {
                                val kept = ParameNative.eraserActiveIndices(eraserSessionId)
                                activeIndices = kept
                                erasedCount = (cloud!!.positions.size / 3 - kept.size).coerceAtLeast(0)
                                statusMsg = "Undo OK (${kept.size} active pts)"
                            }
                        },
                        modifier = Modifier.weight(1f).heightIn(min = 36.dp),
                        shape = RoundedCornerShape(8.dp),
                    ) { Text("Undo", color = colors.inkPrimary, fontSize = 11.5.sp) }
                    OutlinedButton(
                        onClick = {
                            if (ParameNative.eraserRedo(eraserSessionId)) {
                                val kept = ParameNative.eraserActiveIndices(eraserSessionId)
                                activeIndices = kept
                                erasedCount = (cloud!!.positions.size / 3 - kept.size).coerceAtLeast(0)
                                statusMsg = "Redo OK (${kept.size} active pts)"
                            }
                        },
                        modifier = Modifier.weight(1f).heightIn(min = 36.dp),
                        shape = RoundedCornerShape(8.dp),
                    ) { Text("Redo", color = colors.inkPrimary, fontSize = 11.5.sp) }
                }
            }

            // 6 FX modes scrollable bar
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .clip(RoundedCornerShape(10.dp))
                    .background(colors.chassis)
                    .border(1.dp, colors.hairline, RoundedCornerShape(10.dp))
                    .padding(4.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                modes.forEach { mode ->
                    val active = mode == selectedMode
                    val bg by animateColorAsState(
                        if (active) colors.raised else Color.Transparent,
                        animationSpec = tween(140, easing = DetentEasing),
                        label = "fx_bg",
                    )
                    Box(
                        modifier = Modifier
                            .heightIn(min = 38.dp)
                            .clip(RoundedCornerShape(7.dp))
                            .background(bg)
                            .clickable { selectedMode = mode }
                            .padding(horizontal = 14.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(mode, fontSize = 11.5.sp, fontWeight = FontWeight.Medium, color = if (active) colors.inkPrimary else colors.inkSecondary)
                    }
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                SceneLightPreset.entries.forEach { preset ->
                    val active = preset == selectedPreset
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .heightIn(min = 34.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .background(if (active) colors.raised else colors.chassis)
                            .border(1.dp, if (active) Color(preset.rimHex) else colors.hairline, RoundedCornerShape(8.dp))
                            .clickable { selectedPreset = preset },
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(preset.label, fontSize = 11.sp, color = if (active) colors.inkPrimary else colors.inkSecondary)
                    }
                }
            }

            Column {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text("Cylinder crop", color = colors.inkSecondary, fontSize = 11.5.sp)
                    Text("${(eraserPct * 100).toInt()}%", color = colors.inkSecondary, fontFamily = FontFamily.Monospace, fontSize = 11.5.sp)
                }
                Slider(
                    value = eraserPct,
                    onValueChange = { eraserPct = it; statusMsg = null },
                    colors = SliderDefaults.colors(thumbColor = colors.signal, activeTrackColor = colors.signal, inactiveTrackColor = colors.well),
                )
                statusMsg?.let { Text(it, color = colors.inkSecondary, fontSize = 11.sp, fontFamily = FontFamily.Monospace) }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth()) {
                OutlinedButton(
                    enabled = !exportingMedia && scan != null && cloud != null,
                    onClick = {
                        exportingMedia = true
                        statusMsg = "Packing 6 transparent stickers…"
                        val s = scan!!; val c = cloud!!; val pr = selectedPreset
                        scope.launch {
                            val res = withContext(Dispatchers.IO) {
                                runCatching { ScanMediaExporter.exportStickerPackZip(s, c, pr) }
                            }
                            exportingMedia = false
                            res.onSuccess { file ->
                                statusMsg = "Sticker pack ready (${formatBytes(file.length())})"
                                shareFile(context, file, "application/zip")
                            }.onFailure { err -> statusMsg = err.message ?: "Sticker pack failed" }
                        }
                    },
                    modifier = Modifier.weight(1f).heightIn(min = 42.dp),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Text("Stickers ZIP", color = colors.inkPrimary, fontSize = 11.sp)
                }
                OutlinedButton(
                    enabled = !exportingMedia && scan != null && cloud != null,
                    onClick = {
                        exportingMedia = true
                        statusMsg = "Encoding 4s 9:16 H.264 MP4 reel…"
                        val s = scan!!; val c = cloud!!; val fx = selectedMode; val pr = selectedPreset
                        scope.launch {
                            val res = withContext(Dispatchers.IO) {
                                runCatching { ReelExporter.exportOrbitReelMp4(s, c, fx, pr) }
                            }
                            exportingMedia = false
                            res.onSuccess { file ->
                                statusMsg = "MP4 reel ready (${formatBytes(file.length())})"
                                shareFile(context, file, "video/mp4")
                            }.onFailure { err -> statusMsg = err.message ?: "Reel export failed" }
                        }
                    },
                    modifier = Modifier.weight(1f).heightIn(min = 42.dp),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Text(if (exportingMedia) "Encoding…" else "MP4 Reel", color = colors.inkPrimary, fontSize = 11.sp)
                }
                OutlinedButton(
                    enabled = !exportingMedia && scan != null,
                    onClick = {
                        exportingMedia = true
                        val s = scan!!
                        scope.launch {
                            val res = withContext(Dispatchers.IO) {
                                runCatching { ScanMediaExporter.exportScorecardPng(s, s.proofTier) }
                            }
                            exportingMedia = false
                            res.onSuccess { file -> shareFile(context, file, "image/png") }
                                .onFailure { err -> statusMsg = err.message ?: "Scorecard export failed" }
                        }
                    },
                    modifier = Modifier.weight(1f).heightIn(min = 42.dp),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Text("Scorecard", color = colors.inkPrimary, fontSize = 11.sp)
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                if (hasUnsavedEdits && scan != null && cloud != null) {
                    OutlinedButton(
                        enabled = !savingCrop,
                        onClick = {
                            savingCrop = true
                            statusMsg = null
                            val pct = eraserPct
                            val kept = activeIndices
                            scope.launch {
                                val res = withContext(Dispatchers.IO) {
                                    runCatching { ScanBuilder.saveEditedCloud(scan, cloud, kept, pct) }
                                }
                                savingCrop = false
                                res.onSuccess { updated ->
                                    eraserPct = 0f
                                    erasedCount = 0
                                    activeIndices = null
                                    statusMsg = "Saved ${updated.pointCount} pts to disk"
                                    onScanUpdated(updated)
                                    Toast.makeText(context, "Saved edits (${updated.pointCount} pts)", Toast.LENGTH_SHORT).show()
                                }.onFailure { err ->
                                    statusMsg = err.message ?: "Failed to save edits"
                                }
                            }
                        },
                        modifier = Modifier.heightIn(min = 48.dp),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        if (savingCrop) CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp, color = colors.inkPrimary)
                        else Text("Save edits", color = colors.inkPrimary, fontWeight = FontWeight.SemiBold)
                    }
                }
                Button(
                    onClick = onExport,
                    enabled = scan != null,
                    modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
                ) {
                    Text("Export real files", fontWeight = FontWeight.SemiBold)
                }
            }
        }
    }
}

