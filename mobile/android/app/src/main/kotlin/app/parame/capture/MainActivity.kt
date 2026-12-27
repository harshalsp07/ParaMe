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
import app.parame.capture.ui.screens.RealCaptureScreen
import app.parame.capture.ui.screens.RealExportTrustScreen
import app.parame.capture.ui.screens.RealLiveLinkScreen
import app.parame.capture.ui.screens.RealPreviewFxScreen
import app.parame.capture.ui.screens.RealStudioScreen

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

