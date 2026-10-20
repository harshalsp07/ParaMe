package app.parame.capture.sync

import android.view.HapticFeedbackConstants
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import app.parame.capture.ui.theme.LocalCaliperColors
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.MultiFormatReader
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.HybridBinarizer
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Real offline CameraX + ZXing QR code scanner for instant 1-scan ParaMe pairing.
 */
@Composable
fun QrScannerOverlay(
    onScanned: (ParsedPairQr) -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val view = LocalView.current
    val colors = LocalCaliperColors.current
    val executor = remember { Executors.newSingleThreadExecutor() }
    val locked = remember { AtomicBoolean(false) }
    var statusText by remember { mutableStateOf("Point at the QR code on ParaMe Web → Face Studio") }

    val reader = remember {
        MultiFormatReader().apply {
            setHints(mapOf(DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE)))
        }
    }

    val previewView = remember {
        PreviewView(context).apply {
            implementationMode = PreviewView.ImplementationMode.COMPATIBLE
            scaleType = PreviewView.ScaleType.FILL_CENTER
        }
    }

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
                analysis.setAnalyzer(executor) { image ->
                    var bmp: android.graphics.Bitmap? = null
                    try {
                        if (locked.get()) return@setAnalyzer
                        bmp = image.toBitmap()
                        val w = bmp.width
                        val h = bmp.height
                        val pixels = IntArray(w * h)
                        bmp.getPixels(pixels, 0, w, 0, 0, w, h)
                        bmp.recycle()
                        bmp = null

                        val source = RGBLuminanceSource(w, h, pixels)
                        val bin = BinaryBitmap(HybridBinarizer(source))
                        val decoded = runCatching { reader.decodeWithState(bin) }.getOrNull()
                        reader.reset()
                        if (decoded != null) {
                            val parsed = QrPairParser.parse(decoded.text)
                            if (parsed != null && locked.compareAndSet(false, true)) {
                                view.post {
                                    view.performHapticFeedback(HapticFeedbackConstants.CONFIRM)
                                    onScanned(parsed)
                                }
                            } else if (parsed == null) {
                                view.post { statusText = "QR detected — not a ParaMe pairing code" }
                            }
                        }
                    } catch (_: Throwable) {
                        // Keep camera QR scanner alive on transient frame errors.
                    } finally {
                        bmp?.recycle()
                        image.close()
                    }
                }
                provider.bindToLifecycle(lifecycleOwner, CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
            }.onFailure { err ->
                statusText = "Scanner error: ${err.message}"
            }
        }, ContextCompat.getMainExecutor(context))

        onDispose {
            runCatching { future.get().unbindAll() }
            executor.shutdown()
        }
    }

    Box(modifier = Modifier.fillMaxSize().background(Color.Black)) {
        AndroidView(factory = { previewView }, modifier = Modifier.fillMaxSize())

        // CALIPER reticle corner brackets
        Canvas(modifier = Modifier.size(230.dp).align(Alignment.Center)) {
            val l = 34f
            val sw = 5f
            val c = colors.signal
            // TL
            drawLine(c, Offset(0f, 0f), Offset(l, 0f), sw, StrokeCap.Round)
            drawLine(c, Offset(0f, 0f), Offset(0f, l), sw, StrokeCap.Round)
            // TR
            drawLine(c, Offset(size.width, 0f), Offset(size.width - l, 0f), sw, StrokeCap.Round)
            drawLine(c, Offset(size.width, 0f), Offset(size.width, l), sw, StrokeCap.Round)
            // BL
            drawLine(c, Offset(0f, size.height), Offset(l, size.height), sw, StrokeCap.Round)
            drawLine(c, Offset(0f, size.height), Offset(0f, size.height - l), sw, StrokeCap.Round)
            // BR
            drawLine(c, Offset(size.width, size.height), Offset(size.width - l, size.height), sw, StrokeCap.Round)
            drawLine(c, Offset(size.width, size.height), Offset(size.width, size.height - l), sw, StrokeCap.Round)
        }

        Row(
            modifier = Modifier.fillMaxWidth().padding(18.dp).align(Alignment.TopCenter),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Surface(color = colors.chassis.copy(alpha = 0.88f), shape = CircleShape, modifier = Modifier.border(1.dp, colors.hairline, CircleShape)) {
                Text("Scan ParaMe QR", color = colors.inkPrimary, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp))
            }
            Surface(color = colors.chassis.copy(alpha = 0.88f), shape = CircleShape, modifier = Modifier.border(1.dp, colors.strong, CircleShape).clickable(onClick = onClose)) {
                Text("Close", color = colors.inkPrimary, fontSize = 13.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp))
            }
        }

        Box(
            modifier = Modifier.align(Alignment.BottomCenter).fillMaxWidth().height(120.dp)
                .background(colors.voidBg.copy(alpha = 0.82f)).padding(20.dp),
            contentAlignment = Alignment.Center,
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(statusText, color = colors.inkPrimary, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
                Text("Accepts parame://pair QR, JSON, or 6-digit code", color = colors.inkSecondary, fontSize = 11.5.sp)
            }
        }
    }
}
