package app.parame.capture

import app.parame.capture.capture.EXPRESSION_MICRO_SCRIPT
import app.parame.capture.capture.ScanMediaExporter
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureV6ContractsTest {
    @Test
    fun sticker_pack_includes_all_six_fx_styles() {
        assertEquals(6, ScanMediaExporter.STICKER_STYLES.size)
        assertTrue(ScanMediaExporter.STICKER_STYLES.contains("Natural"))
        assertTrue(ScanMediaExporter.STICKER_STYLES.contains("Gold"))
        assertTrue(ScanMediaExporter.STICKER_STYLES.contains("Pointillist"))
        assertTrue(ScanMediaExporter.STICKER_STYLES.contains("Shatter"))
    }

    @Test
    fun expression_script_covers_blink_phonemes_gaze_and_smile() {
        val labels = EXPRESSION_MICRO_SCRIPT.map { it.label }
        assertTrue(labels.contains("eyes_closed"))
        assertTrue(labels.contains("phoneme_eee_ahhh"))
        assertTrue(labels.contains("gaze_4_corners"))
        assertTrue(labels.contains("smile_brows"))
        assertTrue(EXPRESSION_MICRO_SCRIPT.sumOf { it.durationMs } in 5000L..7000L)
    }
}
