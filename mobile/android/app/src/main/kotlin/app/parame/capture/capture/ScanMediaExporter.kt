package app.parame.capture.capture

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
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
 * Renders shareable PNG stickers, `stickers_pack.zip`, and CALIPER studio scorecard PNGs
 * directly from real captured Gaussian point clouds (soft radial splats, zero fake sphere meshes).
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
            mx += cloud.positions[i * 3]; my += cloud.positions[i * 3 + 1]; mz += cloud.positions[i * 3 + 2]
        }
        mx /= count; my /= count; mz /= count
        val rArr = FloatArray(count)
        for (i in 0 until count) {
            val dx = cloud.positions[i * 3] - mx
            val dy = cloud.positions[i * 3 + 1] - my
            val dz = cloud.positions[i * 3 + 2] - mz
            rArr[i] = sqrt(dx * dx + dy * dy + dz * dz)
        }
        val sortedR = rArr.copyOf().also { it.sort() }
        val maxR = sortedR[(sortedR.size * 0.92f).toInt().coerceIn(0, sortedR.lastIndex)].coerceAtLeast(0.05f)

        val cx = width * 0.5f
        val cy = height * verticalBias
        val scale = min(width, height) * 0.42f * zoom / maxR
        val cosY = cos(yaw); val sinY = sin(yaw)
        val cosP = cos(pitch); val sinP = sin(pitch)
        val keyR = ((preset.keyHex shr 16) and 0xFF) / 255f
        val keyG = ((preset.keyHex shr 8) and 0xFF) / 255f
        val keyB = (preset.keyHex and 0xFF) / 255f
        val stride = (count / 10_000).coerceAtLeast(1)

        data class ProjPt(val sx: Float, val sy: Float, val z2: Float, val depth: Float, val idx: Int)
        val proj = ArrayList<ProjPt>((count / stride) + 1)
        var i = 0
        while (i < count) {
            if (rArr[i] <= maxR * 1.25f) {
                var px = cloud.positions[i * 3] - mx
                var py = cloud.positions[i * 3 + 1] - my
                var pz = cloud.positions[i * 3 + 2] - mz
                if (fxMode == "Shatter") {
                    val push = 0.35f + 0.14f * sin(timeS * 2.2f + i * 0.11f)
                    px += px * push; py += py * push; pz += pz * push
                }
                val x1 = px * cosY - pz * sinY
                val z1 = px * sinY + pz * cosY
                val y2 = py * cosP - z1 * sinP
                val z2 = py * sinP + z1 * cosP
                val depth = (2.8f / (2.8f - z2 / maxR)).coerceIn(0.45f, 1.85f)
                proj.add(ProjPt(cx + x1 * scale * depth, cy - y2 * scale * depth, z2, depth, i))
            }
            i += stride
        }
        proj.sortBy { it.z2 }

        val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        val baseRad = (min(width, height) / 92f).coerceIn(3.5f, 11f)
        for (p in proj) {
            val r = (cloud.colors[p.idx * 3].toInt() and 0xFF) / 255f
            val g = (cloud.colors[p.idx * 3 + 1].toInt() and 0xFF) / 255f
            val b = (cloud.colors[p.idx * 3 + 2].toInt() and 0xFF) / 255f
            val lum = (0.2126f * r + 0.7152f * g + 0.0722f * b).coerceIn(0.14f, 1f)

            val rgb = when (fxMode) {
                "Hologram" -> {
                    val wave = 0.5f + 0.5f * sin(p.sy * 0.08f - timeS * 4f)
                    Color.rgb(255, ((0.33f + 0.45f * wave) * 255).toInt(), ((0.18f + 0.24f * wave) * 255).toInt())
                }
                "Marble" -> {
                    val v = (lum * 244).toInt().coerceIn(0, 255)
                    Color.rgb(v, (v * 0.97f).toInt(), (v * 0.92f).toInt())
                }
                "Gold" -> Color.rgb(
                    ((0.55f + lum * 0.45f) * 240).toInt().coerceIn(0, 255),
                    ((0.38f + lum * 0.48f) * 210).toInt().coerceIn(0, 255),
                    ((0.12f + lum * 0.28f) * 165).toInt().coerceIn(0, 255),
                )
                else -> Color.rgb(
                    (r * keyR * 255f).toInt().coerceIn(0, 255),
                    (g * keyG * 255f).toInt().coerceIn(0, 255),
                    (b * keyB * 255f).toInt().coerceIn(0, 255),
                )
            }
            val rad = (if (fxMode == "Pointillist") baseRad * 0.58f else baseRad) * p.depth
            paint.shader = RadialGradient(
                p.sx,
                p.sy,
                rad,
                Color.argb(190, Color.red(rgb), Color.green(rgb), Color.blue(rgb)),
                Color.argb(0, Color.red(rgb), Color.green(rgb), Color.blue(rgb)),
                Shader.TileMode.CLAMP,
            )
            canvas.drawCircle(p.sx, p.sy, rad, paint)
        }
        paint.shader = null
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
        drawCloudFrame(canvas, size, size, cloud, yaw = 0.08f, pitch = -0.04f, fxMode = fxMode, preset = preset, zoom = 1.04f)
        val outDir = File(scan.dir, "stickers").apply { mkdirs() }
        val outFile = File(outDir, "sticker_${fxMode.lowercase()}_${preset.name.lowercase()}.png")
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
        val files = STICKER_STYLES.map { style -> exportTransparentStickerPng(scan, cloud, style, preset) }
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

    fun exportScorecardPng(scan: SavedScanSummary, proofTier: String): File {
        val w = 1080; val h = 1350
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        c.drawColor(Color.parseColor("#0B0B0A"))

        val panelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#131311") }
        val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#2A2925"); style = Paint.Style.STROKE; strokeWidth = 3f
        }
        val signalPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#FF4A1C") }
        val livePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#78C864") }

        val card = RectF(64f, 64f, w - 64f, h - 64f)
        c.drawRoundRect(card, 32f, 32f, panelPaint)
        c.drawRoundRect(card, 32f, 32f, borderPaint)
        c.drawCircle(132f, 140f, 12f, signalPaint)
        val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#A5A096"); textSize = 28f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL); letterSpacing = 0.08f
        }
        c.drawText("PARAME 3DGS · SCORECARD", 164f, 150f, labelPaint)

        val thumbRect = RectF(112f, 204f, w - 112f, 840f)
        if (scan.thumbnailFile.isFile) {
            val thumb = BitmapFactory.decodeFile(scan.thumbnailFile.absolutePath)
            if (thumb != null) {
                val scale = maxOf(thumbRect.width() / thumb.width, thumbRect.height() / thumb.height)
                val sw = thumb.width * scale; val sh = thumb.height * scale
                c.save()
                c.clipPath(android.graphics.Path().apply { addRoundRect(thumbRect, 24f, 24f, android.graphics.Path.Direction.CW) })
                c.drawBitmap(thumb, null, RectF(thumbRect.centerX() - sw * 0.5f, thumbRect.centerY() - sh * 0.5f, thumbRect.centerX() + sw * 0.5f, thumbRect.centerY() + sh * 0.5f), null)
                c.restore()
                thumb.recycle()
            }
        }
        c.drawRoundRect(thumbRect, 24f, 24f, borderPaint)

        val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#F2EFE6"); textSize = 48f; typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        c.drawText(scan.name.take(26), 112f, 940f, titlePaint)
        val gradeBg = RectF(w - 250f, 882f, w - 112f, 980f)
        c.drawRoundRect(gradeBg, 18f, 18f, livePaint)
        val gradeText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#0B0B0A"); textSize = 54f; textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        }
        c.drawText(scan.grade, gradeBg.centerX(), gradeBg.centerY() + 19f, gradeText)

        val statVal = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#F2EFE6"); textSize = 42f; typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
        }
        val statLbl = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#A5A096"); textSize = 24f; typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
        }
        val cols = listOf(
            "3D PTS" to "${scan.pointCount}",
            "CAMS" to "${scan.sfmRegisteredFrames}/${scan.frameCount}",
            "REPROJ" to if (scan.sfmReprojErrPx > 0.0) "%.2fpx".format(scan.sfmReprojErrPx) else "—",
        )
        cols.forEachIndexed { idx, (lbl, valStr) ->
            val x = 112f + idx * 300f
            c.drawText(lbl, x, 1068f, statLbl)
            c.drawText(valStr, x, 1124f, statVal)
        }

        val proofPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#C8A27A"); textSize = 24f; typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
        }
        val safeTier = when (proofTier) {
            "strongbox" -> "STRONGBOX ES256"; "tee" -> "TEE ES256"
            "software", "keystore" -> "KEYSTORE ES256"; "unsigned" -> "UNSIGNED"; else -> "SHA-256 LOCAL"
        }
        c.drawText("PROVENANCE: $safeTier · OPENCV SFM + BRUSH", 112f, 1220f, proofPaint)

        val outFile = File(scan.dir, "scorecard.png")
        FileOutputStream(outFile).use { bmp.compress(Bitmap.CompressFormat.PNG, 95, it) }
        bmp.recycle()
        return outFile
    }

    /** Pure helper returning canonical Creator Pack archive filenames (JVM unit-testable). */
    fun creatorPackEntryNames(availableFiles: List<String>): List<String> =
        availableFiles.filter { name ->
            name.endsWith(".ply") ||
                name.endsWith(".splat") ||
                name.endsWith(".sog") ||
                name.endsWith(".spz") ||
                name.endsWith(".glb") ||
                name.endsWith(".html") ||
                name.endsWith(".c2pa.json") ||
                name.endsWith(".mp4") ||
                name.endsWith(".png") ||
                name == "stickers_pack.zip" ||
                name == "director_storyboard.json"
        }.distinct().sorted()

    /** Bundles all generated assets for [scan] into a single shareable `creator_pack.zip`. */
    fun exportCreatorPackZip(scan: SavedScanSummary): File {
        val candidates = listOf(
            scan.plyFile,
            scan.splatFile,
            scan.glbFile,
            scan.postcardFile,
            scan.c2paFile,
            File(scan.dir, "scorecard.png"),
            File(scan.dir, "director_storyboard.json"),
            File(scan.dir, "stickers/stickers_pack.zip"),
            File(scan.dir, "reel_natural.mp4"),
            File(scan.dir, "reel_hologram.mp4"),
            File(scan.dir, "reel_marble.mp4"),
            File(scan.dir, "reel_gold.mp4"),
        ).filter { it.isFile && it.length() > 0L }

        val zipFile = File(scan.dir, "parame_creator_pack_${scan.scanId.take(8)}.zip")
        val seen = mutableSetOf<String>()
        val manifestLines = mutableListOf<String>()
        ZipOutputStream(BufferedOutputStream(FileOutputStream(zipFile))).use { zos ->
            candidates.forEach { file ->
                val entryName = file.name
                if (seen.add(entryName)) {
                    zos.putNextEntry(ZipEntry(entryName))
                    file.inputStream().use { it.copyTo(zos) }
                    zos.closeEntry()
                    manifestLines.add("""  "$entryName": ${file.length()}""")
                }
            }
            val manifest = buildString {
                append("{\n")
                append("""  "schema": "parame.creator_pack.v1",""")
                append("\n")
                val safeScanId = scan.scanId.replace("\\", "").replace("\"", "")
                val safeGrade = scan.grade.replace("\\", "").replace("\"", "")
                append("""  "scan_id": "$safeScanId",""")
                append("\n")
                append("""  "grade": "$safeGrade",""")
                append("\n")
                append("""  "files": {""")
                append("\n")
                append(manifestLines.joinToString(",\n"))
                append("\n  }\n}\n")
            }
            zos.putNextEntry(ZipEntry("creator_pack_manifest.json"))
            zos.write(manifest.toByteArray(Charsets.UTF_8))
            zos.closeEntry()
        }
        return zipFile
    }
}
