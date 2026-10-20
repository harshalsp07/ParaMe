package app.parame.capture.sync

import java.net.URI
import java.net.URLDecoder

data class ParsedPairQr(
    val apiUrl: String?,
    val handle: String?,
    val code: String,
)

/**
 * Pure-JVM & Android parser for ParaMe pairing QR payloads (zero `android.jar` stub dependency):
 * - `parame://pair?api=https%3A%2F%2F...&handle=harshal&code=123456`
 * - `{"api":"https://...","handle":"harshal","code":"123456"}`
 * - Plain 6-digit code `"123456"`
 */
object QrPairParser {
    private val SIX_DIGITS = Regex("^\\d{6}$")

    fun parse(raw: String): ParsedPairQr? {
        val text = raw.trim()
        if (text.isEmpty()) return null

        if (SIX_DIGITS.matches(text)) {
            return ParsedPairQr(apiUrl = null, handle = null, code = text)
        }

        if (text.startsWith("parame://", ignoreCase = true)) {
            return runCatching {
                val uri = URI(text)
                val params = parseQuery(uri.rawQuery ?: "")
                val code = params["code"]?.trim() ?: return null
                if (!SIX_DIGITS.matches(code)) return null
                ParsedPairQr(
                    apiUrl = params["api"]?.trim()?.takeIf { it.isNotEmpty() },
                    handle = params["handle"]?.trim()?.takeIf { it.isNotEmpty() },
                    code = code,
                )
            }.getOrNull()
        }

        if (text.startsWith("{") && text.endsWith("}")) {
            val code = extractJsonString(text, "code")?.trim() ?: return null
            if (!SIX_DIGITS.matches(code)) return null
            val api = (extractJsonString(text, "api") ?: extractJsonString(text, "api_url"))
                ?.trim()?.takeIf { it.isNotEmpty() }
            val handle = extractJsonString(text, "handle")?.trim()?.takeIf { it.isNotEmpty() }
            return ParsedPairQr(apiUrl = api, handle = handle, code = code)
        }

        return null
    }

    private fun extractJsonString(json: String, key: String): String? {
        val pattern = Regex(""""${Regex.escape(key)}"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"""")
        return pattern.find(json)?.groupValues?.getOrNull(1)
            ?.replace("\\/", "/")
            ?.replace("\\\"", "\"")
    }

    private fun parseQuery(rawQuery: String): Map<String, String> {
        if (rawQuery.isBlank()) return emptyMap()
        val out = LinkedHashMap<String, String>()
        for (pair in rawQuery.split('&')) {
            val idx = pair.indexOf('=')
            if (idx > 0) {
                val k = URLDecoder.decode(pair.substring(0, idx), Charsets.UTF_8.name())
                val v = URLDecoder.decode(pair.substring(idx + 1), Charsets.UTF_8.name())
                out[k] = v
            }
        }
        return out
    }
}
