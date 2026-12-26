package app.parame.capture

import app.parame.capture.ui.components.formatCompactSize
import app.parame.capture.ui.components.formatDurationMs
import org.junit.Assert.assertEquals
import org.junit.Test

class CaliperUiContractsTest {
    @Test
    fun formatDurationMs_handlesZeroNegativeAndMinutes() {
        assertEquals("0:00", formatDurationMs(0L))
        assertEquals("0:00", formatDurationMs(-400L))
        assertEquals("0:09", formatDurationMs(9_200L))
        assertEquals("0:59", formatDurationMs(59_999L))
        assertEquals("1:00", formatDurationMs(60_000L))
        assertEquals("2:05", formatDurationMs(125_400L))
    }

    @Test
    fun formatCompactSize_formatsBytesKilobytesAndMegabytes() {
        assertEquals("0 B", formatCompactSize(-5L))
        assertEquals("512 B", formatCompactSize(512L))
        assertEquals("1 KB", formatCompactSize(1_024L))
        assertEquals("2 KB", formatCompactSize(2_048L))
        assertEquals("1.0 MB", formatCompactSize(1_048_576L))
        assertEquals("2.5 MB", formatCompactSize(2_621_440L))
    }
}
