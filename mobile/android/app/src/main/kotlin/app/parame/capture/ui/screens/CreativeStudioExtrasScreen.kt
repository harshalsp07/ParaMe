package app.parame.capture.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import app.parame.capture.ui.components.SettingRow
import app.parame.capture.ui.theme.LocalCaliperColors

/**
 * AR Desk Hologram, Pocket Music-Video Studio & Instant Memory Snap creative suite cards.
 */
@Composable
fun CreativeStudioExtrasScreen(
    onLaunchArDesk: () -> Unit = {},
    onGenerateMusicVideo: (idea: String) -> Unit = {},
    onSaveMemorySnap: (note: String) -> Unit = {},
) {
    val colors = LocalCaliperColors.current
    var songIdea by remember { mutableStateOf("") }
    var snapNote by remember { mutableStateOf("") }
    var status by remember { mutableStateOf("Ready") }

    Column(
        modifier = Modifier.fillMaxSize().padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Pocket Creative OS", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
        SettingRow("AR Desk Hologram", "Anchor your Full-Body Twin + 3D props on your physical desk via IMU/ARCore", "60 FPS")
        Button(
            onClick = { onLaunchArDesk(); status = "AR Desk Hologram ready" },
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(10.dp),
            colors = ButtonDefaults.buttonColors(containerColor = colors.raised, contentColor = colors.inkPrimary),
        ) { Text("Launch AR Desk Hologram") }

        OutlinedTextField(
            value = songIdea,
            onValueChange = { songIdea = it },
            label = { Text("1-line Music Video idea (sing.py + DirectorMode)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        Button(
            enabled = songIdea.isNotBlank(),
            onClick = { onGenerateMusicVideo(songIdea.trim()); status = "Queued Pocket Music Video"; songIdea = "" },
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(10.dp),
            colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
        ) { Text("Create 9:16 Music Video + Postcard", fontWeight = FontWeight.SemiBold) }

        OutlinedTextField(
            value = snapNote,
            onValueChange = { snapNote = it },
            label = { Text("Instant Memory Snap (Vision + Whisper + <1s SHARP room)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        Button(
            enabled = snapNote.isNotBlank(),
            onClick = { onSaveMemorySnap(snapNote.trim()); status = "Saved Memory Snap -> MemCell + SHARP queue"; snapNote = "" },
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(10.dp),
            colors = ButtonDefaults.buttonColors(containerColor = colors.raised, contentColor = colors.inkPrimary),
        ) { Text("Save Memory Snap") }

        Text(status, color = colors.live, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
    }
}
