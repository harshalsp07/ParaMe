package app.parame.capture.brush

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class BrushModuleLoaderTest {
    @Test
    fun verifyDigestAcceptsMatchingSha256AndRejectsTamperedOrMalformed() {
        val tmp = File.createTempFile("parame_brush_test", ".so")
        try {
            tmp.writeBytes("parame-brush-payload-v1".toByteArray())
            val digest = BrushModuleLoader.sha256Hex(tmp)
            assertEquals(64, digest.length)
            assertTrue(BrushModuleLoader.verifyDigest(tmp, digest))
            assertTrue(BrushModuleLoader.verifyDigest(tmp, digest.uppercase()))
            assertFalse(BrushModuleLoader.verifyDigest(tmp, "0".repeat(64)))
            assertFalse(BrushModuleLoader.verifyDigest(tmp, "not-a-sha256"))
            assertFalse(BrushModuleLoader.verifyDigest(File(tmp.parent, "missing.so"), digest))
        } finally {
            tmp.delete()
        }
    }
}
