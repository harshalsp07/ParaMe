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
import androidx.compose.material3.OutlinedTextField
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

data class StarterPropItem(
    val id: String,
    val title: String,
    val kind: String,
    val slot: String,
)

private val CC0_STARTER_PROPS = listOf(
    StarterPropItem("cc0_glasses_round", "Round Glasses", "wearable", "head_eyes"),
    StarterPropItem("cc0_headphones_studio", "Studio Headphones", "wearable", "head_top"),
    StarterPropItem("cc0_mug_espresso", "Ceramic Mug", "prop", "hand_right"),
    StarterPropItem("cc0_cap_classic", "Classic Cap", "wearable", "head_top"),
)

/**
 * Snap/Prompt-to-3D Prop, Wardrobe & Room Forge (TRELLIS.2-4B MIT + CC0 starters + SHARP <1s rooms).
 */
@Composable
fun AssetForgeScreen(
    onQueueAsset: (prompt: String, kind: String, slot: String) -> Unit = { _, _, _ -> },
    onQueueSharpRoom: (mode: String) -> Unit = {},
) {
    val colors = LocalCaliperColors.current
    var prompt by remember { mutableStateOf("") }
    var selectedKind by remember { mutableStateOf("wearable") }
    var selectedSlot by remember { mutableStateOf("head_eyes") }
    var equippedIds by remember { mutableStateOf(setOf<String>()) }
    var status by remember { mutableStateOf("Ready · CC0 offline starters available instantly") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("3D Forge", color = colors.inkPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
        Text(
            "Generate PBR .glb props & wearables (TRELLIS.2-4B MIT) or 1-photo .spz rooms (SHARP / One2Scene).",
            color = colors.inkSecondary,
            fontSize = 12.5.sp,
        )

        OutlinedTextField(
            value = prompt,
            onValueChange = { prompt = it },
            label = { Text("Describe a prop, wearable, or pet") },
            placeholder = { Text("Matte black aviator sunglasses") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            listOf("wearable" to "Wearable", "prop" to "Prop", "furniture" to "Room Item").forEach { (id, label) ->
                val active = selectedKind == id
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .clip(RoundedCornerShape(8.dp))
                        .background(if (active) colors.raised else colors.chassis)
                        .border(1.dp, if (active) colors.signal else colors.hairline, RoundedCornerShape(8.dp))
                        .clickable {
                            selectedKind = id
                            selectedSlot = when (id) {
                                "wearable" -> "head_eyes"
                                "prop" -> "hand_right"
                                else -> "room_floor"
                            }
                        }
                        .padding(vertical = 10.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(label, color = colors.inkPrimary, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                }
            }
        }

        Button(
            enabled = prompt.isNotBlank(),
            onClick = {
                onQueueAsset(prompt.trim(), selectedKind, selectedSlot)
                status = "Queued TRELLIS.2-4B generation: ${prompt.trim()}"
                prompt = ""
            },
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(10.dp),
            colors = ButtonDefaults.buttonColors(containerColor = colors.signal, contentColor = colors.signalInk),
        ) {
            Text("Forge 3D Asset (.glb)", fontWeight = FontWeight.SemiBold)
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            Button(
                onClick = {
                    onQueueSharpRoom("sharp_diorama")
                    status = "Queued <1s Apple SHARP diorama room"
                },
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.raised, contentColor = colors.inkPrimary),
            ) {
                Text("SHARP Room", fontSize = 12.sp)
            }
            Button(
                onClick = {
                    onQueueSharpRoom("one2scene_360")
                    status = "Queued 360° One2Scene walkable room"
                },
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = colors.raised, contentColor = colors.inkPrimary),
            ) {
                Text("360° Room", fontSize = 12.sp)
            }
        }

        Text(status, color = colors.live, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
        SettingRow("Offline Starter Pack", "Quaternius & Kenney CC0 props ready without GPU", "${equippedIds.size} on")

        CC0_STARTER_PROPS.forEach { item ->
            val equipped = item.id in equippedIds
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(10.dp))
                    .background(if (equipped) colors.raised else colors.chassis)
                    .border(1.dp, if (equipped) colors.signal else colors.hairline, RoundedCornerShape(10.dp))
                    .clickable {
                        equippedIds = if (equipped) equippedIds - item.id else equippedIds + item.id
                    }
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column {
                    Text(item.title, color = colors.inkPrimary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                    Text("${item.kind} · slot: ${item.slot} · CC0", color = colors.inkSecondary, fontSize = 11.sp)
                }
                Text(
                    if (equipped) "EQUIPPED" else "EQUIP",
                    color = if (equipped) colors.signal else colors.inkMuted,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.Bold,
                )
            }
        }
    }
}
