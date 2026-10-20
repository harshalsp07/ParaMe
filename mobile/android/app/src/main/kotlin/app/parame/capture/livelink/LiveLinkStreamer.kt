package app.parame.capture.livelink

import app.parame.capture.capture.ARKIT_52_NAMES
import app.parame.capture.nativebridge.ParameNative
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Real UDP streamer sending 60 Hz Unreal Live Link Face (61-ch) or VMC/VTube Studio OSC packets
 * encoded by our native Rust `libparame_capture_core.so` and smoothed via `twin-core`.
 *
 * All DNS resolution and DatagramSocket I/O run off the Android main thread.
 */
class LiveLinkStreamer {
    @Volatile
    private var socket: DatagramSocket? = null

    @Volatile
    private var targetAddr: InetAddress? = null

    @Volatile
    private var targetPort: Int = 11111

    @Volatile
    private var protocol: String = "unreal"

    @Volatile
    var isStreaming: Boolean = false
        private set

    @Volatile
    var lastError: String? = null
        private set

    private val sendExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "parame-livelink-udp").apply { isDaemon = true }
    }

    val packetsSent = AtomicLong(0L)
    private val frameCounter = AtomicInteger(0)

    fun start(host: String, port: Int, mode: String) {
        stop()
        val cleanHost = host.trim()
        require(cleanHost.isNotEmpty()) { "Enter receiver IP or hostname" }
        val resolved = InetAddress.getByName(cleanHost)
        targetAddr = resolved
        targetPort = port.coerceIn(1, 65535)
        protocol = mode
        lastError = null
        socket = DatagramSocket()
        packetsSent.set(0L)
        frameCounter.set(0)
        isStreaming = true
    }

    fun sendFrame(
        nowMs: Double,
        rawArkit52: FloatArray,
        headYprRad: FloatArray,
        eyeLeftYpr: FloatArray,
        eyeRightYpr: FloatArray,
        useSmoothing: Boolean,
        onSent: ((Long) -> Unit)? = null,
    ) {
        if (!isStreaming) return
        val arkitCopy = rawArkit52.copyOf()
        val headCopy = headYprRad.copyOf()
        val eyeLCopy = eyeLeftYpr.copyOf()
        val eyeRCopy = eyeRightYpr.copyOf()
        sendExecutor.execute {
            val sock = socket ?: return@execute
            val addr = targetAddr ?: return@execute
            if (!isStreaming || sock.isClosed) return@execute
            runCatching {
                val driven52 = if (useSmoothing) {
                    val out60 = ParameNative.stepPuppet(nowMs, 0f, arkitCopy)
                    out60.copyOfRange(0, 52)
                } else {
                    arkitCopy
                }

                val frameNum = frameCounter.incrementAndGet()
                if (protocol == "unreal") {
                    val payload = ParameNative.encodeLiveLinkUdp61(
                        deviceId = "ParaMeCapture",
                        frameNum = frameNum,
                        arkit52 = driven52,
                        headYpr = headCopy,
                        eyeLeftYpr = eyeLCopy,
                        eyeRightYpr = eyeRCopy,
                    )
                    sock.send(DatagramPacket(payload, payload.size, addr, targetPort))
                    val count = packetsSent.incrementAndGet()
                    onSent?.invoke(count)
                } else {
                    // Send Head bone orientation via /VMC/Ext/Root/Pos, then blendshapes, then /VMC/Ext/Blend/Apply
                    val q = eulerYprToQuatXyzw(headCopy[0], headCopy[1], headCopy[2])
                    val rootPkt = ParameNative.encodeVmcRootPos("Head", floatArrayOf(0f, 1.6f, 0f), q)
                    sock.send(DatagramPacket(rootPkt, rootPkt.size, addr, targetPort))
                    packetsSent.incrementAndGet()
                    for (i in 0 until 52) {
                        val value = driven52[i]
                        if (value < 0.01f && frameNum % 6 != 0) continue
                        val payload = ParameNative.encodeVmcBlendVal(ARKIT_52_NAMES[i], value)
                        sock.send(DatagramPacket(payload, payload.size, addr, targetPort))
                        packetsSent.incrementAndGet()
                    }
                    val applyPkt = ParameNative.encodeVmcBlendApply()
                    sock.send(DatagramPacket(applyPkt, applyPkt.size, addr, targetPort))
                    packetsSent.incrementAndGet()
                    onSent?.invoke(packetsSent.get())
                }
                lastError = null
            }.onFailure { err ->
                lastError = err.message ?: err.javaClass.simpleName
            }
        }
    }

    private fun eulerYprToQuatXyzw(yaw: Float, pitch: Float, roll: Float): FloatArray {
        val cy = kotlin.math.cos(yaw * 0.5f)
        val sy = kotlin.math.sin(yaw * 0.5f)
        val cp = kotlin.math.cos(pitch * 0.5f)
        val sp = kotlin.math.sin(pitch * 0.5f)
        val cr = kotlin.math.cos(roll * 0.5f)
        val sr = kotlin.math.sin(roll * 0.5f)
        return floatArrayOf(
            sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
            cr * cp * cy + sr * sp * sy,
        )
    }

    fun stop() {
        isStreaming = false
        runCatching { socket?.close() }
        socket = null
        targetAddr = null
    }

    fun close() {
        stop()
        sendExecutor.shutdownNow()
    }
}
