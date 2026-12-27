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
fun RealLiveLinkScreen(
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

