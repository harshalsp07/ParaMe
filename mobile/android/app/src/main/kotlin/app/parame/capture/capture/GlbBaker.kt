package app.parame.capture.capture

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Rect
import android.graphics.Shader
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.min

/**
 * Patches the bundled clean-room ARKit-52 starter GLB (`assets/default-avatar.glb`)
 * with a UV-aligned portrait texture (`uv_u = 0.5 + x / 0.24`, `uv_v = 0.5 - y_local / 0.30`),
 * smoothly feathered edges for the back/side silhouette, and all 52 canonical morph targets
 * preserved bit-for-bit.
 */
object GlbBaker {
    fun bakePortraitGlb(
        context: Context,
        portrait: Bitmap,
        metrics: LiveFaceMetrics?,
        outFile: File,
    ): Long {
        val cropped = buildUvAlignedPortrait(portrait, metrics)
        val jpegStream = ByteArrayOutputStream()
        cropped.compress(Bitmap.CompressFormat.JPEG, 90, jpegStream)
        val jpegBytes = jpegStream.toByteArray()
        cropped.recycle()

        val starterBytes = context.assets.open("default-avatar.glb").use { it.readBytes() }
        val buf = ByteBuffer.wrap(starterBytes).order(ByteOrder.LITTLE_ENDIAN)
        val magic = buf.int
        val version = buf.int
        buf.int // total len
        require(magic == 0x46546C67 && version == 2) { "Invalid starter GLB" }

        val jsonLen = buf.int
        val jsonType = buf.int
        require(jsonType == 0x4E4F534A) { "Missing JSON chunk in starter GLB" }
        val jsonStr = String(starterBytes, 20, jsonLen, Charsets.UTF_8)
        val gltf = JSONObject(jsonStr)

        val binHdr = 20 + jsonLen
        val binLen = buf.getInt(binHdr)
        val binType = buf.getInt(binHdr + 4)
        require(binType == 0x004E4942) { "Missing BIN chunk in starter GLB" }
        val origBinStart = binHdr + 8

        val pad4 = { n: Int -> (4 - (n % 4)) % 4 }
        val imgOffset = binLen + pad4(binLen)
        val totalBinLen = imgOffset + jpegBytes.size + pad4(imgOffset + jpegBytes.size)
        val nextBin = ByteArray(totalBinLen)
        System.arraycopy(starterBytes, origBinStart, nextBin, 0, binLen)
        System.arraycopy(jpegBytes, 0, nextBin, imgOffset, jpegBytes.size)

        val bufferViews = gltf.getJSONArray("bufferViews")
        val bvIdx = bufferViews.length()
        bufferViews.put(
            JSONObject()
                .put("buffer", 0)
                .put("byteOffset", imgOffset)
                .put("byteLength", jpegBytes.size),
        )
        gltf.getJSONArray("buffers").getJSONObject(0).put("byteLength", totalBinLen)
        gltf.put(
            "images",
            JSONArray().put(
                JSONObject()
                    .put("bufferView", bvIdx)
                    .put("mimeType", "image/jpeg")
                    .put("name", "portrait"),
            ),
        )
        gltf.put(
            "samplers",
            JSONArray().put(
                JSONObject()
                    .put("magFilter", 9729)
                    .put("minFilter", 9987)
                    .put("wrapS", 33071)
                    .put("wrapT", 33071),
            ),
        )
        gltf.put("textures", JSONArray().put(JSONObject().put("source", 0).put("sampler", 0)))
        gltf.getJSONArray("materials").getJSONObject(0).put(
            "pbrMetallicRoughness",
            JSONObject()
                .put("baseColorTexture", JSONObject().put("index", 0))
                .put("baseColorFactor", JSONArray(listOf(1, 1, 1, 1)))
                .put("metallicFactor", 0.0)
                .put("roughnessFactor", 0.84),
        )

        val jsonRaw = gltf.toString().toByteArray(Charsets.UTF_8)
        val jPad = pad4(jsonRaw.size)
        val paddedJsonLen = jsonRaw.size + jPad
        val totalLen = 12 + 8 + paddedJsonLen + 8 + totalBinLen

        val out = ByteBuffer.allocate(totalLen).order(ByteOrder.LITTLE_ENDIAN)
        out.putInt(0x46546C67)
        out.putInt(2)
        out.putInt(totalLen)
        out.putInt(paddedJsonLen)
        out.putInt(0x4E4F534A)
        out.put(jsonRaw)
        repeat(jPad) { out.put(0x20.toByte()) }
        out.putInt(totalBinLen)
        out.putInt(0x004E4942)
        out.put(nextBin)

        outFile.parentFile?.mkdirs()
        outFile.writeBytes(out.array())
        return outFile.length()
    }

    /**
     * Expands the detected MediaPipe face box to match `default-avatar.glb` planar UVs
     * (head width 0.19m inside 0.24m UV span; head height 0.25m inside 0.30m UV span)
     * and feathers the outer border into the average temple/skin tone so side & back faces blend cleanly.
     */
    private fun buildUvAlignedPortrait(src: Bitmap, metrics: LiveFaceMetrics?): Bitmap {
        val w = src.width
        val h = src.height
        val baseRect = if (metrics != null) {
            val l = (metrics.cropLeft * w).toInt().coerceIn(0, w - 1)
            val t = (metrics.cropTop * h).toInt().coerceIn(0, h - 1)
            val r = (metrics.cropRight * w).toInt().coerceIn(l + 1, w)
            val b = (metrics.cropBottom * h).toInt().coerceIn(t + 1, h)
            val fw = (r - l).toFloat()
            val fh = (b - t).toFloat()
            // Expand to match GLB UV span (0.24m x 0.30m) centered slightly above nose bridge
            val side = max(fw * 1.38f, fh * 1.24f).toInt().coerceIn(16, min(w, h))
            val cx = (l + r) / 2
            val cy = ((t + b) / 2f - fh * 0.04f).toInt()
            val sx = (cx - side / 2).coerceIn(0, w - side)
            val sy = (cy - side / 2).coerceIn(0, h - side)
            Rect(sx, sy, sx + side, sy + side)
        } else {
            val side = min(w, h)
            val sx = (w - side) / 2
            val sy = (h - side) / 2
            Rect(sx, sy, sx + side, sy + side)
        }

        val outSize = 512
        val result = Bitmap.createBitmap(outSize, outSize, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(result)
        val tone = sampleAverageTone(src, baseRect)
        canvas.drawColor(tone)

        val cropped = Bitmap.createBitmap(src, baseRect.left, baseRect.top, baseRect.width(), baseRect.height())
        val scaled = Bitmap.createScaledBitmap(cropped, outSize, outSize, true)
        if (cropped !== src && cropped !== scaled) cropped.recycle()

        canvas.drawBitmap(scaled, 0f, 0f, null)
        scaled.recycle()

        // Feather outer ring smoothly into average border skin/hair tone (prevents hard wrap seam)
        val feather = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            shader = RadialGradient(
                outSize * 0.5f,
                outSize * 0.48f,
                outSize * 0.52f,
                intArrayOf(
                    Color.TRANSPARENT,
                    Color.TRANSPARENT,
                    Color.argb(180, Color.red(tone), Color.green(tone), Color.blue(tone)),
                    Color.argb(255, Color.red(tone), Color.green(tone), Color.blue(tone)),
                ),
                floatArrayOf(0f, 0.62f, 0.88f, 1f),
                Shader.TileMode.CLAMP,
            )
        }
        canvas.drawRect(0f, 0f, outSize.toFloat(), outSize.toFloat(), feather)
        return result
    }

    private fun sampleAverageTone(src: Bitmap, rect: Rect): Int {
        var rSum = 0L; var gSum = 0L; var bSum = 0L; var n = 0L
        val stepX = max(1, rect.width() / 10)
        val stepY = max(1, rect.height() / 10)
        var y = rect.top
        while (y < rect.bottom) {
            var x = rect.left
            while (x < rect.right) {
                val c = src.getPixel(x, y)
                rSum += Color.red(c)
                gSum += Color.green(c)
                bSum += Color.blue(c)
                n++
                x += stepX
            }
            y += stepY
        }
        if (n == 0L) return Color.rgb(186, 150, 128)
        return Color.rgb(
            ((rSum / n) * 0.82).toInt().coerceIn(0, 255),
            ((gSum / n) * 0.82).toInt().coerceIn(0, 255),
            ((bSum / n) * 0.82).toInt().coerceIn(0, 255),
        )
    }
}
