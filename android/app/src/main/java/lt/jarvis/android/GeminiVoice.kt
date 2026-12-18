package lt.jarvis.android

import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Kuo kalba Gemini balsas telefone. Kompiuterio nustatymai (GET /voice/phone) turi pirmenybę, kad
 * be kompiuterio Jarvis skambėtų lygiai taip pat: tas pats raktas, balsas, modelis, stilius ir efektas.
 * [id] keičiasi kartu su bet kuriuo iš jų – pagal jį telefono talpykla išmeta senus įrašus.
 */
data class VoiceConfig(
    val key: String,
    val voice: String,
    val model: String = GeminiVoice.MODEL,
    val style: String = GeminiVoice.STYLE,
    val fx: Boolean = true,
    val id: String = "",
) {
    val cacheId: String
        get() = id.ifBlank { "$model:$voice:${style.hashCode()}:fx=$fx" }

    companion object {
        /** Kompiuterio atsakymas iš /voice/phone; null – kompiuteris kalba ne Gemini balsu. */
        fun fromPc(json: JSONObject): VoiceConfig? {
            if (json.optString("engine") != "gemini") return null
            val key = json.optString("key")
            val voice = json.optString("voice")
            if (key.length < 30 || voice.isBlank()) return null
            return VoiceConfig(
                key, voice,
                json.optString("model").ifBlank { GeminiVoice.MODEL },
                json.optString("style").ifBlank { GeminiVoice.STYLE },
                json.optBoolean("fx", true),
                json.optString("id"),
            )
        }
    }
}

/**
 * Jarvio balsas telefone per Google Gemini TTS (kai kompiuteris nepasiekiamas): ramus, rafinuotas britų
 * liokajaus stilius, moka lietuviškai. Tas pats, kaip kompiuteryje (jarvis/voice/gemini_tts.py).
 * Grąžina WAV (24 kHz mono 16 bit).
 */
object GeminiVoice {
    const val MODEL = "gemini-3.8-flash-tts"
    const val DEFAULT_VOICE = "Charon"
    // Tas pats, kaip STYLE_LT kompiuteryje: gimtakalbio lietuvio tarimas, be angliško akcento
    const val STYLE = "Speak fluent, native Lithuanian (lt-LT) exactly like a born Lithuanian radio announcer " +
        "from Vilnius: correct Lithuanian word stress and vowel length, clear soft and hard consonants, a lightly " +
        "rolled r, pure Lithuanian vowels (no English diphthongs, no aspirated p/t/k, no English r) and natural " +
        "Lithuanian sentence melody. Absolutely no English or other foreign accent. Read numbers, dates and units " +
        "the Lithuanian way. Mood: calm, composed and quietly confident; unhurried with precise, crisp diction and " +
        "a hint of dry, understated warmth, like a discreet butler briefing his employer"

    fun requestBody(text: String, voice: String, model: String = MODEL, style: String = STYLE): JSONObject = JSONObject()
        .put("model", model)
        .put("input", JSONArray().put(JSONObject().put("type", "user_input").put("content", JSONArray().put(
            JSONObject().put("type", "text").put("text", text).put("annotations", JSONArray().put(
                JSONObject().put("type", "speech_metadata").put("style", style),
            )),
        ))))
        .put("response_format", JSONObject().put("type", "audio"))
        .put("generation_config", JSONObject().put("speech_config", JSONArray().put(JSONObject().put("voice", voice).put("language", "lt-LT"))))

    /** 2.5 kartos modeliai (pvz. „pro“) interactions nepalaiko – jiems senasis generateContent, kaip kompiuteryje. */
    fun legacy(model: String) = model.startsWith("gemini-2")

    fun legacyBody(text: String, voice: String, style: String = STYLE): JSONObject = JSONObject()
        .put("contents", JSONArray().put(JSONObject().put("parts", JSONArray().put(
            JSONObject().put("text", "$style\n\nSay exactly this text and nothing else:\n$text"),
        ))))
        .put("generationConfig", JSONObject()
            .put("responseModalities", JSONArray().put("AUDIO"))
            .put("speechConfig", JSONObject()
                .put("voiceConfig", JSONObject().put("prebuiltVoiceConfig", JSONObject().put("voiceName", voice)))
                .put("languageCode", "lt-LT")))

    /** Srautas: audio/l16, 24 kHz mono (kaip kompiuteryje gemini_tts.STREAM_RATE). */
    const val STREAM_RATE = 24000

    /** Ar galima įgarsinti srautu (2.5 kartos modeliai srauto per interactions nepalaiko). */
    fun canStream(cfg: VoiceConfig) = !legacy(cfg.model)

    /**
     * Srautinis įgarsinimas (kaip kompiuteryje GeminiTTS.stream): visas sakinys įgarsinamas per ~4–5 s, o srautu
     * pirmas garsas ateina jau po ~2 s, likęs – greičiau, nei groja. Grąžina gabalų (int16, [STREAM_RATE] Hz)
     * srautą, kuris skaitomas iš tinklo, kol groja. Klaida prieš pirmą gabalą – išimtis (tada įprastas kelias).
     */
    fun stream(cfg: VoiceConfig, text: String): AudioStream {
        val conn = URL("https://generativelanguage.googleapis.com/v1beta/interactions?alt=sse")
            .openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            conn.readTimeout = 15_000
            conn.setRequestProperty("x-goog-api-key", cfg.key)
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("Accept", "text/event-stream")
            conn.doOutput = true
            val bytes = requestBody(text, cfg.voice, cfg.model, cfg.style).put("stream", true).toString().toByteArray()
            conn.setFixedLengthStreamingMode(bytes.size)
            conn.outputStream.use { it.write(bytes) }
            if (conn.responseCode !in 200..299) throw GeminiVoiceException(conn.responseCode)
            return AudioStream(conn)
        } catch (e: Exception) {
            conn.disconnect()
            throw e
        }
    }

    /** Gemini SSE atsakymas -> int16 gabalai. */
    class AudioStream(private val conn: HttpURLConnection) : Iterator<ShortArray>, java.io.Closeable {
        private val lines = conn.inputStream.bufferedReader()
        private val l16 = L16()
        private var next: ShortArray? = null
        private var ended = false

        override fun hasNext(): Boolean {
            while (next == null && !ended) {
                val line = lines.readLine()
                if (line == null) {
                    ended = true
                    break
                }
                if (!line.startsWith("data:")) continue
                val payload = line.substring(5).trim()
                if (payload.isEmpty() || payload == "[DONE]") continue
                val found = runCatching { findAudio(JSONObject(payload)) }.getOrNull() ?: continue
                val chunk = l16.feed(java.util.Base64.getMimeDecoder().decode(found.first))
                if (chunk.isNotEmpty()) next = chunk
            }
            return next != null
        }

        override fun next(): ShortArray {
            if (!hasNext()) throw NoSuchElementException()
            return next!!.also { next = null }
        }

        override fun close() {
            runCatching { lines.close() }
            conn.disconnect()
        }
    }

    /** l16 (little-endian) baitai -> mėginiai; gabalas gali baigtis per pusę mėginio – likutis pridedamas prie kito. */
    class L16 {
        private var leftover: Byte? = null

        fun feed(raw: ByteArray): ShortArray {
            val all = leftover?.let { byteArrayOf(it) + raw } ?: raw
            val n = all.size / 2
            leftover = if (all.size % 2 == 1) all[all.size - 1] else null
            return ShortArray(n) { ((all[it * 2].toInt() and 0xff) or (all[it * 2 + 1].toInt() shl 8)).toShort() }
        }
    }

    fun synthesize(key: String, text: String, voice: String = DEFAULT_VOICE): Pcm? =
        synthesize(VoiceConfig(key, voice), text)

    fun synthesize(cfg: VoiceConfig, text: String): Pcm? {
        val old = legacy(cfg.model)
        val path = if (old) "models/${cfg.model}:generateContent" else "interactions"
        val conn = URL("https://generativelanguage.googleapis.com/v1beta/$path").openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            // Gemini įgarsina kelias sekundes (Pro – ilgiau); ilgiau laukti neverta – tada kalba telefono balsas
            conn.readTimeout = if (old) 25_000 else 15_000
            conn.setRequestProperty("x-goog-api-key", cfg.key)
            conn.setRequestProperty("Content-Type", "application/json")
            conn.doOutput = true
            val body = if (old) legacyBody(text, cfg.voice, cfg.style) else requestBody(text, cfg.voice, cfg.model, cfg.style)
            val bytes = body.toString().toByteArray()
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
