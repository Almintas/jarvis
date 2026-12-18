package lt.jarvis.android

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * @param duplicate tą pačią komandą ką tik įvykdė kompiuteris – atsakymo nekartojame.
 * @param lang atsakymo kalba, jei ne lietuvių (vertimas) – tariama tos kalbos balsu.
 * @param interpret gyvas vertimas: kalbos kodas – pradėti, „off“ – baigti.
 */
data class VoiceReply(
    val text: String,
    val reply: String,
    val duplicate: Boolean = false,
    val lang: String? = null,
    val interpret: String? = null,
)

/**
 * @param addressed frazė prasideda „Jarvis“ (arba tai pokalbio tęsinys). @param command komanda be „Jarvis“
 * (tuščia – tik vardas). @param owner false – kalbėjo ne savininkas (kompiuteryje įrašytas jo balsas).
 */
data class Heard(val text: String, val addressed: Boolean, val command: String, val owner: Boolean = true)

/** Gyvo vertimo frazė: ką išgirdo, vertimas ir jo kalba. @param stop pasakyta „baik vertimą“. */
data class Interpreted(val heard: String, val text: String, val lang: String, val stop: Boolean)

/** Įgarsintas atsakymas. @param voice kompiuterio balso parašas (pasikeitus – telefonas išmeta senus įrašus). */
class Speech(val mp3: ByteArray, val voice: String?)

/** @param unreachable serveris visai nepasiekiamas (išjungtas kompiuteris ar Tailscale), o ne grąžino klaidą. */
class JarvisApiException(message: String, val unreachable: Boolean = false) : IOException(message)

/** Jarvis serverio klientas. Kiekviena užklausa su Authorization: Bearer <JARVIS_TOKEN>. */
class JarvisApi(private val baseUrl: String, private val token: String) {

    /** Siurblio ir televizoriaus nustatymai (JSON), kad telefonas juos valdytų ir be kompiuterio. */
    /** Kompiuterio Gemini balso nustatymai, kad telefonas be kompiuterio kalbėtų tuo pačiu balsu. */
    fun phoneVoice(): String = String(request("GET", "/voice/phone", readTimeoutMs = 20_000))

    /**
     * Ką kompiuteris dabar daro, kol galvoja („Ieškau internete.“) ir tos veiksmo frazės variantai.
     * null – senas serveris ar klaida (tada tiesiog „Minutėlę.“).
     */
    fun activity(): Thinking.Doing? = try {
        Thinking.Doing.fromJson(JSONObject(String(request("GET", "/activity", readTimeoutMs = 2_000))))
    } catch (_: Exception) {
        null
    }

    fun homeDevices(): String = String(request("GET", "/home/devices", readTimeoutMs = 20_000))

    /** Nauji pranešimai (priminimai, laiškai, siurblys, baigti darbai...) po id [after]. */
    fun announcements(after: Long): JSONObject =
        JSONObject(String(request("GET", "/announcements?after=$after", readTimeoutMs = 10_000)))

    /** Failas iš serverio su slaptažodžiu (pvz. apsaugos nuotrauka pranešimui). */
    fun bytes(path: String): ByteArray = request("GET", path, readTimeoutMs = 20_000)

    /** Užrašai ir sąrašai. */
    fun notes(): JSONObject = JSONObject(String(request("GET", "/notes", readTimeoutMs = 15_000)))

    /**
     * Ką Jarvis įsiminė apie vartotoją. [add] – telefone be kompiuterio įsiminti faktai, [forget] – pamiršti.
     * Grąžina visų faktų sąrašą.
     */
    fun memory(add: org.json.JSONArray = org.json.JSONArray(), forget: org.json.JSONArray = org.json.JSONArray()): org.json.JSONArray {
        val raw = if (add.length() == 0 && forget.length() == 0) {
            request("GET", "/memory", readTimeoutMs = 15_000)
        } else {
            request(
                "POST", "/memory", JSONObject().put("add", add).put("forget", forget).toString().toByteArray(),
                "application/json", readTimeoutMs = 15_000,
            )
        }
        return JSONObject(String(raw)).optJSONArray("facts") ?: org.json.JSONArray()
    }

    /** Telefono pakeitimai užrašuose; grąžina naują būseną. */
    fun notesOps(ops: org.json.JSONArray): JSONObject = JSONObject(
        String(request("POST", "/notes/ops", JSONObject().put("ops", ops).toString().toByteArray(), "application/json",
            readTimeoutMs = 15_000)),
    )

    /** Siurblys ar televizorius per kompiuterį (veikia bet kur per Tailscale). Grąžina atsakymo tekstą. */
    fun home(device: String, action: String): String = JSONObject(
        String(request("POST", "/home/$device", JSONObject().put("action", action).toString().toByteArray(),
            "application/json", readTimeoutMs = 75_000)), // televizorių kompiuteris gali žadinti ~40 s
    ).optString("text")

    /** Telefonas praneša, ar jis namų tinkle (automatizacijoms „kai išeinu iš namų ...“). */
    fun presence(home: Boolean) {
        request("POST", "/presence", JSONObject().put("home", home).toString().toByteArray(), "application/json",
            readTimeoutMs = 15_000)
    }

    /** Telefono baterija ir įkrovimas kompiuterio HUD įrenginių skydeliui. */
    fun phoneStatus(battery: Int, charging: Boolean, home: Boolean?) {
        val body = JSONObject().put("battery", battery).put("charging", charging)
        if (home != null) body.put("home", home)
        request("POST", "/phone/status", body.toString().toByteArray(), "application/json", readTimeoutMs = 10_000)
    }

    /** Mašina (Android Auto): prijungta ar ne, jos duomenys ir kur ji liko – kompiuterio Jarviui. */
    fun carStatus(body: JSONObject) {
        request("POST", "/car/status", body.toString().toByteArray(), "application/json", readTimeoutMs = 10_000)
    }

    /** Atsakymas į automatizacijos pasiūlymą („Gal įjungti nakties režimą?“). */
    fun answerOffer(offer: Long, accept: Boolean): String = JSONObject(
        String(request("POST", "/automations/offers/$offer", JSONObject().put("accept", accept).toString().toByteArray(),
            "application/json", readTimeoutMs = 60_000)),
    ).optString("text")

    /** Valdymo skydelis: įrenginiai, kompiuteris, apsauga, automatizacijos, priminimai (GET /panel). */
    fun panel(): String = String(request("GET", "/panel", readTimeoutMs = 20_000))

    /** Automatizacijos jungiklis skydelyje. Grąžina atsakymo tekstą. */
    fun setAutomation(id: String, enabled: Boolean): String = JSONObject(
        String(request("POST", "/automations/${enc(id)}/enabled", JSONObject().put("enabled", enabled).toString().toByteArray(),
            "application/json", readTimeoutMs = 15_000)),
    ).optString("text")

    /** Automatizacija paleidžiama iškart (mygtukas „Paleisti“). */
    fun runAutomation(id: String): String = JSONObject(
        String(request("POST", "/automations/${enc(id)}/run", ByteArray(0), "application/json", readTimeoutMs = 60_000)),
    ).optString("text")

    fun cancelReminder(id: Long): String =
        JSONObject(String(request("DELETE", "/reminders/$id", readTimeoutMs = 15_000))).optString("text")

    /** Kompiuterio apsauga (kamera ir pranešimai, kai kas nors liečia kompiuterį). */
    fun security(arm: Boolean): String = JSONObject(
        String(request("POST", if (arm) "/security/arm" else "/security/disarm", ByteArray(0), "application/json",
            readTimeoutMs = 30_000)),
    ).optString("text")

    /** Kompiuterio būklė tekstu (diskai, temperatūra, baterija, atnaujinimai). */
    fun pcHealth(): String =
        JSONObject(String(request("GET", "/pc/health", readTimeoutMs = 60_000))).optString("text")

    private fun enc(s: String): String = java.net.URLEncoder.encode(s, "UTF-8").replace("+", "%20")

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

    /**
     * Frazė (WAV) -> ar ji skirta Jarvis. Serveris tik atpažįsta tekstą, nieko nevykdo.
     * @param followUp pokalbio tęsinys: „Jarvis“ sakyti nebūtina.
     */
    fun hear(wav: ByteArray, followUp: Boolean = false): Heard {
        val path = if (followUp) "/hear?follow_up=1" else "/hear"
        val body = request("POST", path, wav, "audio/wav", readTimeoutMs = 240_000)
        val json = JSONObject(String(body))
        return Heard(json.optString("text"), json.optBoolean("addressed"), json.optString("command"),
            json.optBoolean("owner", true))
    }

    fun command(text: String): VoiceReply {
        val body = request("POST", "/command", JSONObject().put("text", text).toString().toByteArray(), "application/json")
        val json = JSONObject(String(body))
        return VoiceReply(text, json.optString("reply"), json.optBoolean("duplicate"),
            json.optString("lang").takeIf { it.isNotBlank() && it != "null" },
            json.optString("interpret").takeIf { it.isNotBlank() && it != "null" })
    }

    /** Gyvas vertimas: frazė lietuviškai verčiama į `to`, frazė `to` kalba – į lietuvių. */
    fun interpret(wav: ByteArray, to: String): Interpreted {
        val body = request("POST", "/interpret?to=$to", wav, "audio/wav", readTimeoutMs = 120_000)
        val json = JSONObject(String(body))
        return Interpreted(json.optString("heard"), json.optString("text"), json.optString("lang", "lt"),
            json.optBoolean("stop"))
    }

    /** Atsakymas Leono balsu (MP3); `lang` – vertimas tariamas tos kalbos balsu. */
    /**
     * Tekstas -> kompiuterio balsas. Kompiuteris suvienodina garsumą (kaip savo garsiakalbyje), o
     * [thinking] frazės („Minutėlę.“) skamba tyliau už atsakymą.
     */
    fun speak(text: String, lang: String? = null, thinking: Boolean = false): Speech {
        val body = JSONObject().put("text", text.take(2000)).put("level", if (thinking) "thinking" else "reply")
        if (lang != null && lang != "lt") body.put("lang", lang)
        var voice: String? = null
        val mp3 = request("POST", "/speak", body.toString().toByteArray(), "application/json") {
            voice = it.getHeaderField("X-Jarvis-Voice")
        }
        return Speech(mp3, voice)
    }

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
        onOk: ((HttpURLConnection) -> Unit)? = null,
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
            if (code in 200..299) {
                onOk?.invoke(conn)
                return conn.inputStream.use { it.readBytes() }
            }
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
