package app.parame.capture

import app.parame.capture.sync.QrPairParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class QrPairParserTest {
    @Test
    fun parsesUriJsonAndPlainCode() {
        val fromUri = QrPairParser.parse("parame://pair?api=https%3A%2F%2Fapi.parame.app&handle=harshal&code=482910")
        assertNotNull(fromUri)
        assertEquals("https://api.parame.app", fromUri?.apiUrl)
        assertEquals("harshal", fromUri?.handle)
        assertEquals("482910", fromUri?.code)

        val fromJson = QrPairParser.parse("""{"api":"https://x.test","handle":"h","code":"123456"}""")
        assertEquals("https://x.test", fromJson?.apiUrl)
        assertEquals("123456", fromJson?.code)

        val plain = QrPairParser.parse("654321")
        assertEquals("654321", plain?.code)
        assertNull(plain?.apiUrl)

        val noApiUri = QrPairParser.parse("parame://pair?handle=harshal&code=007412")
        assertNotNull(noApiUri)
        assertNull(noApiUri?.apiUrl)
        assertEquals("harshal", noApiUri?.handle)
        assertEquals("007412", noApiUri?.code)

        val escapedJson = QrPairParser.parse("""{"api_url":"https:\/\/api.parame.app","handle":"harshal","code":"998877"}""")
        assertEquals("https://api.parame.app", escapedJson?.apiUrl)
        assertEquals("998877", escapedJson?.code)
    }

    @Test
    fun rejectsMalformedPayloads() {
        assertNull(QrPairParser.parse(""))
        assertNull(QrPairParser.parse("12345"))
        assertNull(QrPairParser.parse("1234567"))
        assertNull(QrPairParser.parse("https://evil.example/?code=123456"))
        assertNull(QrPairParser.parse("parame://pair?code=12ab56"))
        assertNull(QrPairParser.parse("parame://pair?handle=harshal"))
        assertNull(QrPairParser.parse("""{"api":"https://x.test","code":"123"}"""))
    }
}
