package app.parame.capture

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
import androidx.compose.ui.platform.LocalLifecycleOwner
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

private const val TOTAL_HALO_BINS = 16

private fun angleBinIndex(yawDeg: Float): Int {
    // Map yaw [-55°, +55°] smoothly across halo bins around the top arc (0..15)
    val clamped = yawDeg.coerceIn(-55f, 55f)
    val norm = (clamped + 55f) / 110f
    return (norm * (TOTAL_HALO_BINS - 1)).roundToInt().coerceIn(0, TOTAL_HALO_BINS - 1)
}

private fun shareFile(context: Context, file: File, mimeType: String) {
    if (!file.isFile) {
        Toast.makeText(context, "File not generated yet.", Toast.LENGTH_SHORT).show()
        return
    }
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
    val intent = Intent(Intent.ACTION_SEND).apply {
        type = mimeType
        putExtra(Intent.EXTRA_STREAM, uri)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
    context.startActivity(Intent.createChooser(intent, "Share ${file.name}"))
}

private fun formatBytes(bytes: Long): String = when {
    bytes >= 1_048_576L -> "%.2f MB".format(bytes / 1_048_576.0)
    bytes >= 1_024L -> "%.0f KB".format(bytes / 1_024.0)
    else -> "$bytes B"
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            var ceramic by remember { mutableStateOf(false) }
            CaliperTheme(ceramic = ceramic) {
                ParaMeCaptureApp(
                    ceramic = ceramic,
                    onToggleTheme = { ceramic = !ceramic },
                )
            }
        }
    }
}

@Composable
private fun ParaMeCaptureApp(
    ceramic: Boolean,
    onToggleTheme: () -> Unit,
) {
    val context = LocalContext.current
    val colors = LocalCaliperColors.current
    var activeTab by remember { mutableStateOf(CaptureTab.CAPTURE) }

    var hasCameraPerm by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    var hasAudioPerm by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
    }
    val permLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { result ->
        hasCameraPerm = result[Manifest.permission.CAMERA] == true || hasCameraPerm
        hasAudioPerm = result[Manifest.permission.RECORD_AUDIO] == true || hasAudioPerm
    }

    LaunchedEffect(Unit) {
        val need = mutableListOf<String>()
        if (!hasCameraPerm) need.add(Manifest.permission.CAMERA)
        if (!hasAudioPerm) need.add(Manifest.permission.RECORD_AUDIO)
        if (need.isNotEmpty()) permLauncher.launch(need.toTypedArray())
    }

    // Shared real on-device state across tabs
    var savedScans by remember { mutableStateOf(ScanBuilder.loadAllScans(context)) }
    var activeScan by remember { mutableStateOf(savedScans.firstOrNull()) }
    var activeCloud by remember { mutableStateOf<ScanCloudData?>(null) }
    var activeSplats by remember { mutableStateOf<GaussianSplatCloud?>(null) }
    var signC2pa by remember { mutableStateOf(true) }
    var keepRawOffline by remember { mutableStateOf(true) }

    // Shared live analyzer + IMU + LiveLink UDP streamer
    val imuTracker = remember { ImuTracker(context) }
    val liveLink = remember { LiveLinkStreamer() }
    val syncClient = remember { ParameSyncClient(context) }
    val voiceRecorder = remember { VoiceStudioRecorder(context) }
    val mainHandler = remember { Handler(Looper.getMainLooper()) }

    var liveMetrics by remember { mutableStateOf<LiveFaceMetrics?>(null) }
    var liveLinkSmoothing by remember { mutableStateOf(true) }
    var livePacketsSent by remember { mutableStateOf(0L) }

    DisposableEffect(Unit) {
        imuTracker.start()
        onDispose {
            imuTracker.stop()
            liveLink.close()
            voiceRecorder.stop()
        }
    }

    LaunchedEffect(activeScan?.scanId, activeScan?.plyFile?.absolutePath, activeScan?.pointCount) {
        val scan = activeScan
        if (scan == null) {
            activeCloud = null
            activeSplats = null
            return@LaunchedEffect
        }
        // Prefer trained Brush `.ply`, then real OpenCV SfM `init.ply`, then `scan.ply`
        val brushPly = File(scan.dir, ScanBuilder.BRUSH_PLY_NAME).takeIf { scan.plyFile.name == ScanBuilder.BRUSH_PLY_NAME && it.isFile }
        val initPly = File(scan.dir, ScanBuilder.INIT_PLY_NAME).takeIf { it.isFile }
        val splatSource = brushPly ?: initPly ?: scan.plyFile
        val splats = withContext(Dispatchers.IO) { ScanBuilder.loadFullSplats(splatSource) }
        val cloud = if (splats != null) {
            withContext(Dispatchers.IO) {
                val rgb = ByteArray(splats.count * 3) {
                    (splats.colors[it].coerceIn(0f, 1f) * 255f).toInt().toByte()
                }
                ScanCloudData(splats.positions, rgb)
            }
        } else {
            withContext(Dispatchers.IO) { ScanBuilder.loadScanCloud(splatSource) }
        }
        activeCloud = cloud
        activeSplats = splats
    }

    val onNewFaceFrame: (LiveFaceMetrics) -> Unit = { metrics ->
        liveMetrics = metrics
        if (liveLink.isStreaming) {
            val headRad = floatArrayOf(
                (metrics.yawDeg * PI / 180.0).toFloat(),
                (metrics.pitchDeg * PI / 180.0).toFloat(),
                (metrics.rollDeg * PI / 180.0).toFloat(),
            )
            liveLink.sendFrame(
                nowMs = SystemClock.uptimeMillis().toDouble(),
                rawArkit52 = metrics.arkit52,
                headYprRad = headRad,
                eyeLeftYpr = metrics.eyeLeftYpr,
                eyeRightYpr = metrics.eyeRightYpr,
                useSmoothing = liveLinkSmoothing,
                onSent = { count -> mainHandler.post { livePacketsSent = count } },
            )
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(colors.voidBg)
            .statusBarsPadding(),
    ) {
        Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
            when (activeTab) {
                CaptureTab.CAPTURE -> RealCaptureScreen(
                    hasCameraPerm = hasCameraPerm,
                    onRequestPerm = { permLauncher.launch(arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)) },
                    ceramic = ceramic,
                    onToggleTheme = onToggleTheme,
                    imuTracker = imuTracker,
                    signC2pa = signC2pa,
                    keepRawOffline = keepRawOffline,
                    onLiveFace = onNewFaceFrame,
                    onScanBuilt = { built ->
                        savedScans = ScanBuilder.loadAllScans(context)
                        activeScan = built
                        activeTab = CaptureTab.PREVIEW
                    },
                )
                CaptureTab.PREVIEW -> RealPreviewFxScreen(
                    scan = activeScan,
                    cloud = activeCloud,
                    splats = activeSplats,
                    ceramic = ceramic,
                    onGoCapture = { activeTab = CaptureTab.CAPTURE },
                    onExport = { activeTab = CaptureTab.EXPORT },
                    onScanUpdated = { updated ->
                        savedScans = ScanBuilder.loadAllScans(context)
                        activeScan = updated
                    },
                )
                CaptureTab.PLAY -> AvatarGamesScreen(
                    scan = activeScan,
                    cloud = activeCloud,
                    liveMetrics = liveMetrics,
                    hasAudioPerm = hasAudioPerm,
                    hasCameraPerm = hasCameraPerm,
                    syncClient = syncClient,
                    onLiveFace = onNewFaceFrame,
                    onEnsureCameraHost = { activeTab = CaptureTab.CAPTURE },
                )
                CaptureTab.STUDIO -> RealStudioScreen(
                    scans = savedScans,
                    activeScan = activeScan,
                    hasAudioPerm = hasAudioPerm,
                    voiceRecorder = voiceRecorder,
                    onRequestAudio = { permLauncher.launch(arrayOf(Manifest.permission.RECORD_AUDIO)) },
                    onSelectScan = { scan ->
                        activeScan = scan
                        activeTab = CaptureTab.PREVIEW
                    },
                    onScansChanged = { updatedActive ->
                        savedScans = ScanBuilder.loadAllScans(context)
                        activeScan = updatedActive ?: savedScans.firstOrNull()
                    },
                )
                CaptureTab.LIVE -> RealLiveLinkScreen(
                    hasCameraPerm = hasCameraPerm,
                    liveLink = liveLink,
                    liveMetrics = liveMetrics,
                    onLiveFace = onNewFaceFrame,
                    smoothing = liveLinkSmoothing,
                    onToggleSmoothing = { liveLinkSmoothing = it },
                    packetsSent = livePacketsSent,
                    onPacketsReset = { livePacketsSent = 0L },
                )
                CaptureTab.EXPORT -> RealExportTrustScreen(
                    scan = activeScan,
                    hasCameraPerm = hasCameraPerm,
                    syncClient = syncClient,
                    signC2pa = signC2pa,
                    onToggleC2pa = { signC2pa = it },
                    keepRawOffline = keepRawOffline,
                    onToggleOfflineRaw = { keepRawOffline = it },
                    onScanUpdated = { updated ->
                        savedScans = ScanBuilder.loadAllScans(context)
                        activeScan = updated
                        activeTab = CaptureTab.PREVIEW
                    },
                )
            }
        }

        HorizontalDivider(color = colors.hairline, thickness = 1.dp)
        val navView = LocalView.current
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .background(colors.chassis)
                .navigationBarsPadding()
                .heightIn(min = 64.dp)
                .padding(horizontal = 6.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.SpaceEvenly,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            CaptureTab.entries.forEach { tab ->
                val selected = tab == activeTab
                val tint by animateColorAsState(
                    targetValue = if (selected) colors.signal else colors.inkMuted,
                    animationSpec = tween(durationMillis = 160, easing = DetentEasing),
                    label = "tabTint",
                )
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .heightIn(min = 52.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .clickable {
                            if (activeTab != tab) {
                                navView.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                            }
                            activeTab = tab
                        }
                        .padding(vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center,
                ) {
                    Box(
                        modifier = Modifier
                            .clip(CircleShape)
                            .background(if (selected) colors.signalWash else Color.Transparent)
                            .padding(horizontal = 12.dp, vertical = 4.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        CaliperTabIcon(
                            tabKey = tab.name,
                            tint = tint,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                    Spacer(Modifier.height(2.dp))
                    Text(
                        text = tab.label,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                        letterSpacing = 0.2.sp,
                        fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Medium,
                        color = if (selected) colors.inkPrimary else colors.inkMuted,
                    )
                }
            }
        }
    }
}

@OptIn(ExperimentalCamera2Interop::class)
@Composable
private fun RealCaptureScreen(
    hasCameraPerm: Boolean,
    onRequestPerm: () -> Unit,
    ceramic: Boolean,
    onToggleTheme: () -> Unit,
    imuTracker: ImuTracker,
    signC2pa: Boolean,
    keepRawOffline: Boolean,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    onScanBuilt: (SavedScanSummary) -> Unit,
) {
    val context = LocalContext.current
    @Suppress("DEPRECATION")
    val lifecycleOwner = LocalLifecycleOwner.current
    val view = LocalView.current
    val scope = rememberCoroutineScope()
    val colors = LocalCaliperColors.current

    var captureMode by remember { mutableStateOf("orbit") } // "orbit" (rear camera 360°) | "selfie" (front masked head-turn)
    var useFront by remember { mutableStateOf(false) }
    var lockExposure by remember { mutableStateOf(false) }
    var afLocked by remember { mutableStateOf(false) }
    var softboxOn by remember { mutableStateOf(true) }
    var proMode by remember { mutableStateOf(false) }
    var autoSweep by remember { mutableStateOf(false) }
    var building by remember { mutableStateOf(false) }
    var buildPct by remember { mutableIntStateOf(0) }
    var buildStage by remember { mutableStateOf("Preparing neural matting & SfM…") }
    var buildError by remember { mutableStateOf<String?>(null) }
    var lastOrbitSnapMs by remember { mutableStateOf(0L) }
    var scriptRunning by remember { mutableStateOf(false) }
    var scriptCue by remember { mutableStateOf<String?>(null) }
    var scriptProgress by remember { mutableFloatStateOf(0f) }
    val expressionCaptures = remember { mutableStateMapOf<String, Pair<Bitmap, LongRange>>() }

    var qaHint by remember { mutableStateOf("Center your face inside the halo") }
    var qaSharpness by remember { mutableFloatStateOf(0f) }
    var qaSymmetry by remember { mutableFloatStateOf(1f) }
    var softboxLeft by remember { mutableFloatStateOf(0.35f) }
    var softboxRight by remember { mutableFloatStateOf(0.35f) }
    var lastFrameBitmap by remember { mutableStateOf<Bitmap?>(null) }
    var lastMetrics by remember { mutableStateOf<LiveFaceMetrics?>(null) }
    var lastExposure by remember { mutableFloatStateOf(128f) }
    var cameraFocalPx by remember { mutableStateOf<Float?>(null) }

    val capturedBins = remember { mutableStateMapOf<Int, CapturedBinFrame>() }
    val buildingRef = remember { AtomicBoolean(false) }
    val analyzerExecutor = remember { Executors.newSingleThreadExecutor() }
    val faceAnalyzer = remember { runCatching { FaceLandmarkAnalyzer(context) }.getOrNull() }

    LaunchedEffect(scriptRunning) {
        if (!scriptRunning) return@LaunchedEffect
        val startAll = SystemClock.uptimeMillis()
        val totalMs = EXPRESSION_MICRO_SCRIPT.sumOf { it.durationMs }.coerceAtLeast(1L)
        for (seg in EXPRESSION_MICRO_SCRIPT) {
            scriptCue = seg.cue
            view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
            val segStart = SystemClock.uptimeMillis()
            val segEnd = segStart + seg.durationMs
            while (SystemClock.uptimeMillis() < segEnd && scriptRunning) {
                scriptProgress = ((SystemClock.uptimeMillis() - startAll).toFloat() / totalMs).coerceIn(0f, 1f)
                delay(80L)
            }
            if (!scriptRunning) break
            lastFrameBitmap?.let { bmp ->
                expressionCaptures[seg.label] = bmp.copy(Bitmap.Config.ARGB_8888, false) to ((segStart - startAll)..(SystemClock.uptimeMillis() - startAll))
            }
        }
        scriptProgress = 1f
        scriptCue = if (expressionCaptures.isNotEmpty()) "Script complete (${expressionCaptures.size}/${EXPRESSION_MICRO_SCRIPT.size} poses saved)" else null
        scriptRunning = false
        view.performHapticFeedback(HapticFeedbackConstants.CONFIRM)
    }

    DisposableEffect(Unit) {
        onDispose {
            // Queue native close behind any in-flight frame analysis to prevent use-after-close crashes.
            analyzerExecutor.execute { faceAnalyzer?.close() }
            analyzerExecutor.shutdown()
            if (!buildingRef.get()) {
                lastFrameBitmap?.recycle()
                lastFrameBitmap = null
                capturedBins.values.forEach { it.bitmap.recycle() }
                capturedBins.clear()
                expressionCaptures.values.forEach { it.first.recycle() }
                expressionCaptures.clear()
            }
        }
    }

    Box(modifier = Modifier.fillMaxSize().background(colors.voidBg)) {
        if (!hasCameraPerm) {
            Column(
                modifier = Modifier.align(Alignment.Center).padding(28.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text("Camera permission required", color = colors.inkPrimary, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
                Text("ParaMe Capture uses your real camera and MediaPipe on-device to scan your face.", color = colors.inkSecondary, fontSize = 13.sp)
                Button(
                    onClick = onRequestPerm,
                    colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Text("Allow Camera & Mic", fontWeight = FontWeight.SemiBold)
                }
            }
        } else {
            // REAL CameraX Live PreviewView + ImageAnalysis
            val previewView = remember {
                PreviewView(context).apply {
                    implementationMode = PreviewView.ImplementationMode.COMPATIBLE
                    scaleType = PreviewView.ScaleType.FILL_CENTER
                }
            }

            DisposableEffect(useFront, lockExposure) {
                val providerFuture = ProcessCameraProvider.getInstance(context)
                val listener = Runnable {
                    runCatching {
                        val provider = providerFuture.get()
                        provider.unbindAll()

                        val previewBuilder = Preview.Builder()
                        if (lockExposure) {
                            val ext = Camera2Interop.Extender(previewBuilder)
                            ext.setCaptureRequestOption(CaptureRequest.CONTROL_AE_LOCK, true)
                            ext.setCaptureRequestOption(CaptureRequest.CONTROL_AWB_LOCK, true)
                        }
                        val preview = previewBuilder.build().also {
                            it.setSurfaceProvider(previewView.surfaceProvider)
                        }

                        val analysis = ImageAnalysis.Builder()
                            .setResolutionSelector(
                                ResolutionSelector.Builder()
                                    .setResolutionStrategy(
                                        ResolutionStrategy(
                                            android.util.Size(960, 1280),
                                            ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER,
                                        ),
                                    )
                                    .build(),
                            )
                            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                            .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                            .build()

                        var lastAnalyzeMs = 0L
                        analysis.setAnalyzer(analyzerExecutor) { image ->
                            try {
                                val now = SystemClock.uptimeMillis()
                                if (now - lastAnalyzeMs < 95L) return@setAnalyzer
                                lastAnalyzeMs = now

                                val rawBmp = image.toBitmap()
                                val upright = FaceLandmarkAnalyzer.rotateAndMirror(
                                    rawBmp,
                                    image.imageInfo.rotationDegrees,
                                    mirrorX = useFront,
                                )
                                if (rawBmp !== upright) rawBmp.recycle()

                                val metrics = faceAnalyzer?.analyze(upright)
                                val (rgbBytes, rw, rh) = FaceLandmarkAnalyzer.bitmapToRgbBytes(upright, maxDim = 180)
                                val scoreJson = ParameNative.scoreFrameQa(
                                    rgbBytes = rgbBytes,
                                    width = rw,
                                    height = rh,
                                    yawDeg = metrics?.yawDeg ?: 0f,
                                    pitchDeg = metrics?.pitchDeg ?: 0f,
                                    rollDeg = metrics?.rollDeg ?: 0f,
                                    eyeOpenness = metrics?.eyeOpenness ?: 0f,
                                )
                                val score = JSONObject(scoreJson)
                                val sharp = score.optDouble("sharpness", 0.0).toFloat()
                                val exp = score.optDouble("exposure", 128.0).toFloat()
                                val sym = score.optDouble("lr_symmetry_ratio", 1.0).toFloat()
                                val lBoost = score.optDouble("suggested_softbox_left_boost", 0.25).toFloat()
                                val rBoost = score.optDouble("suggested_softbox_right_boost", 0.25).toFloat()
                                val hint = when {
                                    captureMode == "orbit" && autoSweep -> "Orbit slowly around still subject (${capturedBins.size}/36 frames)"
                                    captureMode == "orbit" -> "Rear Orbit · tap vermilion shutter to sweep 360°"
                                    metrics == null -> "Move into frame — no face detected"
                                    else -> score.optString("hint", "Hold steady")
                                }

                                val frameCopyForUi = if (metrics != null || captureMode == "orbit") {
                                    upright.copy(Bitmap.Config.ARGB_8888, false)
                                } else {
                                    null
                                }
                                val isOrbitSnapDue = captureMode == "orbit" && (now - lastOrbitSnapMs >= 260L) && capturedBins.size < 36
                                val binCopyForSweep = if (
                                    autoSweep && sharp >= 40f && !buildingRef.get() &&
                                    ((captureMode == "orbit" && isOrbitSnapDue) || (captureMode == "selfie" && metrics != null))
                                ) {
                                    if (captureMode == "orbit") lastOrbitSnapMs = now
                                    upright.copy(Bitmap.Config.ARGB_8888, false)
                                } else {
                                    null
                                }
                                upright.recycle()

                                view.post {
                                    qaSharpness = sharp
                                    qaSymmetry = sym
                                    lastExposure = exp
                                    softboxLeft = lBoost.coerceIn(0.12f, 0.92f)
                                    softboxRight = rBoost.coerceIn(0.12f, 0.92f)
                                    qaHint = hint
                                    lastMetrics = metrics
                                    if (metrics != null) onLiveFace(metrics)
                                    if (frameCopyForUi != null) {
                                        val prevBmp = lastFrameBitmap
                                        lastFrameBitmap = frameCopyForUi
                                        prevBmp?.recycle()

                                        if (binCopyForSweep != null) {
                                            if (autoSweep && !buildingRef.get()) {
                                                if (captureMode == "orbit") {
                                                    val nextIdx = capturedBins.size
                                                    capturedBins[nextIdx] = CapturedBinFrame(
                                                        binIndex = nextIdx,
                                                        binLabel = "orbit_%02d".format(nextIdx),
                                                        bitmap = binCopyForSweep,
                                                        metrics = metrics,
                                                        sharpness = sharp,
                                                        exposure = exp,
                                                        symmetry = sym,
                                                        imuUp = imuTracker.currentUp(),
                                                    )
                                                    view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                                                } else if (metrics != null) {
                                                    val bin = angleBinIndex(metrics.yawDeg)
                                                    val existing = capturedBins[bin]
                                                    if (existing == null || sharp > existing.sharpness) {
                                                        capturedBins[bin] = CapturedBinFrame(
                                                            binIndex = bin,
                                                            binLabel = "y%+03d_p%+03d".format(metrics.yawDeg.roundToInt(), metrics.pitchDeg.roundToInt()),
                                                            bitmap = binCopyForSweep,
                                                            metrics = metrics,
                                                            sharpness = sharp,
                                                            exposure = exp,
                                                        symmetry = sym,
                                                        imuUp = imuTracker.currentUp(),
                                                    )
                                                    existing?.bitmap?.recycle()
                                                    if (existing == null) {
                                                        view.performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK)
                                                    }
                                                } else {
                                                    binCopyForSweep.recycle()
                                                }
                                                }
                                            } else {
                                                binCopyForSweep.recycle()
                                            }
                                        }
                                    } else {
                                        frameCopyForUi?.recycle()
                                        binCopyForSweep?.recycle()
                                    }
                                }
                            } catch (_: Throwable) {
                                // Keep camera stream alive on transient frame errors.
                            } finally {
                                image.close()
                            }
                        }

                        val selector = if (useFront) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
                        val camera = provider.bindToLifecycle(lifecycleOwner, selector, preview, analysis)
                        // Derive real lens focal length in pixels from Camera2 characteristics
                        runCatching {
                            val c2 = Camera2CameraInfo.from(camera.cameraInfo)
                            val focals = c2.getCameraCharacteristic(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)
                            val sensor = c2.getCameraCharacteristic(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)
                            if (focals != null && focals.isNotEmpty() && sensor != null && sensor.height > 0f) {
                                // In portrait upright analysis frames, sensor short edge corresponds to horizontal width
                                val shortSideMm = minOf(sensor.width, sensor.height)
                                val wEst = (lastFrameBitmap?.width ?: 960).toFloat()
                                cameraFocalPx = focals[0] / shortSideMm * wEst
                            }
                        }
                        if (lockExposure) {
                            val minFocusDist = runCatching {
                                Camera2CameraInfo.from(camera.cameraInfo)
                                    .getCameraCharacteristic(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE)
                            }.getOrNull() ?: 0f
                            if (minFocusDist > 0f) {
                                val factory = SurfaceOrientedMeteringPointFactory(1f, 1f)
                                val action = FocusMeteringAction.Builder(
                                    factory.createPoint(0.5f, 0.5f),
                                    FocusMeteringAction.FLAG_AF,
                                ).disableAutoCancel().build()
                                runCatching { camera.cameraControl.startFocusAndMetering(action) }
                                afLocked = true
                            } else {
                                afLocked = false
                            }
                        } else {
                            runCatching { camera.cameraControl.cancelFocusAndMetering() }
                            afLocked = false
                        }
                    }.onFailure { err ->
                        qaHint = "Camera error: ${err.message}"
                    }
                }
                providerFuture.addListener(listener, ContextCompat.getMainExecutor(context))
                onDispose {
                    runCatching { providerFuture.get().unbindAll() }
                }
            }

            AndroidView(
                factory = { previewView },
                modifier = Modifier.fillMaxSize(),
            )

            // Scrims for crisp readability over real video
            Box(
                modifier = Modifier.fillMaxWidth().height(110.dp).align(Alignment.TopCenter)
                    .background(Brush.verticalGradient(listOf(colors.voidBg.copy(alpha = 0.72f), Color.Transparent))),
            )
            Box(
                modifier = Modifier.fillMaxWidth().height(260.dp).align(Alignment.BottomCenter)
                    .background(Brush.verticalGradient(listOf(Color.Transparent, colors.voidBg.copy(alpha = 0.92f)))),
            )

            // Adaptive asymmetric screen softbox edges driven by real Rust L/R symmetry
            if (softboxOn) {
                Box(
                    modifier = Modifier.align(Alignment.CenterStart).width(16.dp).fillMaxSize()
                        .background(Brush.horizontalGradient(listOf(Color(0xFFFFF9EC).copy(alpha = softboxLeft), Color.Transparent))),
                )
                Box(
                    modifier = Modifier.align(Alignment.CenterEnd).width(16.dp).fillMaxSize()
                        .background(Brush.horizontalGradient(listOf(Color.Transparent, Color(0xFFFFF9EC).copy(alpha = softboxRight)))),
                )
            }

            // Subtle corner viewfinder reticle brackets framing the capture stage
            CaliperReticleBrackets(
                active = autoSweep || building,
                inset = 16.dp,
                tickLength = 18.dp,
                modifier = Modifier.padding(top = 56.dp, bottom = 152.dp),
            )

            // Real 16-tile elliptical Paint-the-Halo Dome
            Canvas(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(bottom = 148.dp, top = 56.dp)
                    .semantics { contentDescription = "${capturedBins.size} of $TOTAL_HALO_BINS real capture angles locked" },
            ) {
                val cx = size.width / 2f
                val cy = size.height / 2f
                val rx = size.minDimension * 0.38f
                val ry = size.minDimension * 0.44f
                drawOval(
                    color = colors.strong,
                    topLeft = Offset(cx - rx, cy - ry),
                    size = Size(rx * 2f, ry * 2f),
                    style = Stroke(width = 2f),
                )
                val currentYawBin = lastMetrics?.let { angleBinIndex(it.yawDeg) } ?: -1
                for (i in 0 until TOTAL_HALO_BINS) {
                    val a = ((i.toFloat() / TOTAL_HALO_BINS) * 360f - 90f) * (PI / 180.0)
                    val x = cx + (cos(a) * rx).toFloat()
                    val y = cy + (sin(a) * ry).toFloat()
                    val tx = (-sin(a) * rx).toFloat()
                    val ty = (cos(a) * ry).toFloat()
                    val deg = (atan2(ty, tx) * 180.0 / PI).toFloat()
                    val isDone = capturedBins.containsKey(i)
                    val isNow = i == currentYawBin
                    val tileColor = when {
                        isNow -> colors.signal
                        isDone -> colors.live
                        else -> colors.strong
                    }
                    val w = if (isNow) 58f else 42f
                    val h = if (isNow) 14f else 10f
                    rotate(degrees = deg, pivot = Offset(x, y)) {
                        drawRoundRect(
                            color = tileColor,
                            topLeft = Offset(x - w / 2f, y - h / 2f),
                            size = Size(w, h),
                            cornerRadius = CornerRadius(h / 2f, h / 2f),
                        )
                    }
                }
            }

            // Top bar controls
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 14.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Surface(
                    color = colors.chassis.copy(alpha = 0.88f),
                    shape = CircleShape,
                    modifier = Modifier.border(1.dp, colors.hairline, CircleShape).clickable { lockExposure = !lockExposure },
                ) {
                    Text(
                        text = "${if (useFront) "Front" else "Rear"} · ${when {
                            lockExposure && afLocked -> "AE/AWB/AF Locked"
                            lockExposure -> "AE/AWB Locked"
                            else -> "Auto Exp"
                        }}",
                        color = colors.inkPrimary,
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.Medium,
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp),
                    )
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ChipAction(if (proMode) "Pro" else "Simple") { proMode = !proMode }
                    ChipAction(if (captureMode == "orbit") "Orbit 360°" else "Selfie Masked") {
                        capturedBins.clear()
                        autoSweep = false
                        if (captureMode == "orbit") {
                            captureMode = "selfie"; useFront = true
                        } else {
                            captureMode = "orbit"; useFront = false
                        }
                    }
                    if (proMode) ChipAction(if (ceramic) "Ceramic" else "Obsidian", onToggleTheme)
                }
            }

            // Bottom thumb zone
            Column(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp, vertical = 16.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Surface(
                    color = colors.voidBg.copy(alpha = 0.78f),
                    shape = CircleShape,
                    modifier = Modifier.border(1.dp, colors.hairline, CircleShape),
                ) {
                    Text(
                        text = when {
                            building -> "$buildStage ($buildPct%)"
                            scriptRunning && scriptCue != null -> scriptCue!!
                            else -> qaHint
                        },
                        color = if (scriptRunning || building) colors.signal else colors.inkPrimary,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 6.dp),
                    )
                }
                if (building) {
                    Spacer(Modifier.height(8.dp))
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(colors.chassis.copy(alpha = 0.92f))
                            .border(1.dp, colors.strong, RoundedCornerShape(10.dp))
                            .padding(horizontal = 12.dp, vertical = 9.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(buildStage, color = colors.inkPrimary, fontSize = 11.5.sp, fontWeight = FontWeight.Medium)
                            Text("$buildPct%", color = colors.signal, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold)
                        }
                        Box(modifier = Modifier.fillMaxWidth().height(5.dp).clip(CircleShape).background(colors.well)) {
                            Box(modifier = Modifier.fillMaxWidth((buildPct / 100f).coerceIn(0f, 1f)).height(5.dp).clip(CircleShape).background(colors.signal))
                        }
                    }
                } else if (scriptRunning) {
                    Spacer(Modifier.height(6.dp))
                    Box(modifier = Modifier.fillMaxWidth().height(5.dp).clip(CircleShape).background(colors.well)) {
                        Box(modifier = Modifier.fillMaxWidth(scriptProgress).height(5.dp).background(colors.signal))
                    }
                } else if (expressionCaptures.isNotEmpty()) {
                    Spacer(Modifier.height(2.dp))
                    Text("${expressionCaptures.size}/${EXPRESSION_MICRO_SCRIPT.size} expression poses ready", color = colors.live, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                }
                if (proMode) {
                    Spacer(Modifier.height(8.dp))
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        CaliperTelemetryPill(
                            label = "SHP",
                            value = "${qaSharpness.toInt()}",
                            accent = if (qaSharpness >= 40f) colors.live else colors.warn,
                        )
                        CaliperTelemetryPill(
                            label = "SYM",
                            value = "%.2f".format(qaSymmetry),
                            accent = if (qaSymmetry in 0.72f..1.38f) colors.live else colors.warn,
                        )
                        CaliperTelemetryPill(
                            label = "EXP",
                            value = "${lastExposure.toInt()}",
                        )
                        CaliperTelemetryPill(
                            label = if (captureMode == "orbit") "FRM" else "BIN",
                            value = if (captureMode == "orbit") "${capturedBins.size}/36" else "${capturedBins.size}/$TOTAL_HALO_BINS",
                            accent = if (capturedBins.size >= 3) colors.live else colors.inkPrimary,
                        )
                    }
                }
                buildError?.let {
                    Spacer(Modifier.height(4.dp))
                    Text(it, color = colors.signal, fontSize = 11.5.sp)
                }
                Spacer(Modifier.height(14.dp))
                Box(
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Row(
                        modifier = Modifier.align(Alignment.CenterStart),
                        horizontalArrangement = Arrangement.spacedBy(5.dp),
                    ) {
                        OutlinedButton(
                            onClick = { useFront = !useFront },
                            contentPadding = PaddingValues(horizontal = 11.dp, vertical = 0.dp),
                            modifier = Modifier.heightIn(min = 46.dp),
                            shape = RoundedCornerShape(10.dp),
                        ) {
                            Text(if (useFront) "Rear" else "Front", color = colors.inkPrimary, fontSize = 11.5.sp)
                        }
                        OutlinedButton(
                            enabled = !building,
                            onClick = {
                                if (!scriptRunning) {
                                    expressionCaptures.clear()
                                    scriptProgress = 0f
                                    scriptRunning = true
                                } else {
                                    scriptRunning = false
                                    scriptCue = null
                                }
                            },
                            contentPadding = PaddingValues(horizontal = 11.dp, vertical = 0.dp),
                            modifier = Modifier.heightIn(min = 46.dp),
                            shape = RoundedCornerShape(10.dp),
                        ) {
                            Text(if (scriptRunning) "Stop" else "Script", color = if (scriptRunning) colors.signal else colors.inkPrimary, fontSize = 11.5.sp)
                        }
                    }

                    // Physical vermilion shutter: toggles Auto-Sweep AND force-captures current frame
                    val pulseTransition = rememberInfiniteTransition(label = "shutterPulse")
                    val pulseScale by pulseTransition.animateFloat(
                        initialValue = 1f,
                        targetValue = if (autoSweep) 1.07f else 1f,
                        animationSpec = infiniteRepeatable(tween(750), RepeatMode.Reverse),
                        label = "shutterScale",
                    )
                    Box(
                        modifier = Modifier
                            .align(Alignment.Center)
                            .size(64.dp)
                            .scale(if (autoSweep) pulseScale else 1f)
                            .border(2.dp, if (autoSweep) colors.signal else colors.inkPrimary, CircleShape)
                            .padding(6.dp)
                            .clip(if (autoSweep) RoundedCornerShape(10.dp) else CircleShape)
                            .background(colors.signal)
                            .clickable(enabled = !building) {
                                val bmp = lastFrameBitmap
                                val m = lastMetrics
                                if (bmp != null && (captureMode == "orbit" || m != null)) {
                                    if (captureMode == "orbit") {
                                        val nextIdx = capturedBins.size
                                        capturedBins[nextIdx] = CapturedBinFrame(
                                            binIndex = nextIdx,
                                            binLabel = "orbit_%02d".format(nextIdx),
                                            bitmap = bmp.copy(Bitmap.Config.ARGB_8888, false),
                                            metrics = m,
                                            sharpness = qaSharpness,
                                            exposure = lastExposure,
                                            symmetry = qaSymmetry,
                                            imuUp = imuTracker.currentUp(),
                                        )
                                    } else if (m != null) {
                                        val bin = angleBinIndex(m.yawDeg)
                                        val existing = capturedBins[bin]
                                        capturedBins[bin] = CapturedBinFrame(
                                            binIndex = bin,
                                            binLabel = "y%+03d_p%+03d".format(m.yawDeg.roundToInt(), m.pitchDeg.roundToInt()),
                                            bitmap = bmp.copy(Bitmap.Config.ARGB_8888, false),
                                            metrics = m,
                                            sharpness = qaSharpness,
                                            exposure = lastExposure,
                                            symmetry = qaSymmetry,
                                            imuUp = imuTracker.currentUp(),
                                        )
                                        existing?.bitmap?.recycle()
                                    }
                                }
                                autoSweep = !autoSweep
                                if (autoSweep && !lockExposure) lockExposure = true
                                view.performHapticFeedback(HapticFeedbackConstants.CONFIRM)
                            }
                            .semantics { contentDescription = "Capture frame and toggle sweep" },
                    )

                    if (capturedBins.isNotEmpty()) {
                        Button(
                            enabled = !building && capturedBins.size >= 3,
                            onClick = {
                                autoSweep = false
                                building = true
                                buildingRef.set(true)
                                buildError = null
                                val snapshot = capturedBins.values.sortedBy { it.binIndex }
                                val exprSnapshot = expressionCaptures.toMap()
                                val modeSnapshot = captureMode
                                val mainH = Handler(Looper.getMainLooper())
                                buildPct = 2
                                buildStage = "Starting neural matting & OpenCV SfM…"
                                scope.launch {
                                    val res = withContext(Dispatchers.IO) {
                                        runCatching {
                                            ScanBuilder.buildFromFrames(
                                                context = context,
                                                frames = snapshot,
                                                lookName = "${if (modeSnapshot == "orbit") "Orbit" else "Selfie"} ${SimpleDateFormat("MMM d HH:mm", Locale.getDefault()).format(Date())}",
                                                keepRawOffline = keepRawOffline,
                                                signC2pa = signC2pa,
                                                captureMode = modeSnapshot,
                                                expressionCaptures = exprSnapshot,
                                                focalLengthHintPx = cameraFocalPx,
                                                onProgress = { pct, stage ->
                                                    mainH.post { buildPct = pct; buildStage = stage }
                                                },
                                            )
                                        }
                                    }
                                    building = false
                                    buildingRef.set(false)
                                    res.onSuccess { built ->
                                        snapshot.forEach { it.bitmap.recycle() }
                                        exprSnapshot.values.forEach { it.first.recycle() }
                                        capturedBins.clear()
                                        expressionCaptures.clear()
                                        scriptCue = null
                                        onScanBuilt(built)
                                    }.onFailure { err ->
                                        buildError = err.message ?: "Scan build failed"
                                    }
                                }
                            },
                            modifier = Modifier.align(Alignment.CenterEnd).heightIn(min = 48.dp),
                            shape = RoundedCornerShape(10.dp),
                            colors = ButtonDefaults.buttonColors(containerColor = colors.live, contentColor = Color(0xFF0B0B0A)),
                        ) {
                            if (building) CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp, color = Color(0xFF0B0B0A))
                            else Text("Build", fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                        }
                    } else {
                        OutlinedButton(
                            onClick = { capturedBins.clear(); autoSweep = false },
                            modifier = Modifier.align(Alignment.CenterEnd).heightIn(min = 48.dp),
                            shape = RoundedCornerShape(10.dp),
                        ) {
                            Text("Reset", color = colors.inkPrimary, fontSize = 12.sp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun RealPreviewFxScreen(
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

@Composable
private fun RealStudioScreen(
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

@Composable
private fun RealLiveLinkScreen(
    hasCameraPerm: Boolean,
    liveLink: LiveLinkStreamer,
    liveMetrics: LiveFaceMetrics?,
    onLiveFace: (LiveFaceMetrics) -> Unit,
    smoothing: Boolean,
    onToggleSmoothing: (Boolean) -> Unit,
    packetsSent: Long,
    onPacketsReset: () -> Unit,
) {
    val context = LocalContext.current
    val mainHandler = remember { Handler(Looper.getMainLooper()) }
    val colors = LocalCaliperColors.current
    val scope = rememberCoroutineScope()
    var proto by remember { mutableStateOf("unreal") }
    var host by remember { mutableStateOf("") }
    var portStr by remember { mutableStateOf("11111") }
    var streaming by remember { mutableStateOf(liveLink.isStreaming) }
    var starting by remember { mutableStateOf(false) }
    var errorMsg by remember { mutableStateOf<String?>(null) }
    var discovered by remember { mutableStateOf<List<DiscoveredLiveReceiver>>(emptyList()) }

    DisposableEffect(Unit) {
        val browser = LiveLinkMdnsBrowser(context) { list ->
            mainHandler.post { discovered = list }
        }
        browser.start()
        onDispose { browser.stop() }
    }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.Top,
        ) {
            Column(modifier = Modifier.weight(1f).padding(end = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("Live Link", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                    CaliperStatusPill(
                        label = if (streaming) "LIVE UDP" else "IDLE",
                        dotColor = if (streaming) colors.live else colors.inkMuted,
                    )
                }
                Text("Streams MediaPipe ARKit-52 tracking smoothed by Rust twin-core.", color = colors.inkSecondary, fontSize = 12.5.sp)
            }
            LiveFaceTrackerPip(
                hasCameraPerm = hasCameraPerm,
                onMetrics = onLiveFace,
            )
        }

        Row(
            modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(colors.chassis).border(1.dp, colors.hairline, RoundedCornerShape(10.dp)).padding(4.dp),
        ) {
            listOf("unreal" to "Unreal 61 UDP", "vmc" to "VMC / VTube OSC").forEach { (id, label) ->
                val active = proto == id
                Box(
                    modifier = Modifier.weight(1f).heightIn(min = 42.dp).clip(RoundedCornerShape(7.dp))
                        .background(if (active) colors.raised else Color.Transparent)
                        .clickable { proto = id; portStr = if (id == "unreal") "11111" else "39539" },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(label, color = if (active) colors.inkPrimary else colors.inkSecondary, fontSize = 12.sp)
                }
            }
        }

        OutlinedTextField(
            value = host,
            onValueChange = { host = it },
            label = { Text("Receiver IP / hostname") },
            placeholder = { Text("Enter LAN host or pick mDNS above") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = portStr,
            onValueChange = { portStr = it },
            label = { Text("UDP Port") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )

        if (discovered.isNotEmpty()) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("DISCOVERED ON LAN (mDNS)", color = colors.inkSecondary, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                discovered.forEach { rx ->
                    Row(
                        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(colors.chassis)
                            .border(1.dp, colors.hairline, RoundedCornerShape(10.dp))
                            .clickable {
                                host = rx.host
                                portStr = rx.port.toString()
                                proto = rx.protocol
                            }
                            .padding(horizontal = 12.dp, vertical = 10.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(rx.name, color = colors.inkPrimary, fontSize = 12.5.sp, fontWeight = FontWeight.Medium)
                        Text("${rx.host}:${rx.port}", color = colors.live, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                    }
                }
            }
        } else {
            Text("Searching LAN via mDNS (_livelink._udp, _osc._udp, _vmc._udp)…", color = colors.inkMuted, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
        }

        ToggleRow("60 Hz twin-core smoothing", "Reduces landmark jitter before UDP send", smoothing, onToggleSmoothing)

        // Live ARKit-52 telemetry micro-bars (indices verified against FaceLandmarkAnalyzer.ARKIT_52_NAMES)
        val bs = liveMetrics?.arkit52
        val jawVal = bs?.getOrNull(24) ?: 0f
        val smileVal = if (bs != null && bs.size > 44) (bs[43] + bs[44]) * 0.5f else 0f
        val blinkVal = if (bs != null && bs.size > 9) (bs[8] + bs[9]) * 0.5f else 0f
        val browVal = bs?.getOrNull(2) ?: 0f
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CaliperBlendshapeBar("jawOpen", jawVal, Modifier.weight(1f))
                CaliperBlendshapeBar("smile", smileVal, Modifier.weight(1f))
            }
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CaliperBlendshapeBar("blink", blinkVal, Modifier.weight(1f))
                CaliperBlendshapeBar("browInnerUp", browVal, Modifier.weight(1f))
            }
        }
        OutlinedButton(
            onClick = { liveMetrics?.let { ParameNative.zeroNeutral(it.arkit52) } },
            modifier = Modifier.fillMaxWidth().heightIn(min = 44.dp),
            shape = RoundedCornerShape(10.dp),
        ) {
            Text("Zero neutral pose", color = colors.inkPrimary, fontSize = 12.5.sp)
        }

        if (!hasCameraPerm) {
            Text("Enable Camera permission to drive live tracking.", color = colors.warn, fontSize = 12.sp)
        }
        (errorMsg ?: liveLink.lastError)?.let { Text(it, color = colors.signal, fontSize = 12.sp) }

        Text(
            text = if (streaming) "Streaming · $packetsSent packets sent" else "Idle · Tap Start UDP stream to broadcast",
            color = if (streaming) colors.live else colors.inkSecondary,
            fontSize = 11.5.sp,
            fontFamily = FontFamily.Monospace,
        )
        Button(
            enabled = !starting,
            onClick = {
                errorMsg = null
                if (!streaming) {
                    val targetPort = portStr.trim().toIntOrNull()
                    if (targetPort == null || targetPort !in 1..65535) {
                        errorMsg = "Enter a valid UDP port (1–65535)"
                        return@Button
                    }
                    starting = true
                    val targetHost = host
                    val targetProto = proto
                    scope.launch {
                        val res = withContext(Dispatchers.IO) {
                            runCatching { liveLink.start(targetHost, targetPort, targetProto) }
                        }
                        starting = false
                        res.onSuccess {
                            onPacketsReset()
                            streaming = true
                        }.onFailure { errorMsg = it.message ?: "Failed to start UDP stream" }
                    }
                } else {
                    liveLink.stop()
                    streaming = false
                }
            },
            modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
            shape = RoundedCornerShape(12.dp),
            colors = ButtonDefaults.buttonColors(
                containerColor = if (streaming) colors.well else colors.signal,
                contentColor = if (streaming) colors.inkPrimary else colors.signalInk,
            ),
        ) {
            Text(if (streaming) "Stop UDP stream" else "Start UDP stream", fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
private fun RealExportTrustScreen(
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

        // Pocket 3D Director Mode storyboard generator & share
        var selectedRig by remember { mutableStateOf(app.parame.capture.studio.DirectorRig.ORBIT) }
        var selectedBackdropIdx by remember { mutableIntStateOf(0) }
        if (scan != null) {
            HorizontalDivider(color = colors.hairline)
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Pocket 3D Director Mode", color = colors.inkPrimary, fontSize = 16.sp, fontWeight = FontWeight.Bold)
                Text("Choose a virtual camera rig + starter scene backdrop to export a 30-frame storyboard.", color = colors.inkSecondary, fontSize = 11.5.sp)
                Row(modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    app.parame.capture.studio.DirectorRig.entries.forEach { rig ->
                        val active = rig == selectedRig
                        Box(
                            modifier = Modifier
                                .clip(RoundedCornerShape(8.dp))
                                .background(if (active) colors.signal else colors.chassis)
                                .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                                .clickable { selectedRig = rig }
                                .padding(horizontal = 10.dp, vertical = 7.dp),
                        ) {
                            Text(rig.label, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = if (active) colors.signalInk else colors.inkSecondary)
                        }
                    }
                }
                Row(modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    app.parame.capture.studio.DirectorRigEngine.STARTER_BACKDROPS.forEachIndexed { idx, (name, _) ->
                        val active = idx == selectedBackdropIdx
                        Box(
                            modifier = Modifier
                                .clip(RoundedCornerShape(8.dp))
                                .background(if (active) colors.raised else colors.chassis)
                                .border(1.dp, if (active) colors.oxide else colors.hairline, RoundedCornerShape(8.dp))
                                .clickable { selectedBackdropIdx = idx }
                                .padding(horizontal = 10.dp, vertical = 6.dp),
                        ) {
                            Text(name, fontSize = 10.5.sp, color = if (active) colors.inkPrimary else colors.inkSecondary)
                        }
                    }
                }
                OutlinedButton(
                    onClick = {
                        val poses = app.parame.capture.studio.DirectorRigEngine.generateStoryboard(selectedRig, frameCount = 30)
                        val arr = org.json.JSONArray()
                        poses.forEach { p ->
                            arr.put(
                                JSONObject()
                                    .put("t", p.tNorm)
                                    .put("yaw_deg", p.yawDeg)
                                    .put("pitch_deg", p.pitchDeg)
                                    .put("dist_m", p.distanceMeters)
                                    .put("fov_deg", p.fovDeg)
                                    .put("bokeh", p.bokehBlur)
                            )
                        }
                        val payload = JSONObject()
                            .put("scan_id", scan.scanId)
                            .put("rig", selectedRig.name)
                            .put("backdrop", app.parame.capture.studio.DirectorRigEngine.STARTER_BACKDROPS[selectedBackdropIdx].first)
                            .put("keyframes", arr)
                            .toString(2)
                        val outFile = File(scan.dir, "director_storyboard.json").apply { writeText(payload) }
                        shareFile(context, outFile, "application/json")
                    },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("Export Director Storyboard (${selectedRig.label} · 30f)", fontSize = 12.sp)
                }
            }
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
            text = "ParaMe Capture v${BuildConfig.VERSION_NAME} · MIT/Apache-2.0 on-device core",
            color = colors.inkMuted,
            fontSize = 10.5.sp,
            fontFamily = FontFamily.Monospace,
        )
    }
}

@Composable
private fun ChipAction(label: String, onClick: () -> Unit) {
    val colors = LocalCaliperColors.current
    Surface(
        color = colors.chassis.copy(alpha = 0.88f),
        shape = CircleShape,
        modifier = Modifier.border(1.dp, colors.hairline, CircleShape).clickable(onClick = onClick),
    ) {
        Text(label, color = colors.inkPrimary, fontSize = 11.5.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp))
    }
}

@Composable
private fun ShareRow(title: String, subtitle: String, meta: String, onClick: () -> Unit) {
    val colors = LocalCaliperColors.current
    Row(
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(colors.chassis)
            .border(1.dp, colors.hairline, RoundedCornerShape(12.dp)).clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(title, color = colors.inkPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
            Text(subtitle, color = colors.inkSecondary, fontSize = 11.5.sp)
        }
        Text(meta, color = colors.signal, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)
    }
}

@Composable
private fun SettingRow(title: String, subtitle: String, meta: String) {
    val colors = LocalCaliperColors.current
    Row(
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(colors.chassis)
            .border(1.dp, colors.hairline, RoundedCornerShape(12.dp)).padding(horizontal = 14.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(title, color = colors.inkPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
            Text(subtitle, color = colors.inkSecondary, fontSize = 11.5.sp)
        }
        Text(meta, color = colors.inkSecondary, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)
    }
}

@Composable
private fun SettingRowMini(left: String, right: String) {
    val colors = LocalCaliperColors.current
    Row(
        modifier = Modifier.clip(RoundedCornerShape(10.dp)).background(colors.chassis)
            .border(1.dp, colors.hairline, RoundedCornerShape(10.dp)).padding(horizontal = 12.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(left, color = colors.inkPrimary, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)
        Text(right, color = colors.inkSecondary, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)
    }
}

@Composable
private fun ToggleRow(title: String, subtitle: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    val colors = LocalCaliperColors.current
    Row(
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(colors.chassis)
            .border(1.dp, colors.hairline, RoundedCornerShape(12.dp)).padding(horizontal = 14.dp, vertical = 10.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(title, color = colors.inkPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
            Text(subtitle, color = colors.inkSecondary, fontSize = 11.5.sp)
        }
        Switch(
            checked = checked,
            onCheckedChange = onChange,
            colors = SwitchDefaults.colors(checkedTrackColor = colors.signal, checkedThumbColor = colors.signalInk),
        )
    }
}
