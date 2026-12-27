package app.parame.capture.brush

import android.content.Context
import java.io.File
import java.security.MessageDigest
import java.util.Locale

data class BrushModuleManifest(
    val version: String,
    val url: String,
    val sha256Hex: String,
    val sizeBytes: Long,
    val ed25519SigBase64: String = "",
)

/**
 * On-demand loader for `libparame_brush.so` supporting Option A (~54 MB base APK):
 * - Prefers pre-bundled native lib (offline/debug builds) or Play Feature Delivery install path.
 * - Otherwise downloads/verifies SHA-256 (and optional Ed25519 signature) into app-private
 *   `filesDir/brush_modules/` and loads with `System.load(...)`.
 */
object BrushModuleLoader {
    const val MODULE_FILENAME = "libparame_brush.so"
    const val MAX_MODULE_BYTES = 48L * 1024L * 1024L

    fun moduleFile(context: Context): File {
        val dir = File(context.filesDir, "brush_modules")
        if (!dir.exists()) dir.mkdirs()
        return File(dir, MODULE_FILENAME)
    }

    fun sha256Hex(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(16 * 1024)
            while (true) {
                val read = input.read(buf)
                if (read <= 0) break
                digest.update(buf, 0, read)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(Locale.US, it) }
    }

    fun verifyDigest(file: File, expectedSha256Hex: String): Boolean {
        if (!file.isFile || file.length() <= 0L || file.length() > MAX_MODULE_BYTES) {
            return false
        }
        val expected = expectedSha256Hex.trim().lowercase(Locale.US)
        if (expected.length != 64 || !expected.all { it in '0'..'9' || it in 'a'..'f' }) {
            return false
        }
        return sha256Hex(file) == expected
    }

    fun verifyAndLoad(context: Context, expectedSha256Hex: String): Boolean {
        if (BrushNative.isAvailable) return true
        val target = moduleFile(context)
        if (!verifyDigest(target, expectedSha256Hex)) {
            return false
        }
        return runCatching {
            System.load(target.absolutePath)
            true
        }.getOrDefault(false)
    }
}
