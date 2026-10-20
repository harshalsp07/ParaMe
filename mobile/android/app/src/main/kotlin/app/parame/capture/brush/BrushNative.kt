package app.parame.capture.brush

import org.json.JSONObject

data class VulkanGpuInfo(
    val ok: Boolean,
    val name: String = "",
    val backend: String = "",
    val deviceType: String = "",
    val driver: String = "",
    val driverInfo: String = "",
    val error: String = "",
)

data class BrushTrainResult(
    val ok: Boolean,
    val exportedPly: String? = null,
    val iter: Int = 0,
    val numSplats: Int = 0,
    val elapsedMs: Long = 0L,
    val cancelled: Boolean = false,
    val error: String = "",
)

interface BrushProgressCallback {
    fun onProgress(iter: Int, totalIters: Int, numSplats: Int, stage: String)
}

/**
 * Optional native bridge to `libparame_brush.so` (`ArthurBrussee/brush`, Apache-2.0 —
 * Burn + CubeCL + wgpu Vulkan 3D Gaussian Splatting on-device trainer).
 */
object BrushNative {
    val isAvailable: Boolean = runCatching {
        System.loadLibrary("parame_brush")
        true
    }.getOrDefault(false)

    private external fun probeVulkanInfo(): String

    private external fun trainDatasetVulkan(
        datasetPath: String,
        outDir: String,
        totalSteps: Int,
        maxResolution: Int,
        maxSplats: Int,
        refineEvery: Int,
        callback: BrushProgressCallback,
    ): String

    external fun requestCancel()

    fun probeGpu(): VulkanGpuInfo {
        if (!isAvailable) {
            return VulkanGpuInfo(ok = false, error = "libparame_brush.so not packaged in this build")
        }
        return runCatching {
            val j = JSONObject(probeVulkanInfo())
            VulkanGpuInfo(
                ok = j.optBoolean("ok", false),
                name = j.optString("name", ""),
                backend = j.optString("backend", ""),
                deviceType = j.optString("device_type", ""),
                driver = j.optString("driver", ""),
                driverInfo = j.optString("driver_info", ""),
                error = j.optString("error", ""),
            )
        }.getOrElse { VulkanGpuInfo(ok = false, error = it.message ?: "Probe failed") }
    }

    fun train(
        datasetPath: String,
        outDir: String,
        totalSteps: Int,
        maxResolution: Int,
        maxSplats: Int,
        refineEvery: Int,
        callback: BrushProgressCallback,
    ): BrushTrainResult {
        if (!isAvailable) {
            return BrushTrainResult(ok = false, error = "Burn/Vulkan trainer library not loaded")
        }
        return runCatching {
            val j = JSONObject(
                trainDatasetVulkan(
                    datasetPath = datasetPath,
                    outDir = outDir,
                    totalSteps = totalSteps,
                    maxResolution = maxResolution,
                    maxSplats = maxSplats,
                    refineEvery = refineEvery,
                    callback = callback,
                ),
            )
            BrushTrainResult(
                ok = j.optBoolean("ok", false),
                exportedPly = j.optString("exported_ply").takeIf { it.isNotBlank() },
                iter = j.optInt("iter", 0),
                numSplats = j.optInt("num_splats", 0),
                elapsedMs = j.optLong("elapsed_ms", 0L),
                cancelled = j.optBoolean("cancelled", false),
                error = j.optString("error", ""),
            )
        }.getOrElse { BrushTrainResult(ok = false, error = it.message ?: "Training failed") }
    }
}
