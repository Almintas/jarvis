package lt.jarvis.android

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

data class VoiceReply(val text: String, val reply: String)

class JarvisApiException(message: String) : IOException(message)

/** Jarvis serverio klientas. Kiekviena užklausa su Authorization: Bearer <JARVIS_TOKEN>. */
class JarvisApi(private val baseUrl: String, private val token: String) {

    fun health() {
        request("GET", "/health", readTimeoutMs = 10_000)
    }

    /** Siunčia WAV komandą; serveris atpažįsta (Whisper), vykdo ir grąžina atsakymą. */
    fun voice(wav: ByteArray): VoiceReply {
        // Pirmas kvietimas gali užtrukti kelias minutes: serveris krauna Whisper modelį
        val body = request("POST", "/voice", wav, "audio/wav", readTimeoutMs = 240_000)
        val json = JSONObject(String(body))
        return VoiceReply(json.optString("text"), json.optString("reply"))
    }

    fun command(text: String): String {
        val body = request("POST", "/command", JSONObject().put("text", text).toString().toByteArray(), "application/json")
        return JSONObject(String(body)).optString("reply")
    }

    /** Atsakymas Leono balsu (MP3). */
    fun speak(text: String): ByteArray =
        request("POST", "/speak", JSONObject().put("text", text.take(2000)).toString().toByteArray(), "application/json")

    /** HUD būsena kompiuterio ekrane (idle, listening, ...). Klaidos ignoruojamos. */
    fun setState(state: String) {
        try {
            request("POST", "/state", JSONObject().put("state", state).toString().toByteArray(), "application/json",
                readTimeoutMs = 5_000)
        } catch (_: IOException) {
        }
    }

    private fun request(
        method: String,
        path: String,
        body: ByteArray? = null,
        contentType: String? = null,
        readTimeoutMs: Int = 120_000,
    ): ByteArray {
        val conn = URL(baseUrl + path).openConnection() as HttpURLConnection
        try {
            conn.requestMethod = method
            conn.connectTimeout = 8_000
            conn.readTimeout = readTimeoutMs
            conn.setRequestProperty("Authorization", "Bearer $token")
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", contentType)
                conn.setFixedLengthStreamingMode(body.size)
                conn.outputStream.use { it.write(body) }
            }
            val code = conn.responseCode
            if (code in 200..299) return conn.inputStream.use { it.readBytes() }
            val detail = conn.errorStream?.use { String(it.readBytes()) }?.let {
                runCatching { JSONObject(it).optString("detail") }.getOrNull() ?: it
            }.orEmpty()
            throw JarvisApiException(
                when (code) {
                    401 -> "Neteisingas slaptažodis (JARVIS_TOKEN)"
                    404 -> "Serveris neturi $path – atnaujinkite Jarvis serverį"
                    501 -> "Serveryje neįdiegti balso paketai: $detail"
                    else -> "Serveris grąžino $code: $detail"
                },
            )
        } catch (e: JarvisApiException) {
            throw e
        } catch (e: IOException) {
            throw JarvisApiException("Nepavyko pasiekti serverio ($baseUrl). Ar įjungtas Tailscale ir serveris? ${e.message ?: ""}")
        } finally {
            conn.disconnect()
        }
    }
}
