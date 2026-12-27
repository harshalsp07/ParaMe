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

@OptIn(ExperimentalCamera2Interop::class)
@Composable
fun RealCaptureScreen(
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

