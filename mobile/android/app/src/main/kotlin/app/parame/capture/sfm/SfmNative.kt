package app.parame.capture.sfm

import org.json.JSONObject

data class SfmRunResult(
    val ok: Boolean,
    val error: String = "",
    val totalFrames: Int = 0,
    val registeredFrames: Int = 0,
    val sparsePoints: Int = 0,
    val densePoints: Int = 0,
    val meanReprojErrPx: Double = 0.0,
    val elapsedMs: Long = 0L,
    val transformsPath: String? = null,
    val initPlyPath: String? = null,
)

interface SfmProgressCallback {
    fun onProgress(pct: Int, stage: String)
}

/**
 * Native bridge to our clean-room Apache-2.0 C++17 + OpenCV 4.10.0 incremental SfM &
 * semi-dense multi-view stereo engine (`libparame_sfm.so`).
 */
object SfmNative {
    val isAvailable: Boolean = runCatching {
        System.loadLibrary("parame_sfm")
        true
    }.getOrDefault(false)

    external fun requestCancel()

    private external fun runIncrementalSfm(
        framesDir: String,
        masksDir: String,
        outDir: String,
        useMasksForSfm: Boolean,
        focalHintPx: Float,
        maxImageDim: Int,
        denseMvs: Boolean,
        callback: SfmProgressCallback?,
    ): String

    fun reconstruct(
        framesDir: String,
        masksDir: String,
        outDir: String,
        useMasksForSfm: Boolean,
        focalHintPx: Float = 0f,
        maxImageDim: Int = 960,
        denseMvs: Boolean = true,
        callback: SfmProgressCallback? = null,
    ): SfmRunResult {
        if (!isAvailable) {
            return SfmRunResult(ok = false, error = "libparame_sfm.so not packaged in this APK")
        }
        return runCatching {
            val json = runIncrementalSfm(
                framesDir = framesDir,
                masksDir = masksDir,
                outDir = outDir,
                useMasksForSfm = useMasksForSfm,
                focalHintPx = focalHintPx,
                maxImageDim = maxImageDim,
                denseMvs = denseMvs,
                callback = callback,
            )
            val j = JSONObject(json)
            SfmRunResult(
                ok = j.optBoolean("ok", false),
                error = j.optString("error", ""),
                totalFrames = j.optInt("total_frames", 0),
                registeredFrames = j.optInt("registered_frames", 0),
                sparsePoints = j.optInt("sparse_points", 0),
                densePoints = j.optInt("dense_points", 0),
                meanReprojErrPx = j.optDouble("mean_reproj_err_px", 0.0),
                elapsedMs = j.optLong("elapsed_ms", 0L),
                transformsPath = j.optString("transforms_path").takeIf { it.isNotBlank() },
                initPlyPath = j.optString("init_ply_path").takeIf { it.isNotBlank() },
            )
        }.getOrElse { SfmRunResult(ok = false, error = it.message ?: "SfM execution failed") }
    }
}
