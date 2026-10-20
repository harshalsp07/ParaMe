package app.parame.capture

import app.parame.capture.capture.EXPRESSION_MICRO_SCRIPT
import app.parame.capture.capture.computeHardwareBudget
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureContractsTest {
    @Test
    fun hardwareBudgetScalesByRamTier() {
        assertEquals("compact", computeHardwareBudget(4_000L).tier)
        assertEquals("balanced", computeHardwareBudget(8_000L).tier)
        assertEquals("flagship", computeHardwareBudget(16_000L).tier)
        assertTrue(computeHardwareBudget(16_000L).maxGaussians > computeHardwareBudget(4_000L).maxGaussians)
    }

    @Test
    fun expressionMicroScriptCoversClosedEyesPhonemesAndGaze() {
        val labels = EXPRESSION_MICRO_SCRIPT.map { it.label }.toSet()
        assertTrue(labels.contains("eyes_closed"))
        assertTrue(labels.contains("phoneme_eee_ahhh"))
        assertTrue(labels.contains("gaze_4_corners"))
    }
}
