package lt.jarvis.android

import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Jarvio balsas telefone per Google Gemini TTS (kai kompiuteris nepasiekiamas, o Gemini raktas įvestas):
 * ramus, rafinuotas britų liokajaus stilius, moka lietuviškai. Tas pats, kaip kompiuteryje
 * (jarvis/voice/gemini_tts.py). Grąžina WAV (24 kHz mono 16 bit).
 */
object GeminiVoice {
    const val MODEL = "gemini-3.8-flash-tts"
    const val DEFAULT_VOICE = "Charon"
    // Tas pats, kaip STYLE_LT kompiuteryje: gimtakalbio lietuvio tarimas, be angliško akcento
    private const val STYLE = "Speak fluent, native Lithuanian (lt-LT) exactly like a born Lithuanian radio announcer " +
        "from Vilnius: correct Lithuanian word stress and vowel length, clear soft and hard consonants, a lightly " +
        "rolled r, pure Lithuanian vowels (no English diphthongs, no aspirated p/t/k, no English r) and natural " +
        "Lithuanian sentence melody. Absolutely no English or other foreign accent. Read numbers, dates and units " +
        "the Lithuanian way. Mood: calm, composed and quietly confident; unhurried with precise, crisp diction and " +
        "a hint of dry, understated warmth, like a discreet butler briefing his employer"

    fun requestBody(text: String, voice: String): JSONObject = JSONObject()
        .put("model", MODEL)
        .put("input", JSONArray().put(JSONObject().put("type", "user_input").put("content", JSONArray().put(
            JSONObject().put("type", "text").put("text", text).put("annotations", JSONArray().put(
                JSONObject().put("type", "speech_metadata").put("style", STYLE),
            )),
        ))))
        .put("response_format", JSONObject().put("type", "audio"))
        .put("generation_config", JSONObject().put("speech_config", JSONArray().put(JSONObject().put("voice", voice).put("language", "lt-LT"))))

    fun synthesize(key: String, text: String, voice: String = DEFAULT_VOICE): Pcm? {
        val conn = URL("https://generativelanguage.googleapis.com/v1beta/interactions").openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            // Gemini įgarsina kelias sekundes; ilgiau laukti neverta – tada kalba telefono balsas
            conn.readTimeout = 15_000
            conn.setRequestProperty("x-goog-api-key", key)
            conn.setRequestProperty("Content-Type", "application/json")
            conn.doOutput = true
            val bytes = requestBody(text, voice).toString().toByteArray()
            conn.setFixedLengthStreamingMode(bytes.size)
            conn.outputStream.use { it.write(bytes) }
            if (conn.responseCode !in 200..299) throw GeminiVoiceException(conn.responseCode)
            val (data, mime) = findAudio(JSONObject(conn.inputStream.use { String(it.readBytes()) })) ?: return null
            val raw = Base64.decode(data, Base64.DEFAULT)
            return VoiceFx.readWav(raw) ?: Pcm(pcmFromL16(raw), rateOf(mime))
        } finally {
            conn.disconnect()
        }
    }

    /** base64 garsas ir jo tipas iš atsakymo (ieškoma visur, nes laukų išdėstymas gali keistis). */
    fun findAudio(node: Any?): Pair<String, String>? {
        when (node) {
            is JSONObject -> {
                val mime = node.optString("mime_type", node.optString("mimeType", ""))
                val data = node.opt("data")
                if (data is String && data.isNotEmpty() && (node.optString("type") == "audio" || mime.startsWith("audio"))) {
                    return data to mime.ifEmpty { "audio/wav" }
                }
                for (k in node.keys()) findAudio(node.opt(k))?.let { return it }
            }
            is JSONArray -> for (i in node.length() - 1 downTo 0) findAudio(node.opt(i))?.let { return it }
        }
        return null
    }

    private fun rateOf(mime: String): Int =
        mime.substringAfter("rate=", "").substringBefore(';').toIntOrNull() ?: 24000

    private fun pcmFromL16(raw: ByteArray) = ShortArray(raw.size / 2) {
        ((raw[it * 2].toInt() and 0xff) or (raw[it * 2 + 1].toInt() shl 8)).toShort()
    }
}

/** Gemini balso klaida; 429 – minutės limitas ar pasibaigęs kreditas (tada kurį laiką kalbama telefono balsu). */
class GeminiVoiceException(val code: Int) : IOException("Gemini TTS $code") {
    val quota: Boolean get() = code == 429
}
