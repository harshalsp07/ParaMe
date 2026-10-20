package app.parame.capture.capture

import android.os.SystemClock
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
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
import app.parame.capture.ui.theme.LocalCaliperColors
import java.util.concurrent.Executors

/**
 * Compact reusable front-camera CameraX + MediaPipe tracker PiP (96x128dp).
 * Used on `Live`, `Play -> Don't Blink`, and `Play -> Expr Blitz` so real
 * face tracking stays active without switching back to the `Scan` tab.
 *
 * Each tab unmounts before the next mounts, keeping a single ProcessCameraProvider active.
 */
@Composable
fun LiveFaceTrackerPip(
    hasCameraPerm: Boolean,
    onMetrics: (LiveFaceMetrics) -> Unit,
    modifier: Modifier = Modifier,
    enabledInitially: Boolean = true,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val view = LocalView.current
    val colors = LocalCaliperColors.current
    val latestOnMetrics by rememberUpdatedState(onMetrics)

    var trackingOn by remember { mutableStateOf(enabledInitially && hasCameraPerm) }
    var faceLocked by remember { mutableStateOf(false) }

    val previewView = remember {
        PreviewView(context).apply {
            implementationMode = PreviewView.ImplementationMode.COMPATIBLE
            scaleType = PreviewView.ScaleType.FILL_CENTER
        }
    }

    if (trackingOn && hasCameraPerm) {
        val analyzerExecutor = remember { Executors.newSingleThreadExecutor() }
        val faceAnalyzer = remember { runCatching { FaceLandmarkAnalyzer(context) }.getOrNull() }

        DisposableEffect(Unit) {
            val future = ProcessCameraProvider.getInstance(context)
            future.addListener({
                runCatching {
                    val provider = future.get()
                    provider.unbindAll()

                    val preview = Preview.Builder().build().also {
                        it.setSurfaceProvider(previewView.surfaceProvider)
                    }
                    val analysis = ImageAnalysis.Builder()
                        .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                        .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                        .build()

                    var lastAnalyzeMs = 0L
                    analysis.setAnalyzer(analyzerExecutor) { image ->
                        try {
                            val now = SystemClock.uptimeMillis()
                            if (now - lastAnalyzeMs < 85L) return@setAnalyzer
                            lastAnalyzeMs = now

                            val rawBmp = image.toBitmap()
                            val upright = FaceLandmarkAnalyzer.rotateAndMirror(
                                rawBmp,
                                image.imageInfo.rotationDegrees,
                                mirrorX = true,
                            )
                            if (rawBmp !== upright) rawBmp.recycle()

                            val metrics = faceAnalyzer?.analyze(upright)
                            upright.recycle()

                            view.post {
                                faceLocked = metrics != null
                                if (metrics != null) latestOnMetrics(metrics)
                            }
                        } catch (_: Throwable) {
                            // Ignore transient frame errors to keep tracking alive.
                        } finally {
                            image.close()
                        }
                    }

                    provider.bindToLifecycle(
                        lifecycleOwner,
                        CameraSelector.DEFAULT_FRONT_CAMERA,
                        preview,
                        analysis,
                    )
                }.onFailure {
                    faceLocked = false
                }
            }, ContextCompat.getMainExecutor(context))

            onDispose {
                runCatching { future.get().unbindAll() }
                analyzerExecutor.execute { faceAnalyzer?.close() }
                analyzerExecutor.shutdown()
                faceLocked = false
            }
        }
    }

    Box(
        modifier = modifier
            .size(width = 92.dp, height = 122.dp)
            .clip(RoundedCornerShape(12.dp))
            .background(colors.well)
            .border(
                width = 1.dp,
                color = if (trackingOn && faceLocked) colors.live else colors.hairline,
                shape = RoundedCornerShape(12.dp),
            )
            .clickable(enabled = hasCameraPerm) { trackingOn = !trackingOn }
            .semantics {
                contentDescription = if (trackingOn) "Live face tracker on; tap to pause" else "Live face tracker paused; tap to start"
            },
    ) {
        if (trackingOn && hasCameraPerm) {
            AndroidView(
                factory = { previewView },
                modifier = Modifier.fillMaxSize(),
            )
            Box(
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .padding(6.dp)
                    .size(8.dp)
                    .clip(CircleShape)
                    .background(if (faceLocked) colors.live else colors.signal),
            )
            Text(
                text = if (faceLocked) "LIVE" else "SCAN",
                color = colors.inkPrimary,
                fontSize = 8.5.sp,
                fontWeight = FontWeight.SemiBold,
                fontFamily = FontFamily.Monospace,
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(bottom = 5.dp)
                    .clip(RoundedCornerShape(4.dp))
                    .background(colors.voidBg.copy(alpha = 0.72f))
                    .padding(horizontal = 5.dp, vertical = 1.dp),
            )
        } else {
            Text(
                text = if (!hasCameraPerm) "NO CAM" else "CAM OFF",
                color = colors.inkMuted,
                fontSize = 9.sp,
                fontWeight = FontWeight.Medium,
                fontFamily = FontFamily.Monospace,
                modifier = Modifier.align(Alignment.Center),
            )
        }
    }
}
