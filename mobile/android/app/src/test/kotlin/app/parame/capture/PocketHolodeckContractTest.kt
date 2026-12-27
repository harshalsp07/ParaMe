package app.parame.capture.trust

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PocketHolodeckContractTest {
    @Test
    fun attestationRequiresHardwareBackingAndNonce() {
        assertTrue(
            PocketHolodeckContract.isValidAttestation(
                LiveHumanAttestation(verifiedLiveHuman = true, nonceHex = "0123456789abcdef", hardwareBacked = true),
            ),
        )
        assertFalse(
            PocketHolodeckContract.isValidAttestation(
                LiveHumanAttestation(verifiedLiveHuman = true, nonceHex = "short", hardwareBacked = true),
            ),
        )
        assertFalse(
            PocketHolodeckContract.isValidAttestation(
                LiveHumanAttestation(verifiedLiveHuman = true, nonceHex = "0123456789abcdef", hardwareBacked = false),
            ),
        )
    }
}
