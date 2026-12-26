package app.parame.capture.ui

import android.annotation.SuppressLint
import android.content.Context
import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.opengl.Matrix
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import app.parame.capture.capture.GaussianSplatCloud
import app.parame.capture.capture.SceneLightPreset
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.nio.IntBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Hardware OpenGL ES 3.0 instanced **true 3D Gaussian Splatting** renderer:
 * projects full 3D covariance `Σ = R · diag(s²) · Rᵀ` into screen-space EWA ellipses,
 * sorts back-to-front dynamically as you orbit, and rasterizes soft overlapping
 * alpha-blended Gaussians (`exp(-0.5 * qᵀ Σ₂ᴅ⁻¹ q)`) with zero fixed-size dots.
 */
@Composable
fun RealSplatGlView(
    splats: GaussianSplatCloud,
    modifier: Modifier = Modifier,
    fxMode: String = "Natural",
    preset: SceneLightPreset = SceneLightPreset.ATELIER,
    ceramic: Boolean = false,
    autoOrbit: Boolean = false,
    eraserFraction: Float = 0f,
    activeIndices: IntArray? = null,
    toolMode: String = "orbit",
    onEraseSphere: ((center: FloatArray, radius: Float) -> Unit)? = null,
) {
    val renderer = remember { SplatGlRenderer() }

    LaunchedEffect(splats, fxMode, preset, ceramic, autoOrbit, eraserFraction, activeIndices, toolMode, onEraseSphere) {
        renderer.setState(splats, fxMode, preset, ceramic, autoOrbit, eraserFraction, activeIndices, toolMode, onEraseSphere)
    }

    var viewRef: InteractiveSplatGlSurfaceView? = remember { null }
    DisposableEffect(Unit) {
        onDispose {
            viewRef?.onPause()
            renderer.disposeQueued()
        }
    }

    AndroidView(
        modifier = modifier,
        factory = { ctx ->
            InteractiveSplatGlSurfaceView(ctx, renderer).also { v ->
                viewRef = v
                renderer.setState(splats, fxMode, preset, ceramic, autoOrbit, eraserFraction, activeIndices, toolMode, onEraseSphere)
            }
        },
        update = { v ->
            renderer.setState(splats, fxMode, preset, ceramic, autoOrbit, eraserFraction, activeIndices, toolMode, onEraseSphere)
            v.requestRender()
        },
    )
}

@SuppressLint("ViewConstructor")
private class InteractiveSplatGlSurfaceView(
    context: Context,
    private val renderer: SplatGlRenderer,
) : GLSurfaceView(context) {
    private var prevX = 0f
    private var prevY = 0f
    private var multiTouch = false

    private val scaleDetector = ScaleGestureDetector(
        context,
        object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
            override fun onScale(detector: ScaleGestureDetector): Boolean {
                renderer.applyZoom(detector.scaleFactor)
                return true
            }
        },
    )

    private val gestureDetector = GestureDetector(
        context,
        object : GestureDetector.SimpleOnGestureListener() {
            override fun onDoubleTap(e: MotionEvent): Boolean {
                renderer.resetView()
                return true
            }

            override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                renderer.handleTap(e.x, e.y)
                return true
            }
        },
    )

    init {
        setEGLContextClientVersion(3)
        setEGLConfigChooser(8, 8, 8, 8, 16, 0)
        preserveEGLContextOnPause = true
        setRenderer(renderer)
        renderMode = RENDERMODE_CONTINUOUSLY
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        scaleDetector.onTouchEvent(event)
        gestureDetector.onTouchEvent(event)
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                prevX = event.x; prevY = event.y; multiTouch = false
                renderer.onDragStart()
            }
            MotionEvent.ACTION_POINTER_DOWN -> multiTouch = true
            MotionEvent.ACTION_MOVE -> {
                if (!multiTouch && !scaleDetector.isInProgress && event.pointerCount == 1 && renderer.isOrbitMode()) {
                    renderer.applyOrbitDrag(event.x - prevX, event.y - prevY)
                    prevX = event.x; prevY = event.y
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                multiTouch = false
                renderer.onDragEnd()
            }
        }
        return true
    }
}

private class SplatGlRenderer : GLSurfaceView.Renderer {
    @Volatile private var pendingSplats: GaussianSplatCloud? = null
    @Volatile private var activeSplats: GaussianSplatCloud? = null
    @Volatile private var activeMask: BooleanArray? = null
    @Volatile private var pendingMaskRef: IntArray? = null
    @Volatile private var maskDirty = false
    @Volatile private var fxModeId = 0
    @Volatile private var keyRgb = floatArrayOf(0.96f, 0.90f, 0.78f)
    @Volatile private var ceramicBg = false
    @Volatile private var autoOrbit = false
    @Volatile private var eraserFraction = 0f
    @Volatile private var toolMode = "orbit"
    @Volatile private var onEraseSphere: ((FloatArray, Float) -> Unit)? = null

    @Volatile private var center = floatArrayOf(0f, 0f, 0f)
    @Volatile private var maxRadius = 0.2f
    @Volatile private var radii = FloatArray(0)
    @Volatile private var yaw = 0.08f
    @Volatile private var pitch = -0.04f
    @Volatile private var velYaw = 0f
    @Volatile private var zoom = 1f
    @Volatile private var dragging = false
    @Volatile private var pokeStrength = 0f
    @Volatile private var pokeCenter = floatArrayOf(0f, 0f, 0f)
    @Volatile private var shatter = 0f
    @Volatile private var disposePending = false

    private var program = 0
    private var vao = 0
    private var quadVbo = 0
    private var instPosVbo = 0
    private var instCovAVbo = 0 // 3D upper covariance (cxx, cxy, cxz)
    private var instCovBVbo = 0 // 3D upper covariance (cyy, cyz, czz)
    private var instColAlphaVbo = 0 // r, g, b, alpha
    private var instCount = 0

    private var sortOrder = IntArray(0)
    private var depthKeys = FloatArray(0)
    private var lastSortYaw = -999f
    private var lastSortPitch = -999f
    private var widthPx = 1
    private var heightPx = 1
    private var elapsedS = 0f
    private var lastFrameNs = 0L

    private val viewMat = FloatArray(16)
    private val projMat = FloatArray(16)

    // Uniforms
    private var uView = -1
    private var uProj = -1
    private var uViewport = -1
    private var uFocal = -1
    private var uCenter = -1
    private var uKeyColor = -1
    private var uFxMode = -1
    private var uTime = -1
    private var uShatter = -1
    private var uPokeCenter = -1
    private var uPokeStrength = -1
    private var uMaxR = -1

    fun setState(
        splats: GaussianSplatCloud,
        fxMode: String,
        preset: SceneLightPreset,
        ceramic: Boolean,
        orbit: Boolean,
        eraser: Float,
        indices: IntArray?,
        tool: String,
        eraseCb: ((FloatArray, Float) -> Unit)?,
    ) {
        if (splats !== activeSplats) {
            pendingSplats = splats
            pendingMaskRef = indices
            maskDirty = true
        } else if (indices !== pendingMaskRef) {
            pendingMaskRef = indices
            maskDirty = true
        }
        if (eraser != eraserFraction) {
            eraserFraction = eraser
            maskDirty = true
        }
        fxModeId = when (fxMode) {
            "Hologram" -> 1
            "Marble" -> 2
            "Gold" -> 3
            "Pointillist" -> 4
            "Shatter" -> 5
            else -> 0
        }
        keyRgb = floatArrayOf(
            ((preset.keyHex shr 16) and 0xFF) / 255f,
            ((preset.keyHex shr 8) and 0xFF) / 255f,
            (preset.keyHex and 0xFF) / 255f,
        )
        ceramicBg = ceramic
        autoOrbit = orbit
        toolMode = tool
        onEraseSphere = eraseCb
    }

    fun isOrbitMode(): Boolean = toolMode == "orbit"
    fun onDragStart() { dragging = true; velYaw = 0f }
    fun onDragEnd() { dragging = false }
    fun applyOrbitDrag(dx: Float, dy: Float) {
        val dYaw = dx * 0.0085f
        yaw += dYaw
        pitch = (pitch + dy * 0.007f).coerceIn(-1.10f, 1.10f)
        velYaw = dYaw * 0.65f
    }
    fun applyZoom(factor: Float) { zoom = (zoom * factor).coerceIn(0.6f, 2.5f) }
    fun resetView() { yaw = 0.06f; pitch = -0.04f; velYaw = 0f; zoom = 1f }
    fun disposeQueued() { disposePending = true }

    fun handleTap(tapX: Float, tapY: Float) {
        val s = activeSplats ?: return
        val hit = pickNearest(s, tapX, tapY) ?: return
        if (toolMode == "erase") {
            onEraseSphere?.invoke(hit, maxRadius * 0.16f)
        } else if (toolMode == "poke") {
            pokeCenter = hit
            pokeStrength = 1.0f
        }
    }

    private fun pickNearest(s: GaussianSplatCloud, tapX: Float, tapY: Float): FloatArray? {
        val vp = FloatArray(16)
        Matrix.multiplyMM(vp, 0, projMat, 0, viewMat, 0)
        val cutR = maxRadius * (1f - eraserFraction * 0.65f)
        val mask = activeMask
        var bestIdx = -1
        var bestDist2 = Float.MAX_VALUE
        var bestDepth = Float.MAX_VALUE
        val v = FloatArray(4)
        for (i in 0 until s.count) {
            if (radii[i] > cutR) continue
            if (mask != null && i < mask.size && !mask[i]) continue
            val wx = s.positions[i * 3]; val wy = s.positions[i * 3 + 1]; val wz = s.positions[i * 3 + 2]
            v[0] = wx - center[0]; v[1] = wy - center[1]; v[2] = wz - center[2]; v[3] = 1f
            val rx = vp[0] * v[0] + vp[4] * v[1] + vp[8] * v[2] + vp[12]
            val ry = vp[1] * v[0] + vp[5] * v[1] + vp[9] * v[2] + vp[13]
            val rz = vp[2] * v[0] + vp[6] * v[1] + vp[10] * v[2] + vp[14]
            val rw = vp[3] * v[0] + vp[7] * v[1] + vp[11] * v[2] + vp[15]
            if (rw <= 0.01f) continue
            val sx = ((rx / rw) * 0.5f + 0.5f) * widthPx
            val sy = (0.5f - (ry / rw) * 0.5f) * heightPx
            val d2 = (sx - tapX) * (sx - tapX) + (sy - tapY) * (sy - tapY)
            if (d2 < 46f * 46f && (d2 < bestDist2 || (d2 < bestDist2 + 25f && rz / rw < bestDepth))) {
                bestDist2 = d2
                bestDepth = rz / rw
                bestIdx = i
            }
        }
        return if (bestIdx >= 0) {
            floatArrayOf(s.positions[bestIdx * 3], s.positions[bestIdx * 3 + 1], s.positions[bestIdx * 3 + 2])
        } else null
    }

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glDisable(GLES30.GL_CULL_FACE)
        GLES30.glEnable(GLES30.GL_BLEND)
        // Premultiplied alpha blending matches true 3DGS front-to-back / back-to-front compositing
        GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE_MINUS_SRC_ALPHA)

        program = buildProgram(SPLAT_VERT, SPLAT_FRAG)
        uView = GLES30.glGetUniformLocation(program, "uView")
        uProj = GLES30.glGetUniformLocation(program, "uProj")
        uViewport = GLES30.glGetUniformLocation(program, "uViewport")
        uFocal = GLES30.glGetUniformLocation(program, "uFocal")
        uCenter = GLES30.glGetUniformLocation(program, "uCenter")
        uKeyColor = GLES30.glGetUniformLocation(program, "uKeyColor")
        uFxMode = GLES30.glGetUniformLocation(program, "uFxMode")
        uTime = GLES30.glGetUniformLocation(program, "uTime")
        uShatter = GLES30.glGetUniformLocation(program, "uShatter")
        uPokeCenter = GLES30.glGetUniformLocation(program, "uPokeCenter")
        uPokeStrength = GLES30.glGetUniformLocation(program, "uPokeStrength")
        uMaxR = GLES30.glGetUniformLocation(program, "uMaxR")

        activeSplats?.let { pendingSplats = it }
    }

    override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
        widthPx = width.coerceAtLeast(1)
        heightPx = height.coerceAtLeast(1)
        GLES30.glViewport(0, 0, widthPx, heightPx)
        val aspect = widthPx.toFloat() / heightPx.toFloat()
        Matrix.perspectiveM(projMat, 0, 38f, aspect, 0.05f, 12f)
    }

    override fun onDrawFrame(gl: GL10?) {
        val now = System.nanoTime()
        val dt = if (lastFrameNs == 0L) 0.016f else ((now - lastFrameNs) / 1_000_000_000f).coerceIn(0f, 0.05f)
        lastFrameNs = now
        elapsedS += dt

        if (disposePending) {
            releaseGl()
            disposePending = false
            return
        }

        pendingSplats?.let { s ->
            pendingSplats = null
            prepareSplats(s)
            maskDirty = true
        }

        if (!dragging) {
            if (autoOrbit && kotlin.math.abs(velYaw) < 0.002f) {
                yaw += dt * 0.34f
            } else {
                yaw += velYaw
                velYaw *= 0.91f
            }
        }
        val targetSh = if (fxModeId == 5) 0.80f else 0f
        shatter += (targetSh - shatter) * 0.12f
        if (pokeStrength > 0.002f) pokeStrength *= 0.90f

        val s = activeSplats
        if (ceramicBg) GLES30.glClearColor(0.91f, 0.89f, 0.85f, 1f)
        else GLES30.glClearColor(0.05f, 0.05f, 0.048f, 1f)
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)

        if (s == null || vao == 0) return

        val camDist = (maxRadius * 3.1f) / zoom.coerceIn(0.6f, 2.5f)
        val camX = sin(yaw) * cos(pitch) * camDist
        val camY = -sin(pitch) * camDist
        val camZ = cos(yaw) * cos(pitch) * camDist
        Matrix.setLookAtM(viewMat, 0, camX, camY, camZ, 0f, 0f, 0f, 0f, 1f, 0f)

        // Resort back-to-front whenever camera angle changed meaningfully or mask/crop changed
        val angleDelta = kotlin.math.abs(yaw - lastSortYaw) + kotlin.math.abs(pitch - lastSortPitch)
        if (maskDirty || angleDelta > 0.055f) {
            maskDirty = false
            lastSortYaw = yaw
            lastSortPitch = pitch
            sortAndUploadInstances(s)
        }
        if (instCount <= 0) return

        // Focal length in pixels from projMat[0], projMat[5]
        val fx = projMat[0] * widthPx * 0.5f
        val fy = projMat[5] * heightPx * 0.5f

        GLES30.glUseProgram(program)
        GLES30.glUniformMatrix4fv(uView, 1, false, viewMat, 0)
        GLES30.glUniformMatrix4fv(uProj, 1, false, projMat, 0)
        GLES30.glUniform2f(uViewport, widthPx.toFloat(), heightPx.toFloat())
        GLES30.glUniform2f(uFocal, fx, fy)
        GLES30.glUniform3f(uCenter, center[0], center[1], center[2])
        GLES30.glUniform3f(uKeyColor, keyRgb[0], keyRgb[1], keyRgb[2])
        GLES30.glUniform1i(uFxMode, fxModeId)
        GLES30.glUniform1f(uTime, elapsedS)
        GLES30.glUniform1f(uShatter, shatter)
        GLES30.glUniform3f(uPokeCenter, pokeCenter[0], pokeCenter[1], pokeCenter[2])
        GLES30.glUniform1f(uPokeStrength, pokeStrength)
        GLES30.glUniform1f(uMaxR, maxRadius)

        GLES30.glBindVertexArray(vao)
        GLES30.glDrawArraysInstanced(GLES30.GL_TRIANGLE_STRIP, 0, 4, instCount)
        GLES30.glBindVertexArray(0)
    }

    private fun prepareSplats(s: GaussianSplatCloud) {
        var mx = 0f; var my = 0f; var mz = 0f
        for (i in 0 until s.count) {
            mx += s.positions[i * 3]; my += s.positions[i * 3 + 1]; mz += s.positions[i * 3 + 2]
        }
        if (s.count > 0) { mx /= s.count; my /= s.count; mz /= s.count }
        center = floatArrayOf(mx, my, mz)

        val rArr = FloatArray(s.count)
        // Use 90th-percentile distance so a single outlier floater never shrinks the entire face
        for (i in 0 until s.count) {
            val dx = s.positions[i * 3] - mx
            val dy = s.positions[i * 3 + 1] - my
            val dz = s.positions[i * 3 + 2] - mz
            rArr[i] = sqrt(dx * dx + dy * dy + dz * dz)
        }
        val sortedR = rArr.copyOf().also { it.sort() }
        val p92 = if (sortedR.isNotEmpty()) sortedR[(sortedR.size * 0.92f).toInt().coerceIn(0, sortedR.lastIndex)] else 0.16f
        radii = rArr
        maxRadius = p92.coerceIn(0.08f, 1.5f)
        sortOrder = IntArray(s.count) { it }
        depthKeys = FloatArray(s.count)
        activeSplats = s

        if (vao == 0) {
            val vaos = IntArray(1)
            GLES30.glGenVertexArrays(1, vaos, 0)
            vao = vaos[0]
            val bufs = IntArray(5)
            GLES30.glGenBuffers(5, bufs, 0)
            quadVbo = bufs[0]; instPosVbo = bufs[1]; instCovAVbo = bufs[2]; instCovBVbo = bufs[3]; instColAlphaVbo = bufs[4]

            GLES30.glBindVertexArray(vao)
            val quad = floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f)
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, quadVbo)
            GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, quad.size * 4, allocFloat(quad), GLES30.GL_STATIC_DRAW)
            GLES30.glEnableVertexAttribArray(0)
            GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 0, 0)

            fun setupInstAttr(loc: Int, vbo: Int, comps: Int) {
                GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
                GLES30.glEnableVertexAttribArray(loc)
                GLES30.glVertexAttribPointer(loc, comps, GLES30.GL_FLOAT, false, 0, 0)
                GLES30.glVertexAttribDivisor(loc, 1)
            }
            setupInstAttr(1, instPosVbo, 3)
            setupInstAttr(2, instCovAVbo, 3)
            setupInstAttr(3, instCovBVbo, 3)
            setupInstAttr(4, instColAlphaVbo, 4)
            GLES30.glBindVertexArray(0)
        }
    }

    private fun sortAndUploadInstances(s: GaussianSplatCloud) {
        val mRef = pendingMaskRef
        val mask = if (mRef == null) null else BooleanArray(s.count).also { arr ->
            for (idx in mRef) if (idx in 0 until s.count) arr[idx] = true
        }
        activeMask = mask

        val cutR = maxRadius * (1.28f - eraserFraction * 0.90f)
        val cx = center[0]; val cy = center[1]; val cz = center[2]
        val vx = viewMat[2]; val vy = viewMat[6]; val vz = viewMat[10] // camera Z axis row

        var kept = 0
        for (i in 0 until s.count) {
            if (radii[i] > cutR) continue
            if (mask != null && !mask[i]) continue
            sortOrder[kept] = i
            val px = s.positions[i * 3] - cx
            val py = s.positions[i * 3 + 1] - cy
            val pz = s.positions[i * 3 + 2] - cz
            // Ascending Z in view space = farthest (-Z) FIRST (painter's back-to-front order)
            depthKeys[kept] = px * vx + py * vy + pz * vz
            kept++
        }
        if (kept <= 0) { instCount = 0; return }

        // Fast primitive quicksort on indices[0..kept)
        quickSortBackToFront(sortOrder, depthKeys, 0, kept - 1)

        val posArr = FloatArray(kept * 3)
        val covA = FloatArray(kept * 3)
        val covB = FloatArray(kept * 3)
        val colA = FloatArray(kept * 4)

        for (k in 0 until kept) {
            val i = sortOrder[k]
            posArr[k * 3] = s.positions[i * 3] - cx
            posArr[k * 3 + 1] = s.positions[i * 3 + 1] - cy
            posArr[k * 3 + 2] = s.positions[i * 3 + 2] - cz

            // Full 3D symmetric covariance Σ = R · diag(s²) · Rᵀ from quaternion (w, x, y, z)
            val w = s.rotations[i * 4]; val x = s.rotations[i * 4 + 1]
            val y = s.rotations[i * 4 + 2]; val z = s.rotations[i * 4 + 3]
            val sx = s.scales[i * 3].coerceIn(0.0015f, maxRadius * 0.25f)
            val sy = s.scales[i * 3 + 1].coerceIn(0.0015f, maxRadius * 0.25f)
            val sz = s.scales[i * 3 + 2].coerceIn(0.0015f, maxRadius * 0.25f)
            val sxx = sx * sx; val syy = sy * sy; val szz = sz * sz

            val r00 = 1f - 2f * (y * y + z * z); val r01 = 2f * (x * y - w * z); val r02 = 2f * (x * z + w * y)
            val r10 = 2f * (x * y + w * z); val r11 = 1f - 2f * (x * x + z * z); val r12 = 2f * (y * z - w * x)
            val r20 = 2f * (x * z - w * y); val r21 = 2f * (y * z + w * x); val r22 = 1f - 2f * (x * x + y * y)

            covA[k * 3] = r00 * r00 * sxx + r01 * r01 * syy + r02 * r02 * szz
            covA[k * 3 + 1] = r00 * r10 * sxx + r01 * r11 * syy + r02 * r12 * szz
            covA[k * 3 + 2] = r00 * r20 * sxx + r01 * r21 * syy + r02 * r22 * szz
            covB[k * 3] = r10 * r10 * sxx + r11 * r11 * syy + r12 * r12 * szz
            covB[k * 3 + 1] = r10 * r20 * sxx + r11 * r21 * syy + r12 * r22 * szz
            covB[k * 3 + 2] = r20 * r20 * sxx + r21 * r21 * syy + r22 * r22 * szz

            colA[k * 4] = s.colors[i * 3]
            colA[k * 4 + 1] = s.colors[i * 3 + 1]
            colA[k * 4 + 2] = s.colors[i * 3 + 2]
            colA[k * 4 + 3] = s.opacities[i]
        }

        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, instPosVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, posArr.size * 4, allocFloat(posArr), GLES30.GL_DYNAMIC_DRAW)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, instCovAVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, covA.size * 4, allocFloat(covA), GLES30.GL_DYNAMIC_DRAW)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, instCovBVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, covB.size * 4, allocFloat(covB), GLES30.GL_DYNAMIC_DRAW)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, instColAlphaVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, colA.size * 4, allocFloat(colA), GLES30.GL_DYNAMIC_DRAW)
        instCount = kept
    }

    private fun quickSortBackToFront(ids: IntArray, keys: FloatArray, lo: Int, hi: Int) {
        if (lo >= hi) return
        var i = lo; var j = hi
        val pivot = keys[(lo + hi) ushr 1]
        while (i <= j) {
            while (keys[i] < pivot) i++
            while (keys[j] > pivot) j--
            if (i <= j) {
                val ti = ids[i]; ids[i] = ids[j]; ids[j] = ti
                val tk = keys[i]; keys[i] = keys[j]; keys[j] = tk
                i++; j--
            }
        }
        if (lo < j) quickSortBackToFront(ids, keys, lo, j)
        if (i < hi) quickSortBackToFront(ids, keys, i, hi)
    }

    private fun releaseGl() {
        if (vao != 0) { GLES30.glDeleteVertexArrays(1, intArrayOf(vao), 0); vao = 0 }
        val bs = intArrayOf(quadVbo, instPosVbo, instCovAVbo, instCovBVbo, instColAlphaVbo).filter { it != 0 }.toIntArray()
        if (bs.isNotEmpty()) GLES30.glDeleteBuffers(bs.size, bs, 0)
        if (program != 0) { GLES30.glDeleteProgram(program); program = 0 }
        quadVbo = 0; instPosVbo = 0; instCovAVbo = 0; instCovBVbo = 0; instColAlphaVbo = 0
        instCount = 0
    }

    companion object {
        private const val SPLAT_VERT = """#version 300 es
            layout(location = 0) in vec2 aCorner;
            layout(location = 1) in vec3 aPos;
            layout(location = 2) in vec3 aCovA; // cxx, cxy, cxz
            layout(location = 3) in vec3 aCovB; // cyy, cyz, czz
            layout(location = 4) in vec4 aColAlpha;

            uniform mat4 uView;
            uniform mat4 uProj;
            uniform vec2 uViewport;
            uniform vec2 uFocal;
            uniform vec3 uCenter;
            uniform float uShatter;
            uniform float uTime;
            uniform vec3 uPokeCenter;
            uniform float uPokeStrength;
            uniform float uMaxR;

            out vec2 vQuad;
            out vec4 vColAlpha;

            void main() {
                vec3 p = aPos;
                if (uPokeStrength > 0.005) {
                    vec3 dVec = (p + uCenter) - uPokeCenter;
                    float d = length(dVec);
                    float fall = exp(-(d * d) / max(uMaxR * uMaxR * 0.14, 0.0005));
                    float rip = sin(d / max(uMaxR, 0.05) * 16.0 - uTime * 15.0) * uPokeStrength * fall * uMaxR * 0.08;
                    p.z += rip;
                    p.y += rip * 0.30;
                }
                if (uShatter > 0.005) {
                    p += p * uShatter * 0.65;
                    p.y += sin(uTime * 2.1 + float(gl_InstanceID) * 0.7) * uShatter * 0.015;
                }

                vec4 cam = uView * vec4(p, 1.0);
                float tz = -cam.z;
                if (tz < 0.06) {
                    gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
                    return;
                }

                mat3 Vrk = mat3(
                    aCovA.x, aCovA.y, aCovA.z,
                    aCovA.y, aCovB.x, aCovB.y,
                    aCovA.z, aCovB.y, aCovB.z
                );
                mat3 W = mat3(uView);
                mat3 J = mat3(
                    uFocal.x / tz, 0.0, 0.0,
                    0.0, uFocal.y / tz, 0.0,
                    uFocal.x * cam.x / (tz * tz), uFocal.y * cam.y / (tz * tz), 0.0
                );
                mat3 T = J * W;
                mat3 cov = T * Vrk * transpose(T);
                // Low-pass anti-aliasing filter keeps distant Gaussians smooth instead of shimmering
                float c00 = cov[0][0] + 0.35;
                float c01 = cov[0][1];
                float c11 = cov[1][1] + 0.35;

                // Eigen-decompose 2x2 screen covariance into oriented ellipse axes
                float mid = 0.5 * (c00 + c11);
                float disc = sqrt(max(0.01, (c00 - c11) * (c00 - c11) * 0.25 + c01 * c01));
                float lam1 = max(0.25, mid + disc);
                float lam2 = max(0.25, mid - disc);
                vec2 v1 = (abs(c01) > 1e-4) ? normalize(vec2(lam1 - c11, c01)) : vec2(1.0, 0.0);
                vec2 v2 = vec2(-v1.y, v1.x);

                // Clamp screen radius to avoid single giant floater overdraw stalls
                vec2 axis1 = v1 * min(sqrt(lam1) * 2.6, 68.0);
                vec2 axis2 = v2 * min(sqrt(lam2) * 2.6, 68.0);

                vec4 clip = uProj * cam;
                vec2 ndc = clip.xy / clip.w;
                vec2 offsetPx = aCorner.x * axis1 + aCorner.y * axis2;
                vec2 ndcOff = (offsetPx * 2.0) / uViewport;

                gl_Position = vec4(ndc + ndcOff, 0.0, 1.0);
                vQuad = aCorner * 2.6;
                vColAlpha = aColAlpha;
            }
        """

        private const val SPLAT_FRAG = """#version 300 es
            precision highp float;
            in vec2 vQuad;
            in vec4 vColAlpha;

            uniform vec3 uKeyColor;
            uniform int uFxMode;
            uniform float uTime;

            out vec4 fragColor;

            void main() {
                float r2 = dot(vQuad, vQuad);
                if (r2 > 6.76) discard;
                float g = exp(-0.5 * r2);
                float alpha = clamp(vColAlpha.a * g, 0.0, 0.99);
                if (alpha < 0.008) discard;

                vec3 c = vColAlpha.rgb;
                float lum = dot(c, vec3(0.2126, 0.7152, 0.0722));
                if (uFxMode == 1) {
                    float scan = 0.65 + 0.35 * sin(gl_FragCoord.y * 0.14 - uTime * 5.0);
                    c = vec3(1.0, 0.36 + 0.42 * scan, 0.18 + 0.22 * scan);
                } else if (uFxMode == 2) {
                    float m = clamp(lum, 0.14, 1.0);
                    c = vec3(m * 0.96, m * 0.94, m * 0.90);
                } else if (uFxMode == 3) {
                    c = vec3(0.55 + lum * 0.45, 0.38 + lum * 0.46, 0.12 + lum * 0.28);
                } else if (uFxMode == 4) {
                    c = c * mix(vec3(1.0), uKeyColor, 0.25) * 1.08;
                } else {
                    c = c * mix(vec3(1.0), uKeyColor, 0.22);
                }
                // Premultiplied alpha output
                fragColor = vec4(c * alpha, alpha);
            }
        """

        private fun allocFloat(arr: FloatArray): FloatBuffer =
            ByteBuffer.allocateDirect(arr.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply {
                put(arr); position(0)
            }

        private fun buildProgram(vertSrc: String, fragSrc: String): Int {
            val vs = GLES30.glCreateShader(GLES30.GL_VERTEX_SHADER).also {
                GLES30.glShaderSource(it, vertSrc); GLES30.glCompileShader(it)
                val ok = IntArray(1); GLES30.glGetShaderiv(it, GLES30.GL_COMPILE_STATUS, ok, 0)
                if (ok[0] == 0) android.util.Log.e("RealSplatGlView", "VS error: ${GLES30.glGetShaderInfoLog(it)}")
            }
            val fs = GLES30.glCreateShader(GLES30.GL_FRAGMENT_SHADER).also {
                GLES30.glShaderSource(it, fragSrc); GLES30.glCompileShader(it)
                val ok = IntArray(1); GLES30.glGetShaderiv(it, GLES30.GL_COMPILE_STATUS, ok, 0)
                if (ok[0] == 0) android.util.Log.e("RealSplatGlView", "FS error: ${GLES30.glGetShaderInfoLog(it)}")
            }
            return GLES30.glCreateProgram().also {
                GLES30.glAttachShader(it, vs); GLES30.glAttachShader(it, fs); GLES30.glLinkProgram(it)
                val ok = IntArray(1); GLES30.glGetProgramiv(it, GLES30.GL_LINK_STATUS, ok, 0)
                if (ok[0] == 0) android.util.Log.e("RealSplatGlView", "Link error: ${GLES30.glGetProgramInfoLog(it)}")
                GLES30.glDeleteShader(vs); GLES30.glDeleteShader(fs)
            }
        }
    }
}
