package app.parame.capture.sync

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

data class CloudBuildReceipt(
    val jobId: String,
    val avatarId: String,
    val version: Int,
)

/**
 * Real HTTPS client pairing with ParaMe's device pairing endpoints, uploading
 * self-hosted ARKit-52 GLBs, uploading ephemeral `capture_bundle.zip` archives,
 * and triggering Modal cloud avatar builds (default `single_lam`; multi-view modes pending Modal support).
 */
class ParameSyncClient(context: Context) {
    private val prefs = context.getSharedPreferences("parame_sync", Context.MODE_PRIVATE)

    var apiBaseUrl: String
        get() = prefs.getString("api_base", "") ?: ""
        set(value) = prefs.edit().putString("api_base", value.trim().trimEnd('/')).apply()

    var pairedHandle: String
        get() = prefs.getString("handle", "") ?: ""
        private set(value) = prefs.edit().putString("handle", value).apply()

    var pairedDeviceId: String
        get() = prefs.getString("device_id", "") ?: ""
        private set(value) = prefs.edit().putString("device_id", value).apply()

    var deviceToken: String
        get() = prefs.getString("device_token", "") ?: ""
        private set(value) = prefs.edit().putString("device_token", value).apply()

    val isPaired: Boolean
        get() = deviceToken.isNotEmpty() && apiBaseUrl.isNotEmpty()

    fun pairWithCode(baseUrl: String, code: String, deviceName: String = "ParaMe Capture Android"): String {
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://") || cleanBase.startsWith("http://")) {
            "Enter a valid API URL (e.g. https://api.yourdomain.com)"
        }
        val conn = (URL("$cleanBase/api/device/pair/exchange").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            connectTimeout = 10_000
            readTimeout = 15_000
            setRequestProperty("Content-Type", "application/json")
        }
        val body = JSONObject().put("code", code.trim()).put("device_name", deviceName).toString()
        conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
        val status = conn.responseCode
        val text = (if (status in 200..299) conn.inputStream else conn.errorStream)
            ?.bufferedReader()?.readText() ?: ""
        conn.disconnect()
        if (status !in 200..299) {
            throw IllegalStateException("Pairing failed ($status): $text")
        }
        val json = JSONObject(text)
        apiBaseUrl = cleanBase
        deviceToken = json.getString("device_token")
        pairedDeviceId = json.optString("device_id", "")
        pairedHandle = json.optString("handle", "")
        return pairedHandle
    }

    fun uploadGlb(handle: String, glbFile: File): String {
        require(isPaired) { "Pair with your ParaMe account first." }
        val resp = multipartUpload(
            endpoint = "$apiBaseUrl/api/avatars/upload-glb",
            handle = handle,
            file = glbFile,
            contentType = "model/gltf-binary",
        )
        return JSONObject(resp).optString("avatar_glb_url", "uploaded")
    }

    fun uploadBundleAndBuild(
        handle: String,
        thumbnailFile: File,
        bundleZipFile: File,
        mode: String = "single_lam",
        lookName: String? = null,
    ): CloudBuildReceipt {
        require(isPaired) { "Pair with your ParaMe account first." }
        require(thumbnailFile.isFile) { "Scan thumbnail is missing." }
        require(bundleZipFile.isFile) { "capture_bundle.zip is missing." }

        // 1. Direct photo upload -> photo_key (required by /api/avatars/build)
        val photoResp = JSONObject(
            multipartUpload(
                endpoint = "$apiBaseUrl/api/avatars/uploads/direct",
                handle = handle,
                file = thumbnailFile,
                contentType = "image/jpeg",
            ),
        )
        val photoKey = photoResp.getString("photo_key")

        // 2. Presign ephemeral capture_bundle.zip PUT -> bundle_key + upload_url
        val bundleInit = postJson(
            url = "$apiBaseUrl/api/avatars/uploads/bundle",
            body = JSONObject()
                .put("handle", handle)
                .put("content_length", bundleZipFile.length()),
        )
        val bundleKey = bundleInit.getString("bundle_key")
        val uploadUrl = bundleInit.getString("upload_url")

        val putConn = (URL(uploadUrl).openConnection() as HttpURLConnection).apply {
            requestMethod = "PUT"
            doOutput = true
            connectTimeout = 15_000
            readTimeout = 120_000
            setFixedLengthStreamingMode(bundleZipFile.length())
            setRequestProperty("Content-Type", "application/zip")
        }
        putConn.outputStream.use { out -> bundleZipFile.inputStream().use { it.copyTo(out) } }
        val putCode = putConn.responseCode
        val putErr = if (putCode in 200..299) "" else putConn.errorStream?.bufferedReader()?.readText() ?: ""
        putConn.disconnect()
        if (putCode !in 200..299) {
            throw IllegalStateException("Bundle upload failed ($putCode): $putErr")
        }

        // 3. Trigger Modal cloud build
        val buildReq = JSONObject()
            .put("handle", handle)
            .put("photo_key", photoKey)
            .put("mode", mode)
            .put("bundle_key", bundleKey)
        if (!lookName.isNullOrBlank()) buildReq.put("look_name", lookName.take(60))
        val buildResp = postJson("$apiBaseUrl/api/avatars/build", buildReq)
        return CloudBuildReceipt(
            jobId = buildResp.getString("job_id"),
            avatarId = buildResp.getString("avatar_id"),
            version = buildResp.getInt("version"),
        )
    }

    fun revokeAndClearPairing() {
        val id = pairedDeviceId
        val base = apiBaseUrl
        val tok = deviceToken
        if (id.isNotEmpty() && base.isNotEmpty() && tok.isNotEmpty()) {
            runCatching {
                val conn = (URL("$base/api/device/$id").openConnection() as HttpURLConnection).apply {
                    requestMethod = "DELETE"
                    connectTimeout = 6_000
                    readTimeout = 6_000
                    setRequestProperty("Authorization", "Bearer $tok")
                }
                conn.responseCode
                conn.disconnect()
            }
        }
        clearPairing()
    }

    fun clearPairing() {
        prefs.edit().remove("device_token").remove("handle").remove("device_id").apply()
    }

    private fun postJson(url: String, body: JSONObject): JSONObject {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            connectTimeout = 15_000
            readTimeout = 30_000
            setRequestProperty("Authorization", "Bearer $deviceToken")
            setRequestProperty("Content-Type", "application/json")
        }
        conn.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        val status = conn.responseCode
        val text = (if (status in 200..299) conn.inputStream else conn.errorStream)
            ?.bufferedReader()?.readText() ?: ""
        conn.disconnect()
        if (status !in 200..299) {
            throw IllegalStateException("Request failed ($status): $text")
        }
        return JSONObject(text)
    }

    private fun multipartUpload(
        endpoint: String,
        handle: String,
        file: File,
        contentType: String,
    ): String {
        val boundary = "----ParaMeBoundary${System.currentTimeMillis()}"
        val conn = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            connectTimeout = 15_000
            readTimeout = 60_000
            setRequestProperty("Authorization", "Bearer $deviceToken")
            setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
        }
        val safeHandle = handle.replace(Regex("[\r\n\"]"), "").trim()
        val safeFileName = file.name.replace(Regex("[\r\n\"]"), "_")
        conn.outputStream.use { out ->
            fun writeUtf8(s: String) = out.write(s.toByteArray(Charsets.UTF_8))
            writeUtf8("--$boundary\r\n")
            writeUtf8("Content-Disposition: form-data; name=\"handle\"\r\n\r\n$safeHandle\r\n")
            writeUtf8("--$boundary\r\n")
            writeUtf8("Content-Disposition: form-data; name=\"file\"; filename=\"$safeFileName\"\r\n")
            writeUtf8("Content-Type: $contentType\r\n\r\n")
            file.inputStream().use { it.copyTo(out) }
            writeUtf8("\r\n--$boundary--\r\n")
        }
        val status = conn.responseCode
        val text = (if (status in 200..299) conn.inputStream else conn.errorStream)
            ?.bufferedReader()?.readText() ?: ""
        conn.disconnect()
        if (status !in 200..299) {
            throw IllegalStateException("Upload failed ($status): $text")
        }
        return text
    }
}
