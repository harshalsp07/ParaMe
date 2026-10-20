package app.parame.capture.nativebridge

/**
 * Direct JNI bridge to `libparame_capture_core.so` (Rust + `twin-core`, `arm64-v8a`).
 */
object ParameNative {
    init {
        System.loadLibrary("parame_capture_core")
    }

    external fun scoreFrameQa(
        rgbBytes: ByteArray,
        width: Int,
        height: Int,
        yawDeg: Float,
        pitchDeg: Float,
        rollDeg: Float,
        eyeOpenness: Float,
    ): String

    external fun computeScorecard(
        totalBins: Int,
        sharpness: FloatArray,
        symmetry: FloatArray,
    ): String

    external fun refineHairMask(
        rgbBytes: ByteArray,
        maskBytes: ByteArray,
        width: Int,
        height: Int,
        radius: Int,
        eps: Float,
    ): ByteArray

    external fun buildSplatAndPly(
        posFlat: FloatArray,
        rgbBytes: ByteArray,
        imuUp: FloatArray,
        minOpacity: Float,
        outSplatPath: String,
        outPlyPath: String,
    ): String

    external fun buildPostcardHtml(
        title: String,
        subtitle: String,
        formatLabel: String,
        splatBytes: ByteArray,
        c2paVerified: Boolean,
    ): ByteArray

    external fun buildPostcardHtmlWithAudio(
        title: String,
        subtitle: String,
        formatLabel: String,
        splatBytes: ByteArray,
        audioBytes: ByteArray,
        audioMime: String,
        c2paVerified: Boolean,
    ): ByteArray

    external fun buildC2paAssertion(
        manifestJson: String,
        assetBytes: ByteArray,
        hwAttested: Boolean,
    ): String

    external fun encodeLiveLinkUdp61(
        deviceId: String,
        frameNum: Int,
        arkit52: FloatArray,
        headYpr: FloatArray,
        eyeLeftYpr: FloatArray,
        eyeRightYpr: FloatArray,
    ): ByteArray

    external fun encodeVmcBlendVal(
        name: String,
        value: Float,
    ): ByteArray

    external fun encodeVmcBlendApply(): ByteArray

    external fun encodeVmcRootPos(
        name: String,
        pos: FloatArray,
        quatXyzw: FloatArray,
    ): ByteArray

    external fun eraserCreate(posFlat: FloatArray): Long

    external fun eraserApplySphere(sessionId: Long, center: FloatArray, radius: Float): Int

    external fun eraserCropCylinder(
        sessionId: Long,
        centerXz: FloatArray,
        radius: Float,
        minY: Float,
        maxY: Float,
    ): Int

    external fun eraserUndo(sessionId: Long): Boolean

    external fun eraserRedo(sessionId: Long): Boolean

    external fun eraserActiveIndices(sessionId: Long): IntArray

    external fun eraserDestroy(sessionId: Long)

    external fun zeroNeutral(restingArkit52: FloatArray)

    external fun stepPuppet(
        nowMs: Double,
        micEnergy: Float,
        rawArkit52: FloatArray,
    ): FloatArray
}
