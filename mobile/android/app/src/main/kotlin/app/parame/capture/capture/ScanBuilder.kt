package app.parame.capture.capture

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import app.parame.capture.nativebridge.ParameNative
import app.parame.capture.sfm.SfmNative
import app.parame.capture.sfm.SfmProgressCallback
import app.parame.capture.sfm.SfmRunResult
import app.parame.capture.train.SplatTrainingService
import app.parame.capture.trust.HardwareProvenanceSigner
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sqrt

data class CapturedBinFrame(
    val binIndex: Int,
    val binLabel: String,
    val bitmap: Bitmap,
    val metrics: LiveFaceMetrics?,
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
    val captureMode: String = "selfie",
    val sfmRegisteredFrames: Int = 0,
    val sfmReprojErrPx: Double = 0.0,
)

data class ScanCloudData(
    val positions: FloatArray, // flattened x,y,z
    val colors: ByteArray,     // flattened r,g,b
)

/**
 * Full anisotropic 3D Gaussian Splatting payload parsed from `brush_trained.ply`, SfM `init.ply`,
 * or fallback `scan.ply` preserving `scale`, `rot`, `opacity`, `f_dc`, and optional SH1 `f_rest`.
 */
data class GaussianSplatCloud(
    val count: Int,
    val positions: FloatArray,      // count * 3
    val scales: FloatArray,         // count * 3 (positive radii in meters)
    val rotations: FloatArray,      // count * 4 (unit quat w, x, y, z)
    val colors: FloatArray,         // count * 3 ([0..1])
    val opacities: FloatArray,      // count (sigmoid [0..1])
    val shRest: FloatArray? = null, // optional count * 9 (SH degree 1)
)

/**
 * 100% on-device real photogrammetry / 3DGS builder (zero template meshes, zero fixed spheres):
 * 1. Saves crisp high-res captured frames (`frames/%04d.jpg`)
 * 2. Runs neural Google MediaPipe `selfie_multiclass_256x256.tflite` segmentation (`masks/%04d.png`)
 * 3. Runs clean-room C++17 OpenCV 4.10.0 incremental RootSIFT + 5-pt RANSAC + PnP + Huber bundle
 *    refinement + semi-dense bidirectional optical-flow stereo (`libparame_sfm.so`) ->
 *    real camera poses (`transforms.json`) & real multi-view stereo `init.ply`
 * 4. Packs `capture_bundle.zip` ready for on-device Burn/Vulkan Brush (`libparame_brush.so`)
 * 5. Signs provenance proof via Android Keystore ES256 (`parame.liveness.v1`)
 */
object ScanBuilder {
    const val INIT_PLY_NAME = "init.ply"
    const val BRUSH_PLY_NAME = "brush_trained.ply"

    fun buildFromFrames(
        context: Context,
        frames: List<CapturedBinFrame>,
        lookName: String,
        keepRawOffline: Boolean,
        signC2pa: Boolean,
        captureMode: String = "orbit", // "orbit" (rear cam around still head) | "selfie" (front cam masked head-turn)
        expressionCaptures: Map<String, Pair<Bitmap, LongRange>> = emptyMap(),
        focalLengthHintPx: Float? = null,
        onProgress: ((pct: Int, stage: String) -> Unit)? = null,
    ): SavedScanSummary {
        require(frames.size >= 3) { "Capture at least 3 sharp angles before building real 3DGS." }

        val scanId = UUID.randomUUID().toString()
        val scanDir = File(context.filesDir, "scans/$scanId").apply { mkdirs() }
        val framesDir = File(scanDir, "frames").apply { mkdirs() }
        val masksDir = File(scanDir, "masks").apply { mkdirs() }
        SplatTrainingService.startForBuild(context, scanId, "Segmenting ${frames.size} frames…")

        try {
            val bestFrontal = frames.minByOrNull {
                val m = it.metrics
                if (m != null) abs(m.yawDeg) + abs(m.pitchDeg) - it.sharpness * 0.005f else -it.sharpness
            } ?: frames.first()

            val thumbFile = File(scanDir, "thumbnail.jpg")
            FileOutputStream(thumbFile).use { bestFrontal.bitmap.compress(Bitmap.CompressFormat.JPEG, 92, it) }

            val imgW = bestFrontal.bitmap.width
            val imgH = bestFrontal.bitmap.height
            val focalPx = focalLengthHintPx?.takeIf { it.isFinite() && it > imgW * 0.35f }
                ?: (maxOf(imgW, imgH) * 0.85f)
            val lightProbe = estimateLightProbe(bestFrontal.bitmap, frames.map { it.symmetry }.average().toFloat())

            // Step 1: Save full-res frames & generate real neural multiclass person/hair/face masks
            val segmenter = runCatching { SelfieSegmenter(context) }.getOrNull()
            val frameEntriesJson = JSONArray()
            var maskedCount = 0
            try {
                frames.forEachIndexed { idx, frame ->
                    onProgress?.invoke((idx * 22) / frames.size, "Neural matting ${idx + 1}/${frames.size}…")
                    val fname = "frames/%04d.jpg".format(idx)
                    val mname = "masks/%04d.png".format(idx)
                    FileOutputStream(File(scanDir, fname)).use { frame.bitmap.compress(Bitmap.CompressFormat.JPEG, 94, it) }
                    val maskOk = segmenter?.savePersonMaskPng(
                        bitmap = frame.bitmap,
                        outFile = File(scanDir, mname),
                        includeClothes = (captureMode == "orbit"),
                    ) ?: false
                    if (maskOk) maskedCount++

                    val entry = JSONObject()
                        .put("bin", frame.binLabel)
                        .put("file", fname)
                        .put("sharpness", frame.sharpness)
                        .put("exposure", frame.exposure)
                    frame.metrics?.let { m ->
                        entry.put("yaw_deg", m.yawDeg)
                            .put("pitch_deg", m.pitchDeg)
                            .put("roll_deg", m.rollDeg)
                            .put("eye_openness", m.eyeOpenness)
                    }
                    if (maskOk) entry.put("mask_file", mname)
                    frameEntriesJson.put(entry)
                }
            } finally {
                segmenter?.close()
            }

            // Step 2: Real clean-room C++17 OpenCV incremental SfM + semi-dense multi-view stereo!
            // Solo selfie turns MUST mask out stationary background walls so SIFT locks ONLY onto the face/hair.
            val useMasksForSfm = (captureMode == "selfie") && maskedCount >= 3
            SplatTrainingService.updateProgress(context, scanId, 280, "Running OpenCV RootSIFT + PnP + MVS SfM…")
            onProgress?.invoke(24, "Running C++17 OpenCV SfM ($captureMode)…")
            val sfmRes = SfmNative.reconstruct(
                framesDir = framesDir.absolutePath,
                masksDir = masksDir.absolutePath,
                outDir = scanDir.absolutePath,
                useMasksForSfm = useMasksForSfm,
                focalHintPx = focalPx,
                maxImageDim = if (frames.size > 36) 768 else 960,
                denseMvs = true,
                callback = object : SfmProgressCallback {
                    override fun onProgress(pct: Int, stage: String) {
                        val mapped = 24 + (pct * 64) / 100
                        onProgress?.invoke(mapped, stage)
                        SplatTrainingService.updateProgress(context, scanId, mapped * 8, stage)
                    }
                },
            )

            val initPlyFile = File(scanDir, INIT_PLY_NAME)
            val transformsFile = File(scanDir, "transforms.json")
            val splatFile = File(scanDir, "scan.splat")
            val plyFile = File(scanDir, "scan.ply")
            val glbFile = File(scanDir, "avatar_arkit52.glb") // no fake procedural head generated

            val pointCount: Int
            if (sfmRes.ok && initPlyFile.isFile && transformsFile.isFile) {
                pointCount = (sfmRes.sparsePoints + sfmRes.densePoints).coerceAtLeast(1)
                // Also export compact 32-byte `.splat` + ASCII `scan.ply` straight from the REAL SfM cloud
                loadFullSplats(initPlyFile, maxSplats = 60_000)?.let { real ->
                    val rgbBytes = ByteArray(real.count * 3) { (real.colors[it].coerceIn(0f, 1f) * 255f).toInt().toByte() }
                    ParameNative.buildSplatAndPly(
                        posFlat = real.positions,
                        rgbBytes = rgbBytes,
                        imuUp = bestFrontal.imuUp,
                        minOpacity = 0.05f,
                        outSplatPath = splatFile.absolutePath,
                        outPlyPath = plyFile.absolutePath,
                    )
                }
            } else {
                // Honest error surfaced clearly — do NOT substitute a fake procedural sphere!
                throw IllegalStateException(
                    sfmRes.error.ifBlank {
                        "Multi-view SfM failed to register enough camera angles. Orbit slower around a still subject in bright even light."
                    },
                )
            }

            // Native Rust scorecard
            val scorecardJson = ParameNative.computeScorecard(
                totalBins = 24,
                sharpness = frames.map { it.sharpness }.toFloatArray(),
                symmetry = frames.map { it.symmetry }.toFloatArray(),
            )
            val grade = JSONObject(scorecardJson).optString("grade", "B")

            val exprDir = File(scanDir, "expressions")
            val exprMarksJson = JSONObject()
            if (expressionCaptures.isNotEmpty()) {
                exprDir.mkdirs()
                expressionCaptures.forEach { (label, pair) ->
                    val safeLabel = label.replace(Regex("[^a-zA-Z0-9_-]"), "_")
                    val (bmp, range) = pair
                    FileOutputStream(File(exprDir, "$safeLabel.jpg")).use {
                        bmp.compress(Bitmap.CompressFormat.JPEG, 92, it)
                    }
                    exprMarksJson.put(safeLabel, JSONArray(listOf(range.first, range.last)))
                }
            }

            val manifestObj = JSONObject()
                .put("schema_version", 2)
                .put("scan_id", scanId)
                .put("mode", "sfm_${captureMode}_3dgs")
                .put("sfm_registered_frames", sfmRes.registeredFrames)
                .put("sfm_mean_reproj_err_px", sfmRes.meanReprojErrPx)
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
            if (exprMarksJson.length() > 0) manifestObj.put("expression_marks_ms", exprMarksJson)
            val manifestFile = File(scanDir, "parame_capture.json")
            manifestFile.writeText(manifestObj.toString(2))

            // Hardware-backed provenance proof on real `.splat` bytes
            val splatBytes = if (splatFile.isFile) splatFile.readBytes() else initPlyFile.readBytes()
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

            // Self-contained offline `.html` 3D postcard from real SfM `.splat`
            val postcardFile = File(scanDir, "postcard.html")
            if (splatFile.isFile) {
                postcardFile.writeBytes(
                    ParameNative.buildPostcardHtml(
                        title = lookName.ifBlank { "ParaMe 3DGS Scan" },
                        subtitle = "$pointCount real 3D pts · ${sfmRes.registeredFrames}/${frames.size} cams · ${"%.2f".format(sfmRes.meanReprojErrPx)} px",
                        formatLabel = ".splat",
                        splatBytes = splatFile.readBytes(),
                        c2paVerified = signC2pa,
                    ),
                )
            }

            // Pack clean Brush / COLMAP / Nerfstudio dataset zip
            val bundleZipFile = File(scanDir, "capture_bundle.zip")
            writeBundleZip(bundleZipFile, manifestFile, transformsFile, c2paFile, initPlyFile, framesDir, masksDir, exprDir)

            val nowMs = System.currentTimeMillis()
            File(scanDir, "meta.json").writeText(
                JSONObject()
                    .put("scan_id", scanId)
                    .put("name", lookName.ifBlank { "3DGS ${frames.size} frames" })
                    .put("created_at_ms", nowMs)
                    .put("grade", grade)
                    .put("point_count", pointCount)
                    .put("frame_count", frames.size)
                    .put("proof_tier", proofTier)
                    .put("capture_mode", captureMode)
                    .put("sfm_registered_frames", sfmRes.registeredFrames)
                    .put("sfm_reproj_err_px", sfmRes.meanReprojErrPx)
                    .put("sfm_init_ply", INIT_PLY_NAME)
                    .toString(2),
            )

            onProgress?.invoke(100, "Real SfM complete — ${sfmRes.registeredFrames}/${frames.size} cams, $pointCount pts")

            return SavedScanSummary(
                scanId = scanId,
                name = lookName.ifBlank { "3DGS ${frames.size} frames" },
                createdAtMs = nowMs,
                grade = grade,
                pointCount = pointCount,
                frameCount = frames.size,
                dir = scanDir,
                plyFile = initPlyFile,
                splatFile = splatFile,
                glbFile = glbFile,
                postcardFile = postcardFile,
                bundleZipFile = bundleZipFile,
                c2paFile = c2paFile,
                thumbnailFile = thumbFile,
                proofTier = proofTier,
                captureMode = captureMode,
                sfmRegisteredFrames = sfmRes.registeredFrames,
                sfmReprojErrPx = sfmRes.meanReprojErrPx,
            )
        } finally {
            SplatTrainingService.stopForBuild(context)
        }
    }

    /**
     * Re-runs real Google MediaPipe `selfie_multiclass_256x256.tflite` masking + clean-room
     * OpenCV incremental SfM + semi-dense multi-view stereo directly on an existing scan's saved
     * `frames/` JPEGs — producing real `masks/%04d.png`, `transforms.json`, `init.ply`, and
     * `capture_bundle.zip` ready for Burn/Vulkan Brush training.
     */
    fun runNeuralSfmOnScan(
        context: Context,
        scan: SavedScanSummary,
        useMasksForSfm: Boolean = true,
        onProgress: ((pct: Int, stage: String) -> Unit)? = null,
    ): Pair<SfmRunResult, SavedScanSummary> {
        val framesDir = File(scan.dir, "frames")
        val masksDir = File(scan.dir, "masks").apply { mkdirs() }
        val frameFiles = framesDir.listFiles()
            ?.filter { it.isFile && (it.extension.equals("jpg", true) || it.extension.equals("jpeg", true) || it.extension.equals("png", true)) }
            ?.sortedBy { it.name }
            .orEmpty()
        require(frameFiles.size >= 3) { "Scan needs at least 3 saved frames in frames/." }

        val segmenter = runCatching { SelfieSegmenter(context) }.getOrNull()
        var imgW = 0
        var imgH = 0
        try {
            frameFiles.forEachIndexed { idx, file ->
                onProgress?.invoke((idx * 22) / frameFiles.size, "Neural matting ${idx + 1}/${frameFiles.size}…")
                val bmp = BitmapFactory.decodeFile(file.absolutePath) ?: return@forEachIndexed
                if (imgW == 0) { imgW = bmp.width; imgH = bmp.height }
                segmenter?.savePersonMaskPng(
                    bitmap = bmp,
                    outFile = File(masksDir, "${file.nameWithoutExtension}.png"),
                    includeClothes = !useMasksForSfm,
                )
                bmp.recycle()
            }
        } finally {
            segmenter?.close()
        }

        val sfmRes = SfmNative.reconstruct(
            framesDir = framesDir.absolutePath,
            masksDir = masksDir.absolutePath,
            outDir = scan.dir.absolutePath,
            useMasksForSfm = useMasksForSfm,
            focalHintPx = if (imgW > 0) maxOf(imgW, imgH) * 0.85f else 0f,
            maxImageDim = if (frameFiles.size > 36) 768 else 960,
            denseMvs = true,
            callback = object : SfmProgressCallback {
                override fun onProgress(pct: Int, stage: String) {
                    onProgress?.invoke(24 + (pct * 74) / 100, stage)
                }
            },
        )
        if (!sfmRes.ok) {
            return sfmRes to scan
        }

        val initPly = File(scan.dir, INIT_PLY_NAME)
        val transformsFile = File(scan.dir, "transforms.json")
        writeBundleZip(
            bundleZipFile = scan.bundleZipFile,
            manifestFile = File(scan.dir, "parame_capture.json"),
            transformsFile = transformsFile,
            c2paFile = scan.c2paFile,
            initPlyFile = initPly,
            framesDir = framesDir,
            masksDir = masksDir,
            exprDir = File(scan.dir, "expressions"),
        )
        val totalPts = sfmRes.sparsePoints + sfmRes.densePoints
        val metaFile = File(scan.dir, "meta.json")
        if (metaFile.isFile) {
            runCatching {
                val m = JSONObject(metaFile.readText())
                m.put("point_count", totalPts)
                m.put("sfm_registered_frames", sfmRes.registeredFrames)
                m.put("sfm_reproj_err_px", sfmRes.meanReprojErrPx)
                m.put("sfm_init_ply", INIT_PLY_NAME)
                m.remove("brush_ply") // clear stale pre-SfM fog cloud so viewer displays real SfM geometry
                metaFile.writeText(m.toString(2))
            }
        }
        val updated = scan.copy(
            plyFile = initPly,
            pointCount = totalPts,
            sfmRegisteredFrames = sfmRes.registeredFrames,
            sfmReprojErrPx = sfmRes.meanReprojErrPx,
        )
        onProgress?.invoke(100, "SfM ready: ${sfmRes.registeredFrames}/${sfmRes.totalFrames} cams, $totalPts real 3D pts")
        return sfmRes to updated
    }

    fun buildTalkingPostcard(scan: SavedScanSummary, audioFile: File): File {
        require(scan.splatFile.isFile) { "Scan splat file missing." }
        require(audioFile.isFile) { "Voice take file missing." }
        require(audioFile.length() <= 2_800_000L) {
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
        return File(scan.dir, "postcard_voice.html").also { it.writeBytes(htmlBytes) }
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
                for (idx in activeIndices) if (idx in 0 until count) arr[idx] = true
            }
        } else null

        var mx = 0f; var my = 0f; var mz = 0f
        for (i in 0 until count) {
            mx += cloud.positions[i * 3]; my += cloud.positions[i * 3 + 1]; mz += cloud.positions[i * 3 + 2]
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
            val px = cloud.positions[i * 3]; val py = cloud.positions[i * 3 + 1]; val pz = cloud.positions[i * 3 + 2]
            val r = sqrt((px - mx) * (px - mx) + (py - my) * (py - my) + (pz - mz) * (pz - mz))
            if (r <= cutR) {
                keptPos.add(px); keptPos.add(py); keptPos.add(pz)
                keptRgb.add(cloud.colors[i * 3]); keptRgb.add(cloud.colors[i * 3 + 1]); keptRgb.add(cloud.colors[i * 3 + 2])
            }
        }
        require(keptPos.size / 3 >= 12) { "Edit leaves too few points — undo or reduce the crop slider." }

        val tmpSplat = File(scan.dir, "scan.splat.tmp")
        val tmpPly = File(scan.dir, "scan.ply.tmp")
        val cropStats = JSONObject(
            ParameNative.buildSplatAndPly(
                posFlat = keptPos.toFloatArray(),
                rgbBytes = keptRgb.toByteArray(),
                imuUp = floatArrayOf(0f, 1f, 0f),
                minOpacity = 0.05f,
                outSplatPath = tmpSplat.absolutePath,
                outPlyPath = tmpPly.absolutePath,
            ),
        )
        if (!cropStats.optBoolean("ok", false)) {
            tmpSplat.delete(); tmpPly.delete()
            throw IllegalStateException(cropStats.optString("error", "Native edited export failed."))
        }
        val pointCount = cropStats.optInt("output_count", keptPos.size / 3)
        if (!tmpSplat.renameTo(scan.splatFile)) { tmpSplat.copyTo(scan.splatFile, overwrite = true); tmpSplat.delete() }
        val editedPly = File(scan.dir, "scan.ply")
        if (!tmpPly.renameTo(editedPly)) { tmpPly.copyTo(editedPly, overwrite = true); tmpPly.delete() }

        val metaFile = File(scan.dir, "meta.json")
        if (metaFile.isFile) {
            val meta = JSONObject(metaFile.readText())
            meta.put("point_count", pointCount)
            meta.remove("brush_ply")
            meta.remove("sfm_init_ply")
            metaFile.writeText(meta.toString(2))
        }
        return scan.copy(plyFile = editedPly, pointCount = pointCount)
    }

    fun saveCroppedScan(scan: SavedScanSummary, cloud: ScanCloudData, eraserFraction: Float): SavedScanSummary =
        saveEditedCloud(scan, cloud, activeIndices = null, eraserFraction = eraserFraction)

    fun renameScan(scan: SavedScanSummary, rawName: String): SavedScanSummary {
        val clean = rawName.trim().take(48).ifEmpty { scan.name }
        val metaFile = File(scan.dir, "meta.json")
        if (metaFile.isFile) {
            val meta = JSONObject(metaFile.readText())
            meta.put("name", clean)
            metaFile.writeText(meta.toString(2))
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
                    val sfmPly = m.optString("sfm_init_ply", "").takeIf { it.isNotBlank() }?.let { File(dir, it) }
                    val resolvedPly = when {
                        brushPly != null && brushPly.isFile -> brushPly
                        sfmPly != null && sfmPly.isFile -> sfmPly
                        else -> File(dir, "scan.ply")
                    }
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
                        captureMode = m.optString("capture_mode", "selfie"),
                        sfmRegisteredFrames = m.optInt("sfm_registered_frames", 0),
                        sfmReprojErrPx = m.optDouble("sfm_reproj_err_px", 0.0),
                    )
                }.getOrNull()
            }
            ?.sortedByDescending { it.createdAtMs }
            ?: emptyList()
    }

    fun loadScanCloud(plyFile: File): ScanCloudData? {
        val full = loadFullSplats(plyFile, maxSplats = 80_000)
        if (full != null) {
            val rgb = ByteArray(full.count * 3) {
                (full.colors[it].coerceIn(0f, 1f) * 255f).toInt().toByte()
            }
            return ScanCloudData(full.positions, rgb)
        }
        return null
    }

    /**
     * Parses full binary little-endian 3DGS PLY (`scale_0..2`, `rot_0..3`, `opacity`, `f_dc_0..2`,
     * optional `f_rest_0..8`) OR ASCII `scan.ply` without throwing away Gaussian covariances.
     */
    fun loadFullSplats(plyFile: File, maxSplats: Int = 60_000): GaussianSplatCloud? {
        if (!plyFile.isFile) return null
        val bytes = runCatching { plyFile.readBytes() }.getOrNull() ?: return null
        val marker = "end_header\n".toByteArray(Charsets.US_ASCII)
        val headerEnd = indexOfBytes(bytes, marker)
        if (headerEnd < 0) return null
        val headerStr = String(bytes, 0, headerEnd, Charsets.US_ASCII)
        val bodyStart = headerEnd + marker.size

        if (!headerStr.contains("format binary_little_endian")) {
            val pos = ArrayList<Float>(8192)
            val col = ArrayList<Float>(8192)
            String(bytes, bodyStart, bytes.size - bodyStart, Charsets.US_ASCII).lineSequence().forEach { raw ->
                val parts = raw.trim().split(' ')
                if (parts.size >= 6) {
                    val x = parts[0].toFloatOrNull() ?: return@forEach
                    val y = parts[1].toFloatOrNull() ?: return@forEach
                    val z = parts[2].toFloatOrNull() ?: return@forEach
                    val r = (parts[3].toIntOrNull() ?: 200).coerceIn(0, 255) / 255f
                    val g = (parts[4].toIntOrNull() ?: 160).coerceIn(0, 255) / 255f
                    val b = (parts[5].toIntOrNull() ?: 130).coerceIn(0, 255) / 255f
                    pos.add(x); pos.add(y); pos.add(z)
                    col.add(r); col.add(g); col.add(b)
                }
            }
            val n = pos.size / 3
            if (n == 0) return null
            return GaussianSplatCloud(
                count = n,
                positions = pos.toFloatArray(),
                scales = FloatArray(n * 3) { 0.008f },
                rotations = FloatArray(n * 4) { if (it % 4 == 0) 1f else 0f },
                colors = col.toFloatArray(),
                opacities = FloatArray(n) { 0.85f },
            )
        }

        var vertexCount = 0
        var inVertex = false
        val props = ArrayList<Pair<String, Int>>()
        headerStr.lineSequence().forEach { raw ->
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
        for ((name, sz) in props) { offsets[name] = stride; stride += sz }
        val ox = offsets["x"] ?: return null
        val oy = offsets["y"] ?: return null
        val oz = offsets["z"] ?: return null
        val os0 = offsets["scale_0"]; val os1 = offsets["scale_1"]; val os2 = offsets["scale_2"]
        val or0 = offsets["rot_0"]; val or1 = offsets["rot_1"]; val or2 = offsets["rot_2"]; val or3 = offsets["rot_3"]
        val od0 = offsets["f_dc_0"]; val od1 = offsets["f_dc_1"]; val od2 = offsets["f_dc_2"]
        val oop = offsets["opacity"]
        val oRest = (0 until 9).map { offsets["f_rest_$it"] }
        val hasSh1 = oRest.all { it != null }

        val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        val maxRead = ((bytes.size - bodyStart) / stride).coerceAtMost(vertexCount)
        val step = (maxRead / maxSplats).coerceAtLeast(1)
        val cap = (maxRead / step) + 1
        val pos = ArrayList<Float>(cap * 3)
        val scl = ArrayList<Float>(cap * 3)
        val rot = ArrayList<Float>(cap * 4)
        val col = ArrayList<Float>(cap * 3)
        val opa = ArrayList<Float>(cap)
        val sh1 = if (hasSh1) ArrayList<Float>(cap * 9) else null
        val shC0 = 0.28209479f

        var i = 0
        while (i < maxRead) {
            val base = bodyStart + i * stride
            val alpha = if (oop != null) {
                val rawOp = buf.getFloat(base + oop).coerceIn(-20f, 20f)
                1f / (1f + exp(-rawOp))
            } else 0.88f
            if (!alpha.isFinite() || alpha < 0.06f) { i += step; continue }
            val x = buf.getFloat(base + ox); val y = buf.getFloat(base + oy); val z = buf.getFloat(base + oz)
            if (!x.isFinite() || !y.isFinite() || !z.isFinite()) { i += step; continue }
            pos.add(x); pos.add(y); pos.add(z)
            if (os0 != null && os1 != null && os2 != null) {
                scl.add(exp(buf.getFloat(base + os0).coerceIn(-10f, -1.0f)))
                scl.add(exp(buf.getFloat(base + os1).coerceIn(-10f, -1.0f)))
                scl.add(exp(buf.getFloat(base + os2).coerceIn(-10f, -1.0f)))
            } else {
                scl.add(0.008f); scl.add(0.008f); scl.add(0.008f)
            }
            if (or0 != null && or1 != null && or2 != null && or3 != null) {
                val rw = buf.getFloat(base + or0); val rx = buf.getFloat(base + or1)
                val ry = buf.getFloat(base + or2); val rz = buf.getFloat(base + or3)
                val ql = sqrt(rw * rw + rx * rx + ry * ry + rz * rz).coerceAtLeast(1e-6f)
                rot.add(rw / ql); rot.add(rx / ql); rot.add(ry / ql); rot.add(rz / ql)
            } else {
                rot.add(1f); rot.add(0f); rot.add(0f); rot.add(0f)
            }
            if (od0 != null && od1 != null && od2 != null) {
                col.add((0.5f + shC0 * buf.getFloat(base + od0)).coerceIn(0f, 1f))
                col.add((0.5f + shC0 * buf.getFloat(base + od1)).coerceIn(0f, 1f))
                col.add((0.5f + shC0 * buf.getFloat(base + od2)).coerceIn(0f, 1f))
            } else {
                col.add(0.84f); col.add(0.72f); col.add(0.62f)
            }
            opa.add(alpha.coerceIn(0f, 1f))
            if (sh1 != null) for (ro in oRest) sh1.add(buf.getFloat(base + ro!!).coerceIn(-2f, 2f))
            i += step
        }
        val n = opa.size
        return if (n == 0) null else GaussianSplatCloud(
            count = n,
            positions = pos.toFloatArray(),
            scales = scl.toFloatArray(),
            rotations = rot.toFloatArray(),
            colors = col.toFloatArray(),
            opacities = opa.toFloatArray(),
            shRest = sh1?.toFloatArray(),
        )
    }

    private fun writeBundleZip(
        bundleZipFile: File,
        manifestFile: File,
        transformsFile: File,
        c2paFile: File,
        initPlyFile: File,
        framesDir: File,
        masksDir: File,
        exprDir: File,
    ) {
        ZipOutputStream(BufferedOutputStream(FileOutputStream(bundleZipFile))).use { zos ->
            listOf(manifestFile, transformsFile, c2paFile).filter { it.isFile }.forEach { f ->
                zos.putNextEntry(ZipEntry(f.name))
                f.inputStream().use { it.copyTo(zos) }
                zos.closeEntry()
            }
            if (initPlyFile.isFile) {
                zos.putNextEntry(ZipEntry(INIT_PLY_NAME))
                initPlyFile.inputStream().use { it.copyTo(zos) }
                zos.closeEntry()
            }
            if (framesDir.isDirectory) {
                framesDir.listFiles()?.sortedBy { it.name }?.forEach { f ->
                    zos.putNextEntry(ZipEntry("frames/${f.name}"))
                    f.inputStream().use { it.copyTo(zos) }
                    zos.closeEntry()
                }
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
    }

    private fun estimateLightProbe(bmp: Bitmap, lrSymmetry: Float): JSONObject {
        val w = bmp.width; val h = bmp.height
        val stepX = (w / 24).coerceAtLeast(1); val stepY = (h / 24).coerceAtLeast(1)
        var rSum = 0.0; var gSum = 0.0; var bSum = 0.0; var n = 0
        var y = 0
        while (y < h) {
            var x = 0
            while (x < w) {
                val c = bmp.getPixel(x, y)
                rSum += Color.red(c) / 255.0; gSum += Color.green(c) / 255.0; bSum += Color.blue(c) / 255.0; n++
                x += stepX
            }
            y += stepY
        }
        val mr = if (n > 0) rSum / n else 0.5
        val mg = if (n > 0) gSum / n else 0.5
        val mb = if (n > 0) bSum / n else 0.5
        val kelvin = (6500.0 / (mr / mb.coerceAtLeast(0.05)).coerceIn(0.6, 2.2)).toInt().coerceIn(2700, 8500)
        return JSONObject()
            .put("available", true)
            .put("kelvin_est", kelvin)
            .put("sh_l1_rgb", JSONArray().put(JSONArray(listOf(mr, mg, mb))))
            .put("lr_symmetry_ratio", lrSymmetry.coerceIn(0f, 1f))
    }

    private fun indexOfBytes(haystack: ByteArray, needle: ByteArray): Int {
        if (needle.isEmpty() || haystack.size < needle.size) return -1
        val limit = haystack.size - needle.size
        outer@ for (i in 0..limit) {
            for (j in needle.indices) if (haystack[i + j] != needle[j]) continue@outer
            return i
        }
        return -1
    }
}
