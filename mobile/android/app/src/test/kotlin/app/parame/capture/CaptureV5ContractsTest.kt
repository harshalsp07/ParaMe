package app.parame.capture

import app.parame.capture.livelink.LiveLinkMdnsBrowser
import app.parame.capture.trust.HardwareProvenanceSigner
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureV5ContractsTest {
    @Test
    fun sha256MatchesNistVector() {
        val actual = HardwareProvenanceSigner.sha256Hex("abc".toByteArray(Charsets.UTF_8))
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", actual)
    }

    @Test
    fun canonicalSigningBytesAreDeterministicAndSensitiveToFields() {
        val a = HardwareProvenanceSigner.canonicalSigningBytes("s1", "assetA", "chalA")
        val b = HardwareProvenanceSigner.canonicalSigningBytes("s1", "assetA", "chalA")
        val c = HardwareProvenanceSigner.canonicalSigningBytes("s1", "assetB", "chalA")
        assertTrue(a.contentEquals(b))
        assertFalse(a.contentEquals(c))
    }

    @Test
    fun mdnsServiceTypeMapsToCorrectLiveProtocolAndPort() {
        assertEquals("unreal", LiveLinkMdnsBrowser.inferProtocolFromServiceType("_livelink._udp."))
        assertEquals("vmc", LiveLinkMdnsBrowser.inferProtocolFromServiceType("_osc._udp."))
        assertEquals("vmc", LiveLinkMdnsBrowser.inferProtocolFromServiceType("_vmc._udp."))
        assertEquals(11111, LiveLinkMdnsBrowser.defaultPortForProtocol("unreal"))
        assertEquals(39539, LiveLinkMdnsBrowser.defaultPortForProtocol("vmc"))
    }
}
