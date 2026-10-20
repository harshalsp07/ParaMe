package app.parame.capture.capture

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileOutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Renders real shareable PNG media & sticker packs straight from the user's captured scan on disk:
 * - Transparent 512x512 ARGB sticker PNG (Natural, Hologram, Marble, Gold, Pointillist, Shatter)
 * - `stickers_pack.zip` containing all 6 styled transparent stickers ready for WhatsApp/Telegram
 * - 1080x1350 CALIPER Obsidian Matte studio scorecard PNG with real thumbnail + metrics
 */
object ScanMediaExporter {

    val STICKER_STYLES = listOf("Natural", "Hologram", "Marble", "Gold", "Pointillist", "Shatter")

    fun drawCloudFrame(
        canvas: Canvas,
        width: Int,
        height: Int,
        cloud: ScanCloudData,
        yaw: Float,
        pitch: Float,
        fxMode: String,
        preset: SceneLightPreset,
        timeS: Float = 0f,
        zoom: Float = 1f,
        verticalBias: Float = 0.5f,
    ) {
        val count = cloud.positions.size / 3
        if (count <= 0) return
        var mx = 0f; var my = 0f; var mz = 0f
        for (i in 0 until count) {
            mx += cloud.positions[i * 3]
            my += cloud.positions[i * 3 + 1]
            mz += cloud.positions[i * 3 + 2]
        }
        mx /= count; my /= count; mz /= count
        var maxR = 0.05f
        for (i in 0 until count) {
            val dx = cloud.positions[i * 3] - mx
            val dy = cloud.positions[i * 3 + 1] - my
            val dz = cloud.positions[i * 3 + 2] - mz
            val r = sqrt(dx * dx + dy * dy + dz * dz)
            if (r > maxR) maxR = r
        }

        val cx = width * 0.5f
        val cy = height * verticalBias
        val scale = min(width, height) * 0.40f * zoom / maxR
        val cosY = cos(yaw); val sinY = sin(yaw)
        val cosP = cos(pitch); val sinP = sin(pitch)
        val keyR = ((preset.keyHex shr 16) and 0xFF) / 255f
        val keyG = ((preset.keyHex shr 8) and 0xFF) / 255f
        val keyB = (preset.keyHex and 0xFF) / 255f
        val stride = (count / 3600).coerceAtLeast(1)

        data class ProjPt(val sx: Float, val sy: Float, val z2: Float, val depth: Float, val idx: Int)
        val proj = ArrayList<ProjPt>((count / stride) + 1)
        var i = 0
        while (i < count) {
            var px = cloud.positions[i * 3] - mx
            var py = cloud.positions[i * 3 + 1] - my
            var pz = cloud.positions[i * 3 + 2] - mz
            if (fxMode == "Shatter") {
                val push = 0.38f + 0.14f * sin(timeS * 2.2f + i * 0.11f)
                px += px * push
                py += py * push + sin(i * 0.7f + timeS * 2f) * 0.02f
                pz += pz * push
            }
            val x1 = px * cosY - pz * sinY
            val z1 = px * sinY + pz * cosY
            val y2 = py * cosP - z1 * sinP
            val z2 = py * sinP + z1 * cosP
            val depth = (2.8f / (2.8f - z2 / maxR)).coerceIn(0.45f, 1.85f)
            proj.add(ProjPt(cx + x1 * scale * depth, cy - y2 * scale * depth, z2, depth, i))
            i += stride
        }
        proj.sortBy { it.z2 }

        val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        val baseRad = (min(width, height) / 115f).coerceIn(2.6f, 8.5f)
        for (p in proj) {
            val r = (cloud.colors[p.idx * 3].toInt() and 0xFF) / 255f
            val g = (cloud.colors[p.idx * 3 + 1].toInt() and 0xFF) / 255f
            val b = (cloud.colors[p.idx * 3 + 2].toInt() and 0xFF) / 255f
            val lum = (0.2126f * r + 0.7152f * g + 0.0722f * b).coerceIn(0.14f, 1f)

            paint.color = when (fxMode) {
                "Hologram" -> {
                    val wave = 0.5f + 0.5f * sin(p.sy * 0.08f - timeS * 4f)
                    Color.argb(228, 255, ((0.33f + 0.45f * wave) * 255).toInt(), ((0.18f + 0.24f * wave) * 255).toInt())
                }
                "Marble" -> {
                    val v = (lum * 246).toInt().coerceIn(0, 255)
                    Color.argb(242, v, (v * 0.97f).toInt(), (v * 0.92f).toInt())
                }
                "Gold" -> {
                    Color.argb(
                        242,
                        ((0.55f + lum * 0.45f) * 240).toInt().coerceIn(0, 255),
                        ((0.38f + lum * 0.48f) * 210).toInt().coerceIn(0, 255),
                        ((0.12f + lum * 0.28f) * 165).toInt().coerceIn(0, 255),
                    )
                }
                "Pointillist" -> {
                    val boost = if (p.idx % 3 == 0) 1.18f else 0.94f
                    Color.argb(
                        236,
                        (r * keyR * boost * 255f).toInt().coerceIn(0, 255),
                        (g * keyG * boost * 255f).toInt().coerceIn(0, 255),
                        (b * keyB * boost * 255f).toInt().coerceIn(0, 255),
                    )
                }
                else -> Color.argb(
                    238,
                    (r * keyR * 255f).toInt().coerceIn(0, 255),
                    (g * keyG * 255f).toInt().coerceIn(0, 255),
                    (b * keyB * 255f).toInt().coerceIn(0, 255),
                )
            }
            val rad = if (fxMode == "Pointillist") baseRad * 0.68f * p.depth else baseRad * p.depth
            canvas.drawOval(RectF(p.sx - rad * 1.12f, p.sy - rad * 0.92f, p.sx + rad * 1.12f, p.sy + rad * 0.92f), paint)
        }
    }

    fun exportTransparentStickerPng(
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        fxMode: String,
        preset: SceneLightPreset,
    ): File {
        val size = 512
        val bmp = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        drawCloudFrame(
            canvas = canvas,
            width = size,
            height = size,
            cloud = cloud,
            yaw = 0.08f,
            pitch = -0.04f,
            fxMode = fxMode,
            preset = preset,
            zoom = 1.04f,
        )
        val outDir = File(scan.dir, "stickers").apply { mkdirs() }
        val safeFx = fxMode.lowercase()
        val outFile = File(outDir, "sticker_${safeFx}_${preset.name.lowercase()}.png")
        FileOutputStream(outFile).use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }
        bmp.recycle()
        return outFile
    }

    fun exportStickerPackZip(
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        preset: SceneLightPreset,
    ): File {
        val outDir = File(scan.dir, "stickers").apply { mkdirs() }
        val files = STICKER_STYLES.map { style ->
            exportTransparentStickerPng(scan, cloud, style, preset)
        }
        val zipFile = File(outDir, "stickers_pack.zip")
        ZipOutputStream(BufferedOutputStream(FileOutputStream(zipFile))).use { zos ->
            files.forEach { f ->
                zos.putNextEntry(ZipEntry(f.name))
                f.inputStream().use { it.copyTo(zos) }
                zos.closeEntry()
            }
        }
        return zipFile
    }

    fun exportScorecardPng(
        scan: SavedScanSummary,
        proofTier: String,
    ): File {
        val w = 1080
        val h = 1350
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        c.drawColor(Color.parseColor("#0B0B0A"))

        val panelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#131311") }
        val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#2A2925")
            style = Paint.Style.STROKE
            strokeWidth = 3f
        }
        val signalPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#FF4A1C") }
        val livePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#78C864") }

        val card = RectF(64f, 64f, w - 64f, h - 64f)
        c.drawRoundRect(card, 32f, 32f, panelPaint)
        c.drawRoundRect(card, 32f, 32f, borderPaint)

        c.drawCircle(132f, 140f, 12f, signalPaint)
        val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#A5A096")
            textSize = 28f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
            letterSpacing = 0.08f
        }
        c.drawText("PARAME CAPTURE · SCORECARD", 164f, 150f, labelPaint)

        val thumbRect = RectF(112f, 204f, w - 112f, 840f)
        if (scan.thumbnailFile.isFile) {
            val thumb = BitmapFactory.decodeFile(scan.thumbnailFile.absolutePath)
            if (thumb != null) {
                val scale = maxOf(thumbRect.width() / thumb.width, thumbRect.height() / thumb.height)
                val sw = thumb.width * scale
                val sh = thumb.height * scale
                val dx = thumbRect.centerX() - sw * 0.5f
                val dy = thumbRect.centerY() - sh * 0.5f
                c.save()
                val clipPath = android.graphics.Path().apply {
                    addRoundRect(thumbRect, 24f, 24f, android.graphics.Path.Direction.CW)
                }
                c.clipPath(clipPath)
                c.drawBitmap(thumb, null, RectF(dx, dy, dx + sw, dy + sh), null)
                c.restore()
                thumb.recycle()
            }
        } else {
            c.drawRoundRect(thumbRect, 24f, 24f, borderPaint)
        }
        c.drawRoundRect(thumbRect, 24f, 24f, borderPaint)

        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#F2EFE6")
            textSize = 48f
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        c.drawText(scan.name.take(26), 112f, 940f, titlePaint)

        val gradeBg = RectF(w - 250f, 882f, w - 112f, 980f)
        c.drawRoundRect(gradeBg, 18f, 18f, livePaint)
        val gradeText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#0B0B0A")
            textSize = 54f
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        }
        c.drawText(scan.grade, gradeBg.centerX(), gradeBg.centerY() + 19f, gradeText)

        val statVal = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#F2EFE6")
            textSize = 42f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        }
        val statLbl = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#A5A096")
            textSize = 24f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
        }
        val cols = listOf(
            "POINTS" to "${scan.pointCount}",
            "ANGLES" to "${scan.frameCount}/16",
            "ARKIT" to "52",
        )
        cols.forEachIndexed { idx, (lbl, valStr) ->
            val x = 112f + idx * 300f
            c.drawText(lbl, x, 1068f, statLbl)
            c.drawText(valStr, x, 1124f, statVal)
        }

        val proofPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#C8A27A")
            textSize = 24f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
        }
        val safeTier = when (proofTier) {
            "strongbox" -> "STRONGBOX ES256"
            "tee" -> "TEE ES256"
            "software", "keystore" -> "KEYSTORE ES256"
            "unsigned" -> "UNSIGNED"
            else -> "SHA-256 LOCAL"
        }
        c.drawText("PROVENANCE: $safeTier · parame.liveness.v1", 112f, 1220f, proofPaint)

        val outFile = File(scan.dir, "scorecard.png")
        FileOutputStream(outFile).use { bmp.compress(Bitmap.CompressFormat.PNG, 95, it) }
        bmp.recycle()
        return outFile
    }
}
