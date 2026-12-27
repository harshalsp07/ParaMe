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
import app.parame.capture.brush.BrushModuleLoader
import app.parame.capture.brush.BrushNative
import app.parame.capture.trust.PocketHolodeckContract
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
fun RealExportTrustScreen(
    scan: SavedScanSummary?,
    hasCameraPerm: Boolean,
    syncClient: ParameSyncClient,
    signC2pa: Boolean,
    onToggleC2pa: (Boolean) -> Unit,
    keepRawOffline: Boolean,
    onToggleOfflineRaw: (Boolean) -> Unit,
    onScanUpdated: (SavedScanSummary) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val colors = LocalCaliperColors.current
    val mainHandler = remember { Handler(Looper.getMainLooper()) }

    var apiBase by remember { mutableStateOf(syncClient.apiBaseUrl) }
    var pairCode by remember { mutableStateOf("") }
    var isPaired by remember { mutableStateOf(syncClient.isPaired) }
    var syncStatus by remember { mutableStateOf(if (syncClient.isPaired) "Paired as @${syncClient.pairedHandle}" else "Not paired yet") }
    var busy by remember { mutableStateOf(false) }
    var showQrScanner by remember { mutableStateOf(false) }
    var buildMode by remember { mutableStateOf("single_lam") }
    var proofResult by remember(scan?.scanId, scan?.pointCount) { mutableStateOf<ProofVerificationResult?>(null) }

    var gpuInfo by remember { mutableStateOf<VulkanGpuInfo?>(null) }
    var trainTier by remember { mutableStateOf("draft") }
    var training3dgs by remember { mutableStateOf(false) }
    var trainIter by remember { mutableIntStateOf(0) }
    var trainTotal by remember { mutableIntStateOf(400) }
    var trainSplats by remember { mutableIntStateOf(0) }
    var trainStatus by remember { mutableStateOf<String?>(null) }

    val hwBudget = remember {
        val am = context.getSystemService(ActivityManager::class.java)
        val memInfo = ActivityManager.MemoryInfo()
        am?.getMemoryInfo(memInfo)
        computeHardwareBudget((memInfo.totalMem / (1024L * 1024L)).coerceAtLeast(4096L))
    }

    LaunchedEffect(Unit) {
        if (BrushNative.isAvailable) {
            gpuInfo = withContext(Dispatchers.IO) { BrushNative.probeGpu() }
        }
    }

    if (showQrScanner && hasCameraPerm) {
        QrScannerOverlay(
            onScanned = { parsed ->
                showQrScanner = false
                if (!parsed.apiUrl.isNullOrBlank()) apiBase = parsed.apiUrl
                pairCode = parsed.code
                val resolvedApi = parsed.apiUrl ?: apiBase
                if (resolvedApi.isNotBlank()) {
                    busy = true
                    syncStatus = "QR scanned — pairing…"
                    scope.launch {
                        val res = withContext(Dispatchers.IO) { runCatching { syncClient.pairWithCode(resolvedApi, parsed.code) } }
                        busy = false
                        res.onSuccess { isPaired = true; syncStatus = "Paired via QR as @$it" }
                            .onFailure { syncStatus = it.message ?: "Pair failed" }
                    }
                } else {
                    syncStatus = "Code ${parsed.code} filled — enter ParaMe API URL and tap Pair."
                }
            },
            onClose = { showQrScanner = false },
        )
        return
    }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Column {
            Text("Export & Trust", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
            Text("Real files saved on disk — tap any row to share via Android Sharesheet.", color = colors.inkSecondary, fontSize = 13.sp)
        }

        if (scan == null) {
            SettingRow("No scan ready yet", "Complete a scan in Capture → Build to export real files.", "—")
        } else {
            Button(
                onClick = { shareFile(context, scan.postcardFile, "text/html") },
                modifier = Modifier.fillMaxWidth().heightIn(min = 54.dp),
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text("Share 3D Postcard (.html · ${formatBytes(scan.postcardFile.length())})", fontWeight = FontWeight.SemiBold)
            }

            if (scan.glbFile.isFile) {
                CaliperExportCard("GLB", colors.inkSecondary, "Legacy head mesh (.glb)", "From earlier capture", formatBytes(scan.glbFile.length())) {
                    shareFile(context, scan.glbFile, "model/gltf-binary")
                }
            }
            CaliperExportCard("PLY", colors.live, "Gaussian cloud (.ply)", "OpenCV SfM / Brush 3DGS (SuperSplat/Blender)", formatBytes(scan.plyFile.length())) {
                shareFile(context, scan.plyFile, "application/octet-stream")
            }
            CaliperExportCard("SPLT", colors.signal, "Compact splat (.splat)", "Gravity-leveled 32-byte Rust export", formatBytes(scan.splatFile.length())) {
                shareFile(context, scan.splatFile, "application/octet-stream")
            }
            CaliperExportCard("ZIP", colors.oxide, "Capture dataset (.zip)", "Frames + masks + SfM transforms.json + init.ply", formatBytes(scan.bundleZipFile.length())) {
                shareFile(context, scan.bundleZipFile, "application/zip")
            }
            val voiceTake = remember(scan.scanId) { ScanBuilder.loadVoiceTakes(context).firstOrNull() }
            if (voiceTake != null) {
                CaliperExportCard("CARD", colors.warn, "Talking 3D Postcard (.html)", "Embeds latest voice note (${voiceTake.name})", formatBytes(voiceTake.length())) {
                    scope.launch {
                        val res = withContext(Dispatchers.IO) {
                            runCatching { ScanBuilder.buildTalkingPostcard(scan, voiceTake) }
                        }
                        res.onSuccess { card -> shareFile(context, card, "text/html") }
                            .onFailure { err -> syncStatus = err.message ?: "Talking card failed" }
                    }
                }
            }
            CaliperExportCard("C2PA", colors.live, "Provenance proof (.c2pa.json)", "Keystore ES256 + SHA-256 parame.liveness.v1", formatBytes(scan.c2paFile.length())) {
                shareFile(context, scan.c2paFile, "application/json")
            }
            CaliperExportCard("PACK", colors.signal, "1-Tap Creator Pack (.zip)", "PLY + SPLAT + GLB + Postcard + C2PA + Reel + Stickers", "ZIP") {
                scope.launch {
                    val res = withContext(Dispatchers.IO) {
                        runCatching { ScanMediaExporter.exportCreatorPackZip(scan) }
                    }
                    res.onSuccess { pack -> shareFile(context, pack, "application/zip") }
                        .onFailure { err -> syncStatus = err.message ?: "Creator Pack export failed" }
                }
            }
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = proofResult?.summary ?: "Tap Verify to check signature & asset hash",
                    color = when {
                        proofResult?.valid == true -> colors.live
                        proofResult?.valid == false -> colors.signal
                        else -> colors.inkSecondary
                    },
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    modifier = Modifier.weight(1f).padding(end = 8.dp),
                )
                OutlinedButton(
                    onClick = {
                        val s = scan
                        scope.launch {
                            val res = withContext(Dispatchers.IO) {
                                HardwareProvenanceSigner.verifyProof(s.c2paFile, s.splatFile)
                            }
                            proofResult = res
                        }
                    },
                    shape = RoundedCornerShape(8.dp),
                ) {
                    Text("Verify", color = colors.inkPrimary, fontSize = 11.5.sp)
                }
            }
        }

        ToggleRow("Sign proof (ES256)", "Android Keystore StrongBox/TEE signature + SHA-256 nonce", signC2pa, onToggleC2pa)
        ToggleRow("Keep raw frames offline", "Marks no-third-party-training policy flag", keepRawOffline, onToggleOfflineRaw)

        if (scan != null) {
            app.parame.capture.studio.DirectorModeSection(
                scan = scan,
                onShareFile = { file, mime -> shareFile(context, file, mime) },
            )
        }

        HorizontalDivider(color = colors.hairline)
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("On-Device 3DGS Training (Burn + Vulkan)", color = colors.inkPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
            Text(
                text = when {
                    !BrushNative.isAvailable -> "libparame_brush.so not bundled in this build."
                    gpuInfo == null -> "Probing Vulkan GPU adapter…"
                    gpuInfo!!.ok -> "GPU: ${gpuInfo!!.name} (${gpuInfo!!.backend} · ${gpuInfo!!.deviceType})"
                    else -> gpuInfo!!.error
                },
                color = if (gpuInfo?.ok == true) colors.live else colors.inkSecondary,
                fontSize = 11.5.sp,
                fontFamily = FontFamily.Monospace,
            )
            if (scan != null && BrushNative.isAvailable) {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf(
                        Triple("draft", "Draft 400", 400),
                        Triple("balanced", "Balanced 1200", 1200),
                        Triple("studio", "Studio 3000", 3000),
                    ).forEach { (id, label, _) ->
                        val active = trainTier == id
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .heightIn(min = 36.dp)
                                .clip(RoundedCornerShape(8.dp))
                                .background(if (active) colors.raised else colors.chassis)
                                .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                                .clickable(enabled = !training3dgs) { trainTier = id },
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(label, fontSize = 11.sp, color = if (active) colors.inkPrimary else colors.inkSecondary)
                        }
                    }
                }
                if (training3dgs) {
                    val frac = if (trainTotal > 0) (trainIter.toFloat() / trainTotal).coerceIn(0f, 1f) else 0f
                    Box(modifier = Modifier.fillMaxWidth().height(6.dp).clip(CircleShape).background(colors.well)) {
                        Box(modifier = Modifier.fillMaxWidth(frac).height(6.dp).background(colors.signal))
                    }
                    Text(
                        text = "${trainStatus ?: "Training…"} ($trainIter/$trainTotal · $trainSplats splats)",
                        color = colors.inkSecondary,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                } else {
                    trainStatus?.let { Text(it, color = colors.inkSecondary, fontSize = 11.sp, fontFamily = FontFamily.Monospace) }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        enabled = !training3dgs && gpuInfo?.ok != false,
                        onClick = {
                            val steps = when (trainTier) {
                                "studio" -> 3000
                                "balanced" -> 1200
                                else -> 400
                            }
                            val maxRes = when (trainTier) {
                                "studio" -> hwBudget.studioMaxPx
                                "balanced" -> hwBudget.balancedMaxPx
                                else -> hwBudget.draftMaxPx
                            }
                            val outDir = File(scan.dir, "brush")
                            trainTotal = steps
                            trainIter = 0
                            trainSplats = 0
                            training3dgs = true
                            trainStatus = "Starting Burn + Vulkan trainer…"
                            SplatTrainingService.startForBuild(context, scan.scanId, "Vulkan 3DGS training ($steps steps)…")
                            scope.launch {
                                val res = withContext(Dispatchers.IO) {
                                    // Guarantee real neural masks + OpenCV SfM poses + init.ply exist before training Brush!
                                    val readyScan = if (scan.sfmRegisteredFrames == 0 && SfmNative.isAvailable) {
                                        val (sfmOut, upgraded) = ScanBuilder.runNeuralSfmOnScan(
                                            context = context,
                                            scan = scan,
                                            useMasksForSfm = (scan.captureMode != "orbit"),
                                            onProgress = { pct, stage ->
                                                mainHandler.post { trainStatus = "SfM $pct%: $stage" }
                                            },
                                        )
                                        if (!sfmOut.ok) {
                                            return@withContext app.parame.capture.brush.BrushTrainResult(
                                                ok = false,
                                                error = "SfM failed: ${sfmOut.error}",
                                            )
                                        }
                                        upgraded
                                    } else {
                                        scan
                                    }
                                    BrushNative.train(
                                        datasetPath = readyScan.bundleZipFile.absolutePath,
                                        outDir = outDir.absolutePath,
                                        totalSteps = steps,
                                        maxResolution = maxRes,
                                        maxSplats = hwBudget.maxGaussians,
                                        refineEvery = (steps / 6).coerceAtLeast(50),
                                        callback = object : BrushProgressCallback {
                                            override fun onProgress(iter: Int, totalIters: Int, numSplats: Int, stage: String) {
                                                mainHandler.post {
                                                    trainIter = iter
                                                    trainTotal = totalIters
                                                    trainSplats = numSplats
                                                    trainStatus = stage
                                                }
                                            }
                                        },
                                    )
                                }
                                SplatTrainingService.stopForBuild(context)
                                training3dgs = false
                                if (res.ok && res.exportedPly != null) {
                                    val trainedFile = File(res.exportedPly)
                                    val targetPly = File(scan.dir, "brush_trained.ply")
                                    if (trainedFile.absolutePath != targetPly.absolutePath) {
                                        trainedFile.copyTo(targetPly, overwrite = true)
                                    }
                                    val nextCount = if (res.numSplats > 0) res.numSplats else scan.pointCount
                                    val metaFile = File(scan.dir, "meta.json")
                                    if (metaFile.isFile) {
                                        runCatching {
                                            val meta = JSONObject(metaFile.readText())
                                            meta.put("brush_ply", targetPly.name)
                                            meta.put("point_count", nextCount)
                                            metaFile.writeText(meta.toString(2))
                                        }
                                    }
                                    trainStatus = "Trained ${nextCount} Gaussians in ${res.elapsedMs / 1000}s!"
                                    onScanUpdated(scan.copy(plyFile = targetPly, pointCount = nextCount))
                                } else {
                                    trainStatus = res.error.ifBlank { "Training stopped" }
                                }
                            }
                        },
                        modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                        shape = RoundedCornerShape(10.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
                    ) {
                        Text(if (training3dgs) "Training…" else "Train 3DGS (Vulkan)", fontWeight = FontWeight.SemiBold)
                    }
                    if (training3dgs) {
                        OutlinedButton(
                            onClick = { BrushNative.requestCancel() },
                            modifier = Modifier.heightIn(min = 48.dp),
                            shape = RoundedCornerShape(10.dp),
                        ) {
                            Text("Cancel", color = colors.signal)
                        }
                    }
                }
            }
        }

        HorizontalDivider(color = colors.hairline)
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Text("Direct QR Connect", color = colors.inkPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
            Button(
                enabled = hasCameraPerm && !busy,
                onClick = { showQrScanner = true },
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text("Scan QR", fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            }
        }
        OutlinedTextField(value = apiBase, onValueChange = { apiBase = it }, label = { Text("ParaMe API URL") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(value = pairCode, onValueChange = { pairCode = it }, label = { Text("6-digit pair code") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        Text(syncStatus, color = colors.inkSecondary, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)

        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            OutlinedButton(
                enabled = !busy && apiBase.isNotBlank() && pairCode.length == 6 && pairCode.all { it.isDigit() },
                onClick = {
                    busy = true
                    scope.launch {
                        val res = withContext(Dispatchers.IO) { runCatching { syncClient.pairWithCode(apiBase, pairCode) } }
                        busy = false
                        res.onSuccess { isPaired = true; syncStatus = "Paired as @$it" }
                            .onFailure { syncStatus = it.message ?: "Pair failed" }
                    }
                },
                modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                shape = RoundedCornerShape(10.dp),
            ) {
                Text("Pair", color = colors.inkPrimary)
            }
            if (isPaired) {
                OutlinedButton(
                    enabled = !busy,
                    onClick = {
                        busy = true
                        scope.launch {
                            withContext(Dispatchers.IO) { syncClient.revokeAndClearPairing() }
                            busy = false
                            isPaired = false
                            syncStatus = "Device unpaired & revoked"
                        }
                    },
                    modifier = Modifier.heightIn(min = 48.dp),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Text("Unpair", color = colors.signal)
                }
            }
            Button(
                enabled = !busy && isPaired && scan != null,
                onClick = {
                    busy = true
                    scope.launch {
                        val res = withContext(Dispatchers.IO) {
                            runCatching { syncClient.uploadGlb(syncClient.pairedHandle, scan!!.glbFile) }
                        }
                        busy = false
                        syncStatus = res.fold({ "Uploaded GLB: $it" }, { it.message ?: "Upload failed" })
                    }
                },
                modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
            ) {
                Text("Upload GLB", fontWeight = FontWeight.SemiBold)
            }
        }

        if (isPaired && scan != null) {
            Text(
                text = "Cloud build uses single-photo LAM today; multi-view modes (FlashAvatar, HRAvatar, DA3) are pending Modal support.",
                color = colors.inkSecondary,
                fontSize = 11.sp,
            )
            OutlinedButton(
                enabled = !busy,
                onClick = {
                    busy = true
                    syncStatus = "Uploading scan & starting $buildMode…"
                    scope.launch {
                        val res = withContext(Dispatchers.IO) {
                            runCatching {
                                syncClient.uploadBundleAndBuild(
                                    handle = syncClient.pairedHandle,
                                    thumbnailFile = scan.thumbnailFile,
                                    bundleZipFile = scan.bundleZipFile,
                                    mode = buildMode,
                                    lookName = scan.name,
                                )
                            }
                        }
                        busy = false
                        syncStatus = res.fold(
                            { "Build queued: v${it.version} (job ${it.jobId.take(8)})" },
                            { it.message ?: "Cloud build failed" },
                        )
                    }
                },
                modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp),
                shape = RoundedCornerShape(10.dp),
            ) {
                Text("Upload & build in cloud (LAM)", color = colors.inkPrimary, fontWeight = FontWeight.Medium)
            }
        }
        Spacer(Modifier.height(4.dp))
        Text(
            text = "ParaMe Capture v${BuildConfig.VERSION_NAME} · MIT/Apache-2.0 · " +
                "Brush module=${if (BrushNative.isAvailable) "bundled" else if (BrushModuleLoader.moduleFile(context).isFile) "on-demand" else "missing"} · " +
                "Offline Dyadic=${PocketHolodeckContract.DEFAULT_BUNDLE.studentModelName}",
            color = colors.inkMuted,
            fontSize = 10.5.sp,
            fontFamily = FontFamily.Monospace,
        )
    }
}

