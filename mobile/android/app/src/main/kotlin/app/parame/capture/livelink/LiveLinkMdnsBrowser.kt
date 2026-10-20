package app.parame.capture.livelink

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build

data class DiscoveredLiveReceiver(
    val name: String,
    val host: String,
    val port: Int,
    val protocol: String, // "unreal" | "vmc"
    val serviceType: String,
)

/**
 * Zero-IP LAN discovery for Unreal Live Link Face, VMC/VTube Studio OSC, and ParaMe receivers
 * using Android's built-in `NsdManager` (mDNS / DNS-SD).
 */
class LiveLinkMdnsBrowser(
    context: Context,
    private val onUpdated: (List<DiscoveredLiveReceiver>) -> Unit,
) {
    private val nsd = context.getSystemService(Context.NSD_SERVICE) as? NsdManager
    private val listeners = mutableListOf<NsdManager.DiscoveryListener>()
    private val found = LinkedHashMap<String, DiscoveredLiveReceiver>()
    private val resolveQueue = ArrayDeque<Pair<NsdServiceInfo, String>>()
    private var resolving = false
    private var active = false

    fun start() {
        val mgr = nsd ?: return
        if (active) return
        active = true
        synchronized(found) { found.clear() }
        SERVICE_TYPES.forEach { svcType ->
            val listener = object : NsdManager.DiscoveryListener {
                override fun onDiscoveryStarted(regType: String) = Unit
                override fun onServiceFound(service: NsdServiceInfo) {
                    resolveService(service, svcType)
                }
                override fun onServiceLost(service: NsdServiceInfo) {
                    synchronized(found) {
                        found.remove("${svcType}:${service.serviceName}")
                        onUpdated(found.values.toList())
                    }
                }
                override fun onDiscoveryStopped(serviceType: String) = Unit
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                    runCatching { mgr.stopServiceDiscovery(this) }
                }
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
            }
            runCatching {
                mgr.discoverServices(svcType, NsdManager.PROTOCOL_DNS_SD, listener)
                listeners.add(listener)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun resolveService(service: NsdServiceInfo, svcType: String) {
        synchronized(resolveQueue) {
            resolveQueue.addLast(service to svcType)
            if (resolving) return
            resolving = true
        }
        resolveNext()
    }

    @Suppress("DEPRECATION")
    private fun resolveNext() {
        val mgr = nsd ?: return
        val next = synchronized(resolveQueue) {
            if (resolveQueue.isEmpty() || !active) {
                resolving = false
                return
            }
            resolveQueue.removeFirst()
        }
        val (service, svcType) = next
        val finish: () -> Unit = { resolveNext() }
        val recordResolved: (NsdServiceInfo) -> Unit = { resolved ->
            val host = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                resolved.hostAddresses.firstOrNull()?.hostAddress ?: resolved.host?.hostAddress
            } else {
                resolved.host?.hostAddress
            }
            if (!host.isNullOrBlank() && resolved.port > 0) {
                val proto = inferProtocolFromServiceType(svcType)
                val item = DiscoveredLiveReceiver(
                    name = resolved.serviceName,
                    host = host,
                    port = resolved.port,
                    protocol = proto,
                    serviceType = svcType,
                )
                synchronized(found) {
                    found["${svcType}:${resolved.serviceName}"] = item
                    onUpdated(found.values.toList())
                }
            }
            finish()
        }
        val dispatched = runCatching {
            mgr.resolveService(
                service,
                object : NsdManager.ResolveListener {
                    override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) = finish()
                    override fun onServiceResolved(serviceInfo: NsdServiceInfo) = recordResolved(serviceInfo)
                },
            )
        }.isSuccess
        if (!dispatched) finish()
    }

    fun stop() {
        active = false
        synchronized(resolveQueue) {
            resolveQueue.clear()
            resolving = false
        }
        val mgr = nsd ?: return
        listeners.forEach { l -> runCatching { mgr.stopServiceDiscovery(l) } }
        listeners.clear()
    }

    companion object {
        val SERVICE_TYPES = listOf("_livelink._udp.", "_osc._udp.", "_vmc._udp.", "_parame._tcp.")

        fun inferProtocolFromServiceType(serviceType: String): String =
            if (serviceType.contains("osc", ignoreCase = true) || serviceType.contains("vmc", ignoreCase = true)) {
                "vmc"
            } else {
                "unreal"
            }

        fun defaultPortForProtocol(protocol: String): Int =
            if (protocol == "vmc") 39539 else 11111
    }
}
