package lt.jarvis.android

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** @param duplicate tą pačią komandą ką tik įvykdė kompiuteris – atsakymo nekartojame. */
data class VoiceReply(val text: String, val reply: String, val duplicate: Boolean = false)

/** @param addressed frazė prasideda „Jarvis“. @param command komanda be „Jarvis“ (tuščia – tik vardas). */
data class Heard(val text: String, val addressed: Boolean, val command: String)

/** @param unreachable serveris visai nepasiekiamas (išjungtas kompiuteris ar Tailscale), o ne grąžino klaidą. */
class JarvisApiException(message: String, val unreachable: Boolean = false) : IOException(message)

/** Jarvis serverio klientas. Kiekviena užklausa su Authorization: Bearer <JARVIS_TOKEN>. */
class JarvisApi(private val baseUrl: String, private val token: String) {

    /** Siurblio ir televizoriaus nustatymai (JSON), kad telefonas juos valdytų ir be kompiuterio. */
    fun homeDevices(): String = String(request("GET", "/home/devices", readTimeoutMs = 20_000))

    /** Nauji pranešimai (priminimai, laiškai, siurblys, baigti darbai...) po id [after]. */
    fun announcements(after: Long): JSONObject =
        JSONObject(String(request("GET", "/announcements?after=$after", readTimeoutMs = 10_000)))

    /** Failas iš serverio su slaptažodžiu (pvz. apsaugos nuotrauka pranešimui). */
    fun bytes(path: String): ByteArray = request("GET", path, readTimeoutMs = 20_000)

    /** Užrašai ir sąrašai. */
    fun notes(): JSONObject = JSONObject(String(request("GET", "/notes", readTimeoutMs = 15_000)))

    /** Telefono pakeitimai užrašuose; grąžina naują būseną. */
    fun notesOps(ops: org.json.JSONArray): JSONObject = JSONObject(
        String(request("POST", "/notes/ops", JSONObject().put("ops", ops).toString().toByteArray(), "application/json",
            readTimeoutMs = 15_000)),
    )

    fun health() {
        request("GET", "/health", readTimeoutMs = 10_000)
    }

    /** Siunčia WAV komandą; serveris atpažįsta (Whisper), vykdo ir grąžina atsakymą. */
    fun voice(wav: ByteArray): VoiceReply {
        // Pirmas kvietimas gali užtrukti kelias minutes: serveris krauna Whisper modelį
        val body = request("POST", "/voice", wav, "audio/wav", readTimeoutMs = 240_000)
        val json = JSONObject(String(body))
        return VoiceReply(json.optString("text"), json.optString("reply"), json.optBoolean("duplicate"))
    }

    /** Frazė (WAV) -> ar ji skirta Jarvis. Serveris tik atpažįsta tekstą, nieko nevykdo. */
    fun hear(wav: ByteArray): Heard {
        val body = request("POST", "/hear", wav, "audio/wav", readTimeoutMs = 240_000)
        val json = JSONObject(String(body))
        return Heard(json.optString("text"), json.optBoolean("addressed"), json.optString("command"))
    }

    fun command(text: String): VoiceReply {
        val body = request("POST", "/command", JSONObject().put("text", text).toString().toByteArray(), "application/json")
        val json = JSONObject(String(body))
        return VoiceReply(text, json.optString("reply"), json.optBoolean("duplicate"))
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
            // Serveris pagal tai atskiria telefoną nuo kompiuterio ir nevykdo tos pačios komandos dukart
            conn.setRequestProperty("X-Jarvis-Source", "phone")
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
                    404 -> "Serveris neturi $path – atnaujinkite Jarvis serverį (git pull ir paleiskite iš naujo)"
                    501 -> "Serveryje neįdiegti balso paketai: $detail"
                    else -> "Serveris grąžino $code: $detail"
                },
            )
        } catch (e: JarvisApiException) {
            throw e
        } catch (e: IOException) {
            throw JarvisApiException(
                "Nepavyko pasiekti serverio ($baseUrl). Ar įjungtas Tailscale ir serveris? ${e.message ?: ""}",
                // Ilgai laukiant atsakymo serveris veikia (pvz. krauna Whisper), tai ne „nepasiekiamas“
                unreachable = e !is java.net.SocketTimeoutException || e.message?.contains("connect") == true,
            )
        } finally {
            conn.disconnect()
        }
    }
}
