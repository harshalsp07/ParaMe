package app.parame.capture.capture

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import com.google.mediapipe.framework.image.BitmapImageBuilder
import com.google.mediapipe.framework.image.ByteBufferExtractor
import com.google.mediapipe.tasks.core.BaseOptions
import com.google.mediapipe.tasks.core.Delegate
import com.google.mediapipe.tasks.vision.core.RunningMode
import com.google.mediapipe.tasks.vision.imagesegmenter.ImageSegmenter
import java.io.File
import java.io.FileOutputStream

/**
 * Real neural person/hair/face segmentation using Google MediaPipe `selfie_multiclass_256x256.tflite`
 * (Apache-2.0, zero Play Services, runs 100% offline on-device).
 *
 * Classes emitted by `selfie_multiclass_256x256`:
 *   0 = background, 1 = hair, 2 = body-skin, 3 = face-skin, 4 = clothes, 5 = accessories
 */
class SelfieSegmenter(context: Context) {
    private val segmenter: ImageSegmenter

    init {
        val base = BaseOptions.builder()
            .setModelAssetPath("selfie_multiclass_256x256.tflite")
            .setDelegate(Delegate.CPU)
            .build()
        val opts = ImageSegmenter.ImageSegmenterOptions.builder()
            .setBaseOptions(base)
            .setRunningMode(RunningMode.IMAGE)
            .setOutputCategoryMask(true)
            .setOutputConfidenceMasks(false)
            .build()
        segmenter = ImageSegmenter.createFromOptions(context, opts)
    }

    /**
     * Generates a crisp foreground alpha mask (white = keep subject, black = remove background)
     * resized cleanly to `outWidth x outHeight` and saved as PNG.
     */
    fun savePersonMaskPng(
        bitmap: Bitmap,
        outFile: File,
        includeClothes: Boolean = true,
    ): Boolean = runCatching {
        val mpImage = BitmapImageBuilder(bitmap).build()
        val result = segmenter.segment(mpImage)
        val catOpt = result.categoryMask()
        if (!catOpt.isPresent) return false
        val maskImg = catOpt.get()
        val mw = maskImg.width
        val mh = maskImg.height
        val bb = ByteBufferExtractor.extract(maskImg)
        bb.rewind()

        val pixels = IntArray(mw * mh)
        var fgCount = 0
        for (i in pixels.indices) {
            val cls = bb.get().toInt() and 0xFF
            // Keep hair(1), body-skin(2), face-skin(3), accessories(5), and optionally clothes(4)
            val keep = cls == 1 || cls == 2 || cls == 3 || cls == 5 || (includeClothes && cls == 4)
            if (keep) fgCount++
            val v = if (keep) 255 else 0
            pixels[i] = Color.argb(255, v, v, v)
        }
        // Reject degenerate empty mask so we never wipe out an entire frame
        if (fgCount < (mw * mh) / 40) return false

        val rawBmp = Bitmap.createBitmap(mw, mh, Bitmap.Config.ARGB_8888)
        rawBmp.setPixels(pixels, 0, mw, 0, 0, mw, mh)
        val finalBmp = if (mw != bitmap.width || mh != bitmap.height) {
            Bitmap.createScaledBitmap(rawBmp, bitmap.width, bitmap.height, true).also { rawBmp.recycle() }
        } else {
            rawBmp
        }
        outFile.parentFile?.mkdirs()
        FileOutputStream(outFile).use { finalBmp.compress(Bitmap.CompressFormat.PNG, 92, it) }
        finalBmp.recycle()
        true
    }.getOrDefault(false)

    fun close() {
        runCatching { segmenter.close() }
    }
}
