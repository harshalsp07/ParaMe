package app.parame.capture.trust

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import org.json.JSONObject
import java.io.File
import java.security.KeyFactory
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.security.spec.X509EncodedKeySpec
import java.util.Base64

data class ProofVerificationResult(
    val valid: Boolean,
    val tier: String,
    val hardwareAttested: Boolean,
    val summary: String,
)

/**
 * Hardware-backed Android Keystore ECDSA P-256 provenance signer (StrongBox preferred,
 * graceful fallback to TEE / software Keystore) wrapping the Rust `parame.liveness.v1`
 * SHA-256 assertion.
 *
 * Note: This signs with a real device-bound Keystore key (verifiable offline via embedded
 * SPKI public key); it is not a CA-issued Adobe/CAI X.509 certificate chain.
 */
object HardwareProvenanceSigner {
    private const val KEYSTORE_PROVIDER = "AndroidKeyStore"
    private const val KEY_ALIAS = "parame_capture_provenance_v1"

    fun canonicalSigningBytes(scanId: String, assetSha256: String, challengeSha256: String): ByteArray =
        "parame.liveness.v1|$scanId|$assetSha256|$challengeSha256".toByteArray(Charsets.UTF_8)

    fun sha256Hex(bytes: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
        val sb = StringBuilder(digest.size * 2)
        for (b in digest) {
            val v = b.toInt() and 0xFF
            sb.append("0123456789abcdef"[v ushr 4])
            sb.append("0123456789abcdef"[v and 0x0F])
        }
        return sb.toString()
    }

    private fun getOrCreateKeyPair(): Pair<KeyPair, String> {
        val ks = KeyStore.getInstance(KEYSTORE_PROVIDER).apply { load(null) }
        val existingKey = ks.getKey(KEY_ALIAS, null) as? PrivateKey
        val existingCert = ks.getCertificate(KEY_ALIAS)
        if (existingKey != null && existingCert != null) {
            val tier = detectKeyTier(existingKey)
            return KeyPair(existingCert.publicKey, existingKey) to tier
        }

        val tryStrongBox = Build.VERSION.SDK_INT >= Build.VERSION_CODES.P
        if (tryStrongBox) {
            val strongBoxPair = runCatching { generateKeyPair(strongBox = true) }.getOrNull()
            if (strongBoxPair != null) {
                return strongBoxPair to "strongbox"
            }
        }
        val fallbackPair = generateKeyPair(strongBox = false)
        return fallbackPair to detectKeyTier(fallbackPair.private)
    }

    private fun generateKeyPair(strongBox: Boolean): KeyPair {
        val kpg = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, KEYSTORE_PROVIDER)
        val builder = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY,
        )
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
        if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            builder.setIsStrongBoxBacked(true)
        }
        kpg.initialize(builder.build())
        return kpg.generateKeyPair()
    }

    private fun detectKeyTier(privateKey: PrivateKey): String {
        return runCatching {
            val factory = KeyFactory.getInstance(privateKey.algorithm, KEYSTORE_PROVIDER)
            val info = factory.getKeySpec(privateKey, KeyInfo::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                when (info.securityLevel) {
                    KeyProperties.SECURITY_LEVEL_STRONGBOX -> "strongbox"
                    KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT -> "tee"
                    else -> "software"
                }
            } else {
                @Suppress("DEPRECATION")
                if (info.isInsideSecureHardware) "tee" else "software"
            }
        }.getOrDefault("keystore")
    }

    fun signAssertionJson(rawRustAssertionJson: String): String {
        val obj = JSONObject(rawRustAssertionJson)
        if (obj.has("error")) return rawRustAssertionJson
        val scanId = obj.optString("scan_id", "")
        val assetSha = obj.optString("asset_sha256", "")
        val challengeSha = obj.optString("challenge_hash_sha256", "")
        val payload = canonicalSigningBytes(scanId, assetSha, challengeSha)

        return runCatching {
            val (kp, tier) = getOrCreateKeyPair()
            val sig = Signature.getInstance("SHA256withECDSA").apply {
                initSign(kp.private)
                update(payload)
            }.sign()
            val encoder = Base64.getEncoder()
            val hwBacked = tier == "strongbox" || tier == "tee"
            obj.put("signed", true)
            obj.put("ecdsa_signed", true)
            obj.put("hardware_attested", hwBacked)
            obj.put("key_store_tier", tier)
            obj.put("signature_algorithm", "ES256")
            obj.put("signature_base64", encoder.encodeToString(sig))
            obj.put("public_key_spki_base64", encoder.encodeToString(kp.public.encoded))
            obj.toString(2)
        }.getOrElse { err ->
            obj.put("signed", true)
            obj.put("ecdsa_signed", false)
            obj.put("hardware_attested", false)
            obj.put("key_store_tier", "sha256_only")
            obj.put("signer_note", err.message ?: "Keystore unavailable")
            obj.toString(2)
        }
    }

    fun verifyProof(c2paFile: File, splatFile: File): ProofVerificationResult {
        if (!c2paFile.isFile || !splatFile.isFile) {
            return ProofVerificationResult(false, "none", false, "Missing proof or scan.splat file.")
        }
        return runCatching {
            val obj = JSONObject(c2paFile.readText())
            if (!obj.optBoolean("signed", true)) {
                return ProofVerificationResult(false, "unsigned", false, "Scan was built with signing turned off.")
            }
            val expectedAssetSha = obj.optString("asset_sha256", "")
            val actualAssetSha = sha256Hex(splatFile.readBytes())
            if (expectedAssetSha.isEmpty() || expectedAssetSha != actualAssetSha) {
                return ProofVerificationResult(false, obj.optString("key_store_tier", "unknown"), false, "Asset SHA-256 mismatch — file changed after signing.")
            }
            val sigB64 = obj.optString("signature_base64", "")
            val spkiB64 = obj.optString("public_key_spki_base64", "")
            val tier = obj.optString("key_store_tier", "sha256_only")
            val hw = obj.optBoolean("hardware_attested", false)
            if (sigB64.isEmpty() || spkiB64.isEmpty()) {
                return ProofVerificationResult(true, tier, false, "SHA-256 digest matches (no ECDSA signature present).")
            }
            val decoder = Base64.getDecoder()
            val pubKey = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(decoder.decode(spkiB64)))
            val payload = canonicalSigningBytes(
                obj.optString("scan_id", ""),
                expectedAssetSha,
                obj.optString("challenge_hash_sha256", ""),
            )
            val ok = Signature.getInstance("SHA256withECDSA").apply {
                initVerify(pubKey)
                update(payload)
            }.verify(decoder.decode(sigB64))
            if (ok) {
                val label = when (tier) {
                    "strongbox" -> "StrongBox ES256"
                    "tee" -> "TEE ES256"
                    else -> "Keystore ES256"
                }
                ProofVerificationResult(true, tier, hw, "Verified · $label + SHA-256 match")
            } else {
                ProofVerificationResult(false, tier, false, "ECDSA signature invalid.")
            }
        }.getOrElse { err ->
            ProofVerificationResult(false, "error", false, "Verify failed: ${err.message}")
        }
    }
}
