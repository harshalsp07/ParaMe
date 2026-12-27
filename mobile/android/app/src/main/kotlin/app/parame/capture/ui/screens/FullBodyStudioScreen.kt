package app.parame.capture.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.parame.capture.ui.components.SettingRow
import app.parame.capture.ui.theme.LocalCaliperColors

private val MIXAMO_EMOTES = listOf("Idle Relaxed", "Wave Hello", "Air Guitar", "Victory Dance", "Explain Hands", "Thoughtful Cross")

/**
 * Full-Body 3DGS Studio backed by Alibaba `aigc3d/LHM++` (Apache-2.0) + Mixamo emotes
 * + client-side `TinyGestureStudent` co-speech animation.
 */
@Composable
fun FullBodyStudioScreen(
    onTriggerLhmBuild: () -> Unit = {},
    onSelectEmote: (String) -> Unit = {},
) {
    val colors = LocalCaliperColors.current
    var activeEmote by remember { mutableStateOf(MIXAMO_EMOTES.first()) }
    var status by remember { mutableStateOf("Upload 1 full-body photo or 3-pose turnaround -> body.spz (<= 6 MB)") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Full-Body Studio", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
        Text(
            "LHM++ animatable full-body 3DGS twin with 60 FPS client-side TinyGestureStudent co-speech motion.",
            color = colors.inkSecondary,
            fontSize = 12.5.sp,
        )
        SettingRow("Pipeline", "aigc3d/LHM++ (Apache-2.0) · Modal L4 scale-to-zero", "90 cr")
        Button(
            onClick = {
                onTriggerLhmBuild()
                status = "Queued full_body_lhm build -> body.spz"
            },
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(10.dp),
            colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
        ) {
            Text("Build Full-Body Twin (LHM++)", fontWeight = FontWeight.SemiBold)
        }
        Text(status, color = colors.live, fontSize = 11.sp, fontFamily = FontFamily.Monospace)

        Text("MIXAMO EMOTE SWITCHER", color = colors.inkSecondary, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
        MIXAMO_EMOTES.chunked(2).forEach { pair ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                pair.forEach { emote ->
                    val selected = emote == activeEmote
                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(10.dp))
                            .background(if (selected) colors.raised else colors.chassis)
                            .border(1.dp, if (selected) colors.signal else colors.hairline, RoundedCornerShape(10.dp))
                            .clickable {
                                activeEmote = emote
                                onSelectEmote(emote)
                            }
                            .padding(vertical = 12.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text(emote, color = colors.inkPrimary, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                    }
                }
            }
        }
    }
}
