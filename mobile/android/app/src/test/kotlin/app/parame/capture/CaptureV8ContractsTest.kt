package app.parame.capture

import app.parame.capture.capture.ARKIT_52_NAMES
import app.parame.capture.capture.ScanBuilder
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.exp

class CaptureV8ContractsTest {
    @Test
    fun arkit_52_list_and_ply_constants_are_canonical() {
        assertEquals(52, ARKIT_52_NAMES.size)
        assertEquals("browDownLeft", ARKIT_52_NAMES.first())
        assertEquals("tongueOut", ARKIT_52_NAMES.last())
        assertEquals("init.ply", ScanBuilder.INIT_PLY_NAME)
        assertEquals("brush_trained.ply", ScanBuilder.BRUSH_PLY_NAME)
    }

    @Test
    fun loadFullSplats_preserves_anisotropic_scales_rotations_opacity_and_sh1() {
        val tmp = File.createTempFile("parame_full_splat_", ".ply")
        try {
            val header = (
                "ply\n" +
                    "format binary_little_endian 1.0\n" +
                    "element vertex 2\n" +
                    "property float x\nproperty float y\nproperty float z\n" +
                    "property float scale_0\nproperty float scale_1\nproperty float scale_2\n" +
                    "property float opacity\n" +
                    "property float rot_0\nproperty float rot_1\nproperty float rot_2\nproperty float rot_3\n" +
                    "property float f_dc_0\nproperty float f_dc_1\nproperty float f_dc_2\n" +
                    (0 until 9).joinToString("") { "property float f_rest_$it\n" } +
                    "end_header\n"
                ).toByteArray(Charsets.US_ASCII)

            val buf = ByteBuffer.allocate(2 * 23 * 4).order(ByteOrder.LITTLE_ENDIAN)
            buf.putFloat(0.01f).putFloat(0.02f).putFloat(0.08f)
            buf.putFloat(-5.0f).putFloat(-5.2f).putFloat(-6.5f)
            buf.putFloat(2.0f)
            buf.putFloat(2.0f).putFloat(0.0f).putFloat(0.0f).putFloat(0.0f)
            buf.putFloat(1.0f).putFloat(0.0f).putFloat(-1.0f)
            repeat(9) { buf.putFloat(0.05f * it) }

            buf.putFloat(0f).putFloat(0f).putFloat(0f)
            buf.putFloat(-5f).putFloat(-5f).putFloat(-5f)
            buf.putFloat(-8.0f)
            buf.putFloat(1f).putFloat(0f).putFloat(0f).putFloat(0f)
            buf.putFloat(0f).putFloat(0f).putFloat(0f)
            repeat(9) { buf.putFloat(0f) }

            tmp.writeBytes(header + buf.array())
            val parsed = ScanBuilder.loadFullSplats(tmp)
            assertNotNull(parsed)
            assertEquals(1, parsed!!.count)
            assertEquals(0.08f, parsed.positions[2], 1e-5f)
            assertEquals(exp(-5.0).toFloat(), parsed.scales[0], 1e-4f)
            assertEquals(exp(-6.5).toFloat(), parsed.scales[2], 1e-4f)
            assertEquals(1.0f, parsed.rotations[0], 1e-5f)
            assertTrue(parsed.opacities[0] in 0.87f..0.89f)
            assertNotNull(parsed.shRest)
            assertEquals(9, parsed.shRest!!.size)
            assertEquals(0.2f, parsed.shRest!![4], 1e-5f)
        } finally {
            tmp.delete()
        }
    }
}
