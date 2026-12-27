package app.parame.capture.studio

import android.net.Uri
import android.widget.MediaController
import android.widget.VideoView
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import app.parame.capture.capture.ReelExporter
import app.parame.capture.capture.SavedScanSummary
import app.parame.capture.capture.ScanBuilder
import app.parame.capture.capture.ScanMediaExporter
import app.parame.capture.capture.SceneLightPreset
import app.parame.capture.ui.theme.LocalCaliperColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Extracted Pocket 3D Director Mode controls supporting both JSON storyboard export
 * and on-device H.264 `.mp4` camera-rig rendering via [ReelExporter.exportDirectorReelMp4].
 */
@Composable
fun DirectorModeSection(
    scan: SavedScanSummary,
    onShareFile: (File, String) -> Unit,
) {
    val colors = LocalCaliperColors.current
    val scope = rememberCoroutineScope()
    var selectedRig by remember { mutableStateOf(DirectorRig.ORBIT) }
    var selectedBackdropIdx by remember { mutableIntStateOf(0) }
    var selectedFx by remember { mutableStateOf(ScanMediaExporter.STICKER_STYLES.first()) }
    var renderingMp4 by remember { mutableStateOf(false) }
    var statusText by remember { mutableStateOf<String?>(null) }
    var previewMp4 by remember { mutableStateOf<File?>(null) }

    HorizontalDivider(color = colors.hairline)
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            "Pocket 3D Director Mode",
            color = colors.inkPrimary,
            fontSize = 16.sp,
            fontWeight = FontWeight.Bold,
        )
        Text(
            "Render a 4s 9:16 H.264 MP4 camera-rig reel on-device or export raw 30-frame storyboard JSON.",
            color = colors.inkSecondary,
            fontSize = 11.5.sp,
        )

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            DirectorRig.entries.forEach { rig ->
                val active = rig == selectedRig
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(if (active) colors.signal else colors.chassis)
                        .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                        .clickable(enabled = !renderingMp4) { selectedRig = rig }
                        .padding(horizontal = 10.dp, vertical = 7.dp),
                ) {
                    Text(
                        rig.label,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = if (active) colors.signalInk else colors.inkSecondary,
                    )
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            DirectorRigEngine.STARTER_BACKDROPS.forEachIndexed { idx, (name, _) ->
                val active = idx == selectedBackdropIdx
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(if (active) colors.raised else colors.chassis)
                        .border(1.dp, if (active) colors.oxide else colors.hairline, RoundedCornerShape(8.dp))
                        .clickable(enabled = !renderingMp4) { selectedBackdropIdx = idx }
                        .padding(horizontal = 10.dp, vertical = 6.dp),
                ) {
                    Text(
                        name,
                        fontSize = 10.5.sp,
                        color = if (active) colors.inkPrimary else colors.inkSecondary,
                    )
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            ScanMediaExporter.STICKER_STYLES.forEach { style ->
                val active = style == selectedFx
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(if (active) colors.raised else colors.chassis)
                        .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                        .clickable(enabled = !renderingMp4) { selectedFx = style }
                        .padding(horizontal = 10.dp, vertical = 6.dp),
                ) {
                    Text(
                        style,
                        fontSize = 10.5.sp,
                        color = if (active) colors.inkPrimary else colors.inkSecondary,
                    )
                }
            }
        }

        Button(
            enabled = !renderingMp4,
            onClick = {
                renderingMp4 = true
                val preset = SceneLightPreset.entries[DirectorRigEngine.clampBackdropIndex(selectedBackdropIdx)]
                val rig = selectedRig
                val fx = selectedFx
                statusText = "Rendering ${rig.label} MP4 on-device…"
                scope.launch {
                    val result = withContext(Dispatchers.IO) {
                        runCatching {
                            val sourceFile = if (scan.plyFile.isFile) scan.plyFile else scan.splatFile
                            val cloud = ScanBuilder.loadScanCloud(sourceFile)
                                ?: error("Could not load Gaussian point cloud from ${sourceFile.name}")
                            ReelExporter.exportDirectorReelMp4(
                                scan = scan,
                                cloud = cloud,
                                rig = rig,
                                fxMode = fx,
                                preset = preset,
                            )
                        }
                    }
                    renderingMp4 = false
                    result.onSuccess { mp4 ->
                        statusText = "Saved ${mp4.name} (${mp4.length() / 1024} KB)"
                        previewMp4 = mp4
                    }.onFailure { err ->
                        statusText = "Render failed: ${err.message ?: "unknown error"}"
                    }
                }
            },
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(10.dp),
            colors = ButtonDefaults.buttonColors(
                containerColor = colors.signal,
                contentColor = colors.signalInk,
            ),
        ) {
            Text(
                if (renderingMp4) "Encoding ${selectedRig.label} MP4…" else "Render Director MP4 (${selectedRig.label} · 4s)",
                fontSize = 12.sp,
                fontWeight = FontWeight.SemiBold,
            )
        }

        OutlinedButton(
            enabled = !renderingMp4,
            onClick = {
                val poses = DirectorRigEngine.generateStoryboard(selectedRig, frameCount = 30)
                val backdropLabel = DirectorRigEngine.STARTER_BACKDROPS[
                    DirectorRigEngine.clampBackdropIndex(selectedBackdropIdx)
                ].first
                val payload = DirectorRigEngine.directorStoryboardJson(
                    scanId = scan.scanId,
                    rig = selectedRig,
                    backdropLabel = backdropLabel,
                    keyframes = poses,
                )
                val outFile = File(scan.dir, "director_storyboard.json").apply { writeText(payload) }
                statusText = "Exported ${outFile.name} (${poses.size} keyframes)"
                onShareFile(outFile, "application/json")
            },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("Export Storyboard JSON (${selectedRig.label} · 30f)", fontSize = 12.sp)
        }

        if (statusText != null) {
            Text(
                statusText!!,
                color = if (statusText!!.startsWith("Render failed")) colors.signal else colors.live,
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
            )
        }
    }

    val mp4File = previewMp4
    if (mp4File != null && mp4File.isFile) {
        AlertDialog(
            onDismissRequest = { previewMp4 = null },
            containerColor = colors.chassis,
            title = { Text("Director Preview · ${selectedRig.label}", color = colors.inkPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold) },
            text = {
                AndroidView(
                    modifier = Modifier.fillMaxWidth().aspectRatio(9f / 16f).clip(RoundedCornerShape(10.dp)),
                    factory = { ctx ->
                        VideoView(ctx).apply {
                            val mc = MediaController(ctx)
                            mc.setAnchorView(this)
                            setMediaController(mc)
                            setVideoURI(Uri.fromFile(mp4File))
                            setOnPreparedListener { player ->
                                player.isLooping = true
                                start()
                            }
                        }
                    },
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        onShareFile(mp4File, "video/mp4")
                        previewMp4 = null
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
                ) {
                    Text("Share MP4")
                }
            },
            dismissButton = {
                TextButton(onClick = { previewMp4 = null }) {
                    Text("Close", color = colors.inkSecondary)
                }
            },
        )
    }
}
