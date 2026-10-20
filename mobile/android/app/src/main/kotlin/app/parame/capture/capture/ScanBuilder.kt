package app.parame.capture.capture

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import app.parame.capture.nativebridge.ParameNative
import app.parame.capture.train.SplatTrainingService
import app.parame.capture.trust.HardwareProvenanceSigner
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileOutputStream
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

data class CapturedBinFrame(
    val binIndex: Int,
    val binLabel: String,
    val bitmap: Bitmap,
    val metrics: LiveFaceMetrics,
    val sharpness: Float,
    val exposure: Float,
    val symmetry: Float,
    val imuUp: FloatArray,
)

data class SavedScanSummary(
    val scanId: String,
    val name: String,
    val createdAtMs: Long,
    val grade: String,
    val pointCount: Int,
    val frameCount: Int,
    val dir: File,
    val plyFile: File,
    val splatFile: File,
    val glbFile: File,
    val postcardFile: File,
    val bundleZipFile: File,
    val c2paFile: File,
    val thumbnailFile: File,
    val proofTier: String = "sha256_only",
)

data class ScanCloudData(
    val positions: FloatArray, // flattened x,y,z
    val colors: ByteArray,     // flattened r,g,b
)

/**
 * Turns real captured MediaPipe multi-angle frames into real files on disk:
 * `scan.ply`, `scan.splat`, textured ARKit-52 `avatar_arkit52.glb`, `postcard.html`,
 * `capture_bundle.zip` (Nerfstudio/Brush ready), and SHA-256 `manifest.c2pa.json`.
 */
object ScanBuilder {
    fun buildFromFrames(
        context: Context,
        frames: List<CapturedBinFrame>,
        lookName: String,
        keepRawOffline: Boolean,
        signC2pa: Boolean,
        expressionCaptures: Map<String, Pair<Bitmap, LongRange>> = emptyMap(),
    ): SavedScanSummary {
        require(frames.isNotEmpty()) { "Capture at least 1 angle before building." }

        val scanId = UUID.randomUUID().toString()
        val scanDir = File(context.filesDir, "scans/$scanId").apply { mkdirs() }
        val framesDir = File(scanDir, "frames").apply { mkdirs() }
        val masksDir = File(scanDir, "masks").apply { mkdirs() }
        SplatTrainingService.startForBuild(context, scanId, "Processing ${frames.size} capture angle(s)…")
        try {

        // Save best frontal frame as thumbnail and GLB texture source
        val bestFrontal = frames.minByOrNull { abs(it.metrics.yawDeg) + abs(it.metrics.pitchDeg) - it.sharpness * 0.01f }
            ?: frames.first()

        val thumbFile = File(scanDir, "thumbnail.jpg")
        FileOutputStream(thumbFile).use { bestFrontal.bitmap.compress(Bitmap.CompressFormat.JPEG, 88, it) }

        // Edge-aware guided-filter matting via Rust `refineHairMask` on the sharpest frontal frame
        val frontMaskName = "masks/0000.png"
        val frontMaskSaved = runCatching {
            val (rgbBytes, mw, mh) = FaceLandmarkAnalyzer.bitmapToRgbBytes(bestFrontal.bitmap, maxDim = 256)
            val roughMask = buildRoughHeadMask(bestFrontal.metrics, mw, mh)
            val refined = ParameNative.refineHairMask(rgbBytes, roughMask, mw, mh, radius = 4, eps = 0.01f)
            if (refined.size == mw * mh) {
                val maskBmp = Bitmap.createBitmap(mw, mh, Bitmap.Config.ARGB_8888)
                val pixels = IntArray(mw * mh)
                for (i in pixels.indices) {
                    val a = refined[i].toInt() and 0xFF
                    pixels[i] = Color.argb(255, a, a, a)
                }
                maskBmp.setPixels(pixels, 0, mw, 0, 0, mw, mh)
                FileOutputStream(File(scanDir, frontMaskName)).use {
                    maskBmp.compress(Bitmap.CompressFormat.PNG, 95, it)
                }
                maskBmp.recycle()
                true
            } else {
                false
            }
        }.getOrDefault(false)

        // Real ambient lighting estimate from captured frontal frame (Kelvin + SH L1)
        val lightProbe = estimateLightProbe(bestFrontal.bitmap, frames.map { it.symmetry }.average().toFloat())
        SplatTrainingService.updateProgress(context, scanId, 200, "Densifying multi-angle surface…")

        val frameEntriesJson = JSONArray()
        val nerfFramesJson = JSONArray()
        val allPos = ArrayList<Float>(frames.size * 478 * 3 * 5)
        val allRgb = ArrayList<Byte>(frames.size * 478 * 3 * 5)

        frames.forEachIndexed { idx, frame ->
            val fname = "frames/%04d.jpg".format(idx)
            val fOut = File(scanDir, fname)
            FileOutputStream(fOut).use { frame.bitmap.compress(Bitmap.CompressFormat.JPEG, 92, it) }

            val yawRad = frame.metrics.yawDeg * (PI / 180.0)
            val pitchRad = frame.metrics.pitchDeg * (PI / 180.0)
            val cosY = cos(-yawRad).toFloat()
            val sinY = sin(-yawRad).toFloat()
            val cosP = cos(-pitchRad).toFloat()
            val sinP = sin(-pitchRad).toFloat()

            // Back-project real MediaPipe 3D face landmarks into centered metric head space
            // and sample dense surface micro-splats straight from the user's real photo pixels.
            val lm = frame.metrics.landmarksXYZ
            val count = lm.size / 3
            val cx = 0.5f * (frame.metrics.cropLeft + frame.metrics.cropRight)
            val cy = 0.5f * (frame.metrics.cropTop + frame.metrics.cropBottom)
            val span = (frame.metrics.cropBottom - frame.metrics.cropTop).coerceAtLeast(0.1f)
            val bmp = frame.bitmap

            fun pushSample(u: Float, v: Float, zNorm: Float) {
                val px = (u * bmp.width).toInt().coerceIn(0, bmp.width - 1)
                val py = (v * bmp.height).toInt().coerceIn(0, bmp.height - 1)
                val color = bmp.getPixel(px, py)
                val lx = (u - cx) / span * 0.24f
                val ly = -(v - cy) / span * 0.24f
                val lz = -zNorm / span * 0.22f
                val rx = lx * cosY + lz * sinY
                val rz1 = -lx * sinY + lz * cosY
                val ry = ly * cosP - rz1 * sinP
                val rz = ly * sinP + rz1 * cosP
                allPos.add(rx); allPos.add(ry); allPos.add(rz)
                allRgb.add(Color.red(color).toByte())
                allRgb.add(Color.green(color).toByte())
                allRgb.add(Color.blue(color).toByte())
            }

            val densifySteps = if (idx == 0) floatArrayOf(0.25f, 0.50f, 0.75f) else floatArrayOf(0.50f)
            for (i in 0 until count) {
                val u = lm[i * 3]
                val v = lm[i * 3 + 1]
                val zNorm = lm[i * 3 + 2]
                pushSample(u, v, zNorm)

                if (i + 1 < count) {
                    val u2 = lm[(i + 1) * 3]
                    val v2 = lm[(i + 1) * 3 + 1]
                    val z2 = lm[(i + 1) * 3 + 2]
                    val du = u2 - u
                    val dv = v2 - v
                    if (abs(du) < 0.055f && abs(dv) < 0.055f) {
                        for (t in densifySteps) {
                            pushSample(u + du * t, v + dv * t, zNorm + (z2 - zNorm) * t)
                        }
                    }
                }
                // Cross-fill nearby non-sequential neighbor on the primary frame for cohesive cheek/forehead coverage
                if (idx == 0 && i + 7 < count) {
                    val u3 = lm[(i + 7) * 3]
                    val v3 = lm[(i + 7) * 3 + 1]
                    val z3 = lm[(i + 7) * 3 + 2]
                    if (abs(u3 - u) < 0.045f && abs(v3 - v) < 0.045f) {
                        pushSample(0.5f * (u + u3), 0.5f * (v + v3), 0.5f * (zNorm + z3))
                    }
                }
            }

            val c2w = identityMatrix4(frame.metrics.yawDeg, frame.metrics.pitchDeg)
            val entry = JSONObject()
                .put("bin", frame.binLabel)
                .put("file", fname)
                .put("yaw_deg", frame.metrics.yawDeg)
                .put("pitch_deg", frame.metrics.pitchDeg)
                .put("roll_deg", frame.metrics.rollDeg)
                .put("sharpness", frame.sharpness)
                .put("exposure", frame.exposure)
                .put("eye_openness", frame.metrics.eyeOpenness)
                .put("c2w_4x4", c2w)
            if (frontMaskSaved && frame === bestFrontal) {
                entry.put("mask_file", frontMaskName)
            }
            frameEntriesJson.put(entry)
            nerfFramesJson.put(
                JSONObject()
                    .put("file_path", fname)
                    .put("transform_matrix", c2wToNested4x4(c2w)),
            )
        }

        // Native Rust pruning + IMU gravity leveling + `.splat` + `.ply` export
        SplatTrainingService.updateProgress(context, scanId, 500, "Pruning, gravity-leveling & baking exports…")
        val splatFile = File(scanDir, "scan.splat")
        val plyFile = File(scanDir, "scan.ply")
        val posArr = allPos.toFloatArray()
        val rgbArr = allRgb.toByteArray()
        val nativeStatsJson = ParameNative.buildSplatAndPly(
            posFlat = posArr,
            rgbBytes = rgbArr,
            imuUp = bestFrontal.imuUp,
            minOpacity = 0.05f,
            outSplatPath = splatFile.absolutePath,
            outPlyPath = plyFile.absolutePath,
        )
        val nativeStats = JSONObject(nativeStatsJson)
        check(nativeStats.optBoolean("ok", false)) {
            nativeStats.optString("error", "Native splat/PLY export failed.")
        }
        val pointCount = nativeStats.optInt("output_count", posArr.size / 3)

        // Native Rust scorecard
        val scorecardJson = ParameNative.computeScorecard(
            totalBins = 16,
            sharpness = frames.map { it.sharpness }.toFloatArray(),
            symmetry = frames.map { it.symmetry }.toFloatArray(),
        )
        val grade = JSONObject(scorecardJson).optString("grade", "B")

        // Real UV-aligned textured ARKit-52 `.glb` baked from sharpest frontal portrait
        val glbFile = File(scanDir, "avatar_arkit52.glb")
        GlbBaker.bakePortraitGlb(context, bestFrontal.bitmap, bestFrontal.metrics, glbFile)

        val exprDir = File(scanDir, "expressions")
        val exprMarksJson = JSONObject()
        if (expressionCaptures.isNotEmpty()) {
            exprDir.mkdirs()
            expressionCaptures.forEach { (label, pair) ->
                val safeLabel = label.replace(Regex("[^a-zA-Z0-9_-]"), "_")
                val (bmp, range) = pair
                FileOutputStream(File(exprDir, "$safeLabel.jpg")).use {
                    bmp.compress(Bitmap.CompressFormat.JPEG, 90, it)
                }
                exprMarksJson.put(safeLabel, JSONArray(listOf(range.first, range.last)))
            }
        }

        // Canonical `parame_capture.json` + Nerfstudio `transforms.json`
        val manifestObj = JSONObject()
            .put("schema_version", 1)
            .put("scan_id", scanId)
            .put("mode", "face_mobile_real")
            .put("world_up_quat_xyzw", nativeStats.optJSONArray("level_quat_xyzw") ?: JSONArray(listOf(0, 0, 0, 1)))
            .put("light_probe", lightProbe)
            .put(
                "privacy_policy",
                JSONObject()
                    .put("no_third_party_training", keepRawOffline)
                    .put("allow_friend_duets", false)
                    .put("owner_authorized_voice_only", true),
            )
            .put("frames", frameEntriesJson)
            .put("c2pa_liveness_nonce", "${scanId}:${frames.size}:${System.currentTimeMillis()}")
        if (exprMarksJson.length() > 0) {
            manifestObj.put("expression_marks_ms", exprMarksJson)
        }
        val manifestFile = File(scanDir, "parame_capture.json")
        manifestFile.writeText(manifestObj.toString(2))

        val transformsFile = File(scanDir, "transforms.json")
        transformsFile.writeText(
            JSONObject()
                .put("w", bestFrontal.bitmap.width)
                .put("h", bestFrontal.bitmap.height)
                .put("fl_x", bestFrontal.bitmap.width * 0.9)
                .put("fl_y", bestFrontal.bitmap.width * 0.9)
                .put("cx", bestFrontal.bitmap.width * 0.5)
                .put("cy", bestFrontal.bitmap.height * 0.5)
                .put("frames", nerfFramesJson)
                .toString(2),
        )

        // Native Rust SHA-256 C2PA assertion + AndroidKeyStore ES256 signature (StrongBox/TEE preferred)
        val splatBytes = splatFile.readBytes()
        val c2paJson = if (signC2pa) {
            val rawAssertion = ParameNative.buildC2paAssertion(manifestObj.toString(), splatBytes, hwAttested = false)
            HardwareProvenanceSigner.signAssertionJson(rawAssertion)
        } else {
            JSONObject().put("signed", false).put("key_store_tier", "unsigned").toString(2)
        }
        val proofTier = runCatching { JSONObject(c2paJson).optString("key_store_tier", "sha256_only") }
            .getOrDefault("sha256_only")
        val c2paFile = File(scanDir, "manifest.c2pa.json")
        c2paFile.writeText(c2paJson)

        // Native Rust self-contained offline `.html` 3D Postcard
        val postcardBytes = ParameNative.buildPostcardHtml(
            title = lookName.ifBlank { "ParaMe Scan" },
            subtitle = "$pointCount pts · ${frames.size} angles · Grade $grade",
            formatLabel = ".splat",
            splatBytes = splatBytes,
            c2paVerified = signC2pa,
        )
        val postcardFile = File(scanDir, "postcard.html")
        postcardFile.writeBytes(postcardBytes)

        // Zip reusable capture bundle (`parame_capture.json` + `transforms.json` + `frames/*` + `masks/*` + `expressions/*`)
        val bundleZipFile = File(scanDir, "capture_bundle.zip")
        ZipOutputStream(BufferedOutputStream(FileOutputStream(bundleZipFile))).use { zos ->
            listOf(manifestFile, transformsFile, c2paFile).forEach { f ->
                zos.putNextEntry(ZipEntry(f.name))
                f.inputStream().use { it.copyTo(zos) }
                zos.closeEntry()
            }
            framesDir.listFiles()?.sortedBy { it.name }?.forEach { f ->
                zos.putNextEntry(ZipEntry("frames/${f.name}"))
                f.inputStream().use { it.copyTo(zos) }
                zos.closeEntry()
            }
            if (masksDir.isDirectory) {
                masksDir.listFiles()?.sortedBy { it.name }?.forEach { f ->
                    zos.putNextEntry(ZipEntry("masks/${f.name}"))
                    f.inputStream().use { it.copyTo(zos) }
                    zos.closeEntry()
                }
            }
            if (exprDir.isDirectory) {
                exprDir.listFiles()?.sortedBy { it.name }?.forEach { f ->
                    zos.putNextEntry(ZipEntry("expressions/${f.name}"))
                    f.inputStream().use { it.copyTo(zos) }
                    zos.closeEntry()
                }
            }
        }

        val nowMs = System.currentTimeMillis()
        File(scanDir, "meta.json").writeText(
            JSONObject()
                .put("scan_id", scanId)
                .put("name", lookName.ifBlank { "Scan ${frames.size} angles" })
                .put("created_at_ms", nowMs)
                .put("grade", grade)
                .put("point_count", pointCount)
                .put("frame_count", frames.size)
                .put("proof_tier", proofTier)
                .toString(2),
        )

        return SavedScanSummary(
            scanId = scanId,
            name = lookName.ifBlank { "Scan ${frames.size} angles" },
            createdAtMs = nowMs,
            grade = grade,
            pointCount = pointCount,
            frameCount = frames.size,
            dir = scanDir,
            plyFile = plyFile,
            splatFile = splatFile,
            glbFile = glbFile,
            postcardFile = postcardFile,
            bundleZipFile = bundleZipFile,
            c2paFile = c2paFile,
            thumbnailFile = thumbFile,
            proofTier = proofTier,
        )
        } finally {
            SplatTrainingService.stopForBuild(context)
        }
    }

    /**
     * Embeds an optional recorded WAV/OGG voice note into a self-contained offline `.html`
     * 3D postcard (capped at 2.8 MB audio so the base64 card stays within 4 MB budget).
     */
    fun buildTalkingPostcard(
        scan: SavedScanSummary,
        audioFile: File,
    ): File {
        require(scan.splatFile.isFile) { "Scan splat file missing." }
        require(audioFile.isFile) { "Voice take file missing." }
        val maxAudioBytes = 2_800_000L
        require(audioFile.length() <= maxAudioBytes) {
            "Voice take is too large for an offline card (max 2.8 MB / ~58 s at 24 kHz)."
        }
        val mime = when (audioFile.extension.lowercase()) {
            "ogg", "opus" -> "audio/ogg"
            "mp3" -> "audio/mpeg"
            else -> "audio/wav"
        }
        val signed = runCatching {
            scan.c2paFile.isFile && JSONObject(scan.c2paFile.readText()).optBoolean("signed", true)
        }.getOrDefault(false)
        val htmlBytes = ParameNative.buildPostcardHtmlWithAudio(
            title = scan.name,
            subtitle = "${scan.pointCount} pts · Voice note · Grade ${scan.grade}",
            formatLabel = ".splat",
            splatBytes = scan.splatFile.readBytes(),
            audioBytes = audioFile.readBytes(),
            audioMime = mime,
            c2paVerified = signed,
        )
        val outFile = File(scan.dir, "postcard_voice.html")
        outFile.writeBytes(htmlBytes)
        return outFile
    }

    fun saveEditedCloud(
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        activeIndices: IntArray?,
        eraserFraction: Float,
    ): SavedScanSummary {
        val count = cloud.positions.size / 3
        require(count > 0) { "Scan cloud is empty." }

        val mask = if (activeIndices != null) {
            BooleanArray(count).also { arr ->
                for (idx in activeIndices) {
                    if (idx in 0 until count) arr[idx] = true
                }
            }
        } else null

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
        val cutR = maxR * (1f - eraserFraction.coerceIn(0f, 1f) * 0.65f)

        val keptPos = ArrayList<Float>(count * 3)
        val keptRgb = ArrayList<Byte>(count * 3)
        for (i in 0 until count) {
            if (mask != null && !mask[i]) continue
            val px = cloud.positions[i * 3]
            val py = cloud.positions[i * 3 + 1]
            val pz = cloud.positions[i * 3 + 2]
            val dx = px - mx; val dy = py - my; val dz = pz - mz
            val r = sqrt(dx * dx + dy * dy + dz * dz)
            if (r <= cutR) {
                keptPos.add(px); keptPos.add(py); keptPos.add(pz)
                keptRgb.add(cloud.colors[i * 3])
                keptRgb.add(cloud.colors[i * 3 + 1])
                keptRgb.add(cloud.colors[i * 3 + 2])
            }
        }
        require(keptPos.size / 3 >= 12) { "Edit leaves too few points — undo or reduce the crop slider." }

        val tmpSplat = File(scan.dir, "scan.splat.tmp")
        val tmpPly = File(scan.dir, "scan.ply.tmp")
        val nativeStatsJson = ParameNative.buildSplatAndPly(
            posFlat = keptPos.toFloatArray(),
            rgbBytes = keptRgb.toByteArray(),
            imuUp = floatArrayOf(0f, 1f, 0f),
            minOpacity = 0.05f,
            outSplatPath = tmpSplat.absolutePath,
            outPlyPath = tmpPly.absolutePath,
        )
        val cropStats = JSONObject(nativeStatsJson)
        if (!cropStats.optBoolean("ok", false)) {
            tmpSplat.delete()
            tmpPly.delete()
            throw IllegalStateException(cropStats.optString("error", "Native edited export failed."))
        }
        val pointCount = cropStats.optInt("output_count", keptPos.size / 3)
        if (!tmpSplat.renameTo(scan.splatFile)) {
            tmpSplat.copyTo(scan.splatFile, overwrite = true)
            tmpSplat.delete()
        }
        if (!tmpPly.renameTo(scan.plyFile)) {
            tmpPly.copyTo(scan.plyFile, overwrite = true)
            tmpPly.delete()
        }

        val splatBytes = scan.splatFile.readBytes()
        val priorSigned = runCatching {
            scan.c2paFile.isFile && JSONObject(scan.c2paFile.readText()).optBoolean("signed", true)
        }.getOrDefault(false)
        val manifestFile = File(scan.dir, "parame_capture.json")
        var nextProofTier = scan.proofTier
        if (priorSigned && manifestFile.isFile) {
            val rawAssertion = ParameNative.buildC2paAssertion(manifestFile.readText(), splatBytes, hwAttested = false)
            val signedJson = HardwareProvenanceSigner.signAssertionJson(rawAssertion)
            scan.c2paFile.writeText(signedJson)
            nextProofTier = runCatching { JSONObject(signedJson).optString("key_store_tier", "sha256_only") }
                .getOrDefault("sha256_only")
        }

        val postcardBytes = ParameNative.buildPostcardHtml(
            title = scan.name,
            subtitle = "$pointCount pts · ${scan.frameCount} angles · Grade ${scan.grade}",
            formatLabel = ".splat",
            splatBytes = splatBytes,
            c2paVerified = priorSigned,
        )
        scan.postcardFile.writeBytes(postcardBytes)

        val metaFile = File(scan.dir, "meta.json")
        if (metaFile.isFile) {
            val meta = JSONObject(metaFile.readText())
            meta.put("point_count", pointCount)
            meta.put("proof_tier", nextProofTier)
            metaFile.writeText(meta.toString(2))
        }

        return scan.copy(pointCount = pointCount, proofTier = nextProofTier)
    }

    fun saveCroppedScan(
        scan: SavedScanSummary,
        cloud: ScanCloudData,
        eraserFraction: Float,
    ): SavedScanSummary = saveEditedCloud(scan, cloud, activeIndices = null, eraserFraction = eraserFraction)

    private fun buildRoughHeadMask(metrics: LiveFaceMetrics, w: Int, h: Int): ByteArray {
        val out = ByteArray(w * h)
        val cx = 0.5f * (metrics.cropLeft + metrics.cropRight)
        val cy = 0.5f * (metrics.cropTop + metrics.cropBottom) - (metrics.cropBottom - metrics.cropTop) * 0.06f
        val rx = ((metrics.cropRight - metrics.cropLeft) * 0.68f).coerceAtLeast(0.12f)
        val ry = ((metrics.cropBottom - metrics.cropTop) * 0.78f).coerceAtLeast(0.15f)
        for (y in 0 until h) {
            val ny = (y.toFloat() / h - cy) / ry
            for (x in 0 until w) {
                val nx = (x.toFloat() / w - cx) / rx
                val d2 = nx * nx + ny * ny
                val a = when {
                    d2 <= 0.78f -> 255
                    d2 >= 1.25f -> 0
                    else -> (((1.25f - d2) / 0.47f) * 255f).toInt().coerceIn(0, 255)
                }
                out[y * w + x] = a.toByte()
            }
        }
        return out
    }

    private fun estimateLightProbe(bmp: Bitmap, lrSymmetry: Float): JSONObject {
        val w = bmp.width
        val h = bmp.height
        val stepX = (w / 24).coerceAtLeast(1)
        val stepY = (h / 24).coerceAtLeast(1)
        var rSum = 0.0; var gSum = 0.0; var bSum = 0.0
        var topSum = 0.0; var botSum = 0.0; var leftSum = 0.0; var rightSum = 0.0
        var n = 0; var topN = 0; var botN = 0; var leftN = 0; var rightN = 0

        var y = 0
        while (y < h) {
            var x = 0
            while (x < w) {
                val c = bmp.getPixel(x, y)
                val r = Color.red(c) / 255.0
                val g = Color.green(c) / 255.0
                val b = Color.blue(c) / 255.0
                val l = 0.2126 * r + 0.7152 * g + 0.0722 * b
                rSum += r; gSum += g; bSum += b; n++
                if (y < h / 3) { topSum += l; topN++ }
                if (y > (h * 2) / 3) { botSum += l; botN++ }
                if (x < w / 3) { leftSum += l; leftN++ }
                if (x > (w * 2) / 3) { rightSum += l; rightN++ }
                x += stepX
            }
            y += stepY
        }
        val mr = if (n > 0) rSum / n else 0.5
        val mg = if (n > 0) gSum / n else 0.5
        val mb = if (n > 0) bSum / n else 0.5
        // Rough correlated color temperature estimate from R/B ratio
        val rbRatio = (mr / mb.coerceAtLeast(0.05)).coerceIn(0.6, 2.2)
        val kelvin = (6500.0 / rbRatio).toInt().coerceIn(2700, 8500)
        val yGrad = ((if (topN > 0) topSum / topN else 0.5) - (if (botN > 0) botSum / botN else 0.5))
        val xGrad = ((if (rightN > 0) rightSum / rightN else 0.5) - (if (leftN > 0) leftSum / leftN else 0.5))

        return JSONObject()
            .put("available", true)
            .put("kelvin_est", kelvin)
            .put(
                "sh_l1_rgb",
                JSONArray()
                    .put(JSONArray(listOf(mr, mg, mb)))
                    .put(JSONArray(listOf(yGrad, yGrad, yGrad)))
                    .put(JSONArray(listOf(0.0, 0.0, 0.0)))
                    .put(JSONArray(listOf(xGrad, xGrad, xGrad))),
            )
            .put("lr_symmetry_ratio", lrSymmetry.coerceIn(0f, 1f))
    }

    fun renameScan(scan: SavedScanSummary, rawName: String): SavedScanSummary {
        val clean = rawName.trim().take(48).ifEmpty { scan.name }
        val metaFile = File(scan.dir, "meta.json")
        if (metaFile.isFile) {
            val meta = JSONObject(metaFile.readText())
            meta.put("name", clean)
            metaFile.writeText(meta.toString(2))
        }
        if (scan.splatFile.isFile) {
            val signed = runCatching {
                scan.c2paFile.isFile && JSONObject(scan.c2paFile.readText()).optBoolean("signed", true)
            }.getOrDefault(false)
            val postcardBytes = ParameNative.buildPostcardHtml(
                title = clean,
                subtitle = "${scan.pointCount} pts · ${scan.frameCount} angles · Grade ${scan.grade}",
                formatLabel = ".splat",
                splatBytes = scan.splatFile.readBytes(),
                c2paVerified = signed,
            )
            scan.postcardFile.writeBytes(postcardBytes)
        }
        return scan.copy(name = clean)
    }

    fun deleteScan(scan: SavedScanSummary): Boolean = scan.dir.deleteRecursively()

    fun loadVoiceTakes(context: Context): List<File> {
        val dir = File(context.filesDir, "voice")
        if (!dir.isDirectory) return emptyList()
        return dir.listFiles()
            ?.filter { it.isFile && it.extension.equals("wav", ignoreCase = true) }
            ?.sortedByDescending { it.lastModified() }
            ?: emptyList()
    }

    fun loadAllScans(context: Context): List<SavedScanSummary> {
        val root = File(context.filesDir, "scans")
        if (!root.isDirectory) return emptyList()
        return root.listFiles()
            ?.filter { it.isDirectory && File(it, "meta.json").isFile }
            ?.mapNotNull { dir ->
                runCatching {
                    val m = JSONObject(File(dir, "meta.json").readText())
                    val brushPly = m.optString("brush_ply", "").takeIf { it.isNotBlank() }?.let { File(dir, it) }
                    val resolvedPly = if (brushPly != null && brushPly.isFile) brushPly else File(dir, "scan.ply")
                    SavedScanSummary(
                        scanId = m.getString("scan_id"),
                        name = m.optString("name", "Scan"),
                        createdAtMs = m.optLong("created_at_ms", dir.lastModified()),
                        grade = m.optString("grade", "B"),
                        pointCount = m.optInt("point_count", 0),
                        frameCount = m.optInt("frame_count", 0),
                        dir = dir,
                        plyFile = resolvedPly,
                        splatFile = File(dir, "scan.splat"),
                        glbFile = File(dir, "avatar_arkit52.glb"),
                        postcardFile = File(dir, "postcard.html"),
                        bundleZipFile = File(dir, "capture_bundle.zip"),
                        c2paFile = File(dir, "manifest.c2pa.json"),
                        thumbnailFile = File(dir, "thumbnail.jpg"),
                        proofTier = m.optString("proof_tier", "sha256_only"),
                    )
                }.getOrNull()
            }
            ?.sortedByDescending { it.createdAtMs }
            ?: emptyList()
    }

    /**
     * Loads either our fast ASCII `scan.ply` OR a real Burn/Vulkan-trained
     * `binary_little_endian` 3DGS `.ply` emitted by `ArthurBrussee/brush`.
     */
    fun loadScanCloud(plyFile: File): ScanCloudData? {
        if (!plyFile.isFile) return null
        val bytes = runCatching { plyFile.readBytes() }.getOrNull() ?: return null
        val marker = "end_header\n".toByteArray(Charsets.US_ASCII)
        val headerEnd = indexOfBytes(bytes, marker)
        if (headerEnd < 0) return null

        val headerStr = String(bytes, 0, headerEnd, Charsets.US_ASCII)
        val bodyStart = headerEnd + marker.size
        val isBinaryLe = headerStr.contains("format binary_little_endian")

        if (isBinaryLe) {
            return parseBinaryLittleEndianPly(headerStr, bytes, bodyStart)
        }

        val pos = ArrayList<Float>(8192)
        val col = ArrayList<Byte>(8192)
        val bodyText = String(bytes, bodyStart, bytes.size - bodyStart, Charsets.US_ASCII)
        bodyText.lineSequence().forEach { raw ->
            val parts = raw.trim().split(' ')
            if (parts.size >= 6) {
                val x = parts[0].toFloatOrNull() ?: return@forEach
                val y = parts[1].toFloatOrNull() ?: return@forEach
                val z = parts[2].toFloatOrNull() ?: return@forEach
                val r = parts[3].toIntOrNull()?.coerceIn(0, 255) ?: 200
                val g = parts[4].toIntOrNull()?.coerceIn(0, 255) ?: 160
                val b = parts[5].toIntOrNull()?.coerceIn(0, 255) ?: 130
                pos.add(x); pos.add(y); pos.add(z)
                col.add(r.toByte()); col.add(g.toByte()); col.add(b.toByte())
            }
        }
        return if (pos.isEmpty()) null else ScanCloudData(pos.toFloatArray(), col.toByteArray())
    }

    private fun parseBinaryLittleEndianPly(header: String, bytes: ByteArray, bodyStart: Int): ScanCloudData? {
        var vertexCount = 0
        var inVertex = false
        val props = ArrayList<Pair<String, Int>>()
        header.lineSequence().forEach { raw ->
            val parts = raw.trim().split(Regex("\\s+"))
            when {
                parts.size >= 3 && parts[0] == "element" -> {
                    inVertex = parts[1] == "vertex"
                    if (inVertex) vertexCount = parts[2].toIntOrNull() ?: 0
                }
                inVertex && parts.size >= 3 && parts[0] == "property" -> {
                    val sz = when (parts[1]) {
                        "float", "float32", "int", "int32", "uint", "uint32" -> 4
                        "double", "float64" -> 8
                        "short", "ushort", "int16", "uint16" -> 2
                        "char", "uchar", "int8", "uint8" -> 1
                        else -> 4
                    }
                    props.add(parts[2] to sz)
                }
            }
        }
        if (vertexCount <= 0 || props.isEmpty()) return null
        val offsets = HashMap<String, Int>()
        var stride = 0
        for ((name, sz) in props) {
            offsets[name] = stride
            stride += sz
        }
        val ox = offsets["x"] ?: return null
        val oy = offsets["y"] ?: return null
        val oz = offsets["z"] ?: return null
        val od0 = offsets["f_dc_0"]
        val od1 = offsets["f_dc_1"]
        val od2 = offsets["f_dc_2"]
        val or = offsets["red"]
        val og = offsets["green"]
        val ob = offsets["blue"]
        val oop = offsets["opacity"]

        val buf = java.nio.ByteBuffer.wrap(bytes).order(java.nio.ByteOrder.LITTLE_ENDIAN)
        val pos = ArrayList<Float>(vertexCount.coerceAtMost(200_000) * 3)
        val col = ArrayList<Byte>(vertexCount.coerceAtMost(200_000) * 3)
        val shC0 = 0.28209479f
        val maxRead = ((bytes.size - bodyStart) / stride).coerceAtMost(vertexCount)
        val step = (maxRead / 80_000).coerceAtLeast(1)

        var i = 0
        while (i < maxRead) {
            val base = bodyStart + i * stride
            if (oop != null) {
                val rawOp = buf.getFloat(base + oop)
                val alpha = 1f / (1f + kotlin.math.exp(-rawOp.coerceIn(-20f, 20f)))
                if (!alpha.isFinite() || alpha < 0.08f) {
                    i += step
                    continue
                }
            }
            val x = buf.getFloat(base + ox)
            val y = buf.getFloat(base + oy)
            val z = buf.getFloat(base + oz)
            if (x.isFinite() && y.isFinite() && z.isFinite()) {
                val r: Int
                val g: Int
                val b: Int
                if (od0 != null && od1 != null && od2 != null) {
                    r = ((0.5f + shC0 * buf.getFloat(base + od0)) * 255f).toInt().coerceIn(0, 255)
                    g = ((0.5f + shC0 * buf.getFloat(base + od1)) * 255f).toInt().coerceIn(0, 255)
                    b = ((0.5f + shC0 * buf.getFloat(base + od2)) * 255f).toInt().coerceIn(0, 255)
                } else if (or != null && og != null && ob != null) {
                    r = buf.get(base + or).toInt() and 0xFF
                    g = buf.get(base + og).toInt() and 0xFF
                    b = buf.get(base + ob).toInt() and 0xFF
                } else {
                    r = 215; g = 185; b = 160
                }
                pos.add(x); pos.add(y); pos.add(z)
                col.add(r.toByte()); col.add(g.toByte()); col.add(b.toByte())
            }
            i += step
        }
        return if (pos.isEmpty()) null else ScanCloudData(pos.toFloatArray(), col.toByteArray())
    }

    private fun indexOfBytes(haystack: ByteArray, needle: ByteArray): Int {
        if (needle.isEmpty() || haystack.size < needle.size) return -1
        val limit = haystack.size - needle.size
        outer@ for (i in 0..limit) {
            for (j in needle.indices) {
                if (haystack[i + j] != needle[j]) continue@outer
            }
            return i
        }
        return -1
    }

    private fun identityMatrix4(yawDeg: Float, pitchDeg: Float): JSONArray {
        val y = yawDeg * (PI / 180.0)
        val p = pitchDeg * (PI / 180.0)
        val cy = cos(y); val sy = sin(y)
        val cp = cos(p); val sp = sin(p)
        val vals = listOf(
            cy, sy * sp, sy * cp, sy * 0.45,
            0.0, cp, -sp, -sp * 0.45,
            -sy, cy * sp, cy * cp, cy * 0.45,
            0.0, 0.0, 0.0, 1.0,
        )
        return JSONArray().apply { vals.forEach { put(it) } }
    }

    private fun c2wToNested4x4(flat: JSONArray): JSONArray =
        JSONArray().apply {
            for (r in 0..3) {
                put(JSONArray().apply {
                    for (c in 0..3) put(flat.getDouble(r * 4 + c))
                })
            }
        }
}
