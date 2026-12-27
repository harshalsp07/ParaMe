package app.parame.capture.trust

/**
 * Wildcard B ("Pocket Holodeck") offline Dyadic Brain ONNX runtime descriptor and
 * hardware-attested live human takeover status contract.
 *
 * Uses Android Keystore StrongBox/TEE (`HardwareProvenanceSigner`) rolling-nonce
 * attestation to illuminate "Cryptographically Verified Live Human" on web takeover.
 */
data class OfflineDyadicModelBundle(
    val studentModelName: String = "dyadic_brain_int8.onnx",
    val studentMaxBytes: Long = 6_500_000L,
    val companionModelName: String = "companion_eot_int8.onnx",
    val companionMaxBytes: Long = 1_000_000L,
)

data class LiveHumanAttestation(
    val verifiedLiveHuman: Boolean,
    val nonceHex: String,
    val hardwareBacked: Boolean,
)

object PocketHolodeckContract {
    val DEFAULT_BUNDLE = OfflineDyadicModelBundle()

    fun isValidAttestation(att: LiveHumanAttestation): Boolean =
        att.verifiedLiveHuman && att.hardwareBacked && att.nonceHex.length >= 16
}
