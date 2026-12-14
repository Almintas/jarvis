package lt.jarvis.android

import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Nemokamas AI telefone: Google Gemini API su nemokamu Google AI Studio raktu.
 * Nemokamame plane Google naudoja užklausas savo produktams tobulinti, todėl jautrių dalykų nesakykite.
 * Orus ir laikmačius Gemini kviečia kaip įrankius, o juos vykdo telefonas (PhoneTools).
 */
class GeminiBrain(private val tools: PhoneTools) {

    data class Reply(val text: String, val ok: Boolean)

    fun answer(key: String, history: List<Pair<String, String>>, text: String): Reply {
        val contents = JSONArray()
        for ((q, a) in history) {
            contents.put(turn("user", q))
            contents.put(turn("model", a))
        }
        contents.put(turn("user", text))
        return try {
            for (round in 0 until MAX_TOOL_ROUNDS) {
                val response = generate(key, contents)
                val candidate = response.optJSONArray("candidates")?.optJSONObject(0)
                    ?: return Reply(blockedText(response), false)
                val content = candidate.optJSONObject("content") ?: return Reply("Gerai.", true)
                val parts = content.optJSONArray("parts") ?: JSONArray()
                val calls = (0 until parts.length()).mapNotNull { parts.getJSONObject(it).optJSONObject("functionCall") }
                if (calls.isEmpty()) {
                    val reply = (0 until parts.length())
                        .map { parts.getJSONObject(it) }
                        .filter { !it.optBoolean("thought") }
                        .joinToString("") { it.optString("text") }
                        .trim()
                    return Reply(reply.ifEmpty { "Gerai." }, true)
                }
                // Modelio atsakymas grąžinamas toks, koks buvo (su „thought signature“), tada įrankių rezultatai
                contents.put(content)
                val results = JSONArray()
                for (call in calls) {
                    val result = runTool(call.optString("name"), call.optJSONObject("args") ?: JSONObject())
                    results.put(
                        JSONObject().put(
                            "functionResponse",
                            JSONObject()
                                .put("name", call.optString("name"))
                                .apply { if (call.has("id")) put("id", call.getString("id")) }
                                .put("response", JSONObject().put("result", result)),
                        ),
                    )
                }
                contents.put(JSONObject().put("role", "user").put("parts", results))
            }
            Reply("Atsiprašau, užduotis užtruko per ilgai.", false)
        } catch (e: GeminiException) {
            Log.e(TAG, "Gemini ${e.code}", e)
            Reply(
                when (e.code) {
                    400 -> if ("API key" in e.message.orEmpty()) "Gemini raktas netinka. Patikrinkite jį nustatymuose."
                    else "Gemini nesuprato užklausos."
                    401, 403 -> "Gemini raktas netinka. Patikrinkite jį nustatymuose."
                    429 -> "Šiandien nemokamų Gemini užklausų limitas baigėsi arba klausiama per dažnai. Pabandykite vėliau."
                    else -> "Gemini grąžino klaidą ${e.code}."
                },
                false,
            )
        } catch (e: IOException) {
            Log.e(TAG, "Gemini io", e)
            Reply("Nepavyko prisijungti prie Gemini. Ar telefone yra internetas?", false)
        }
    }

    private fun runTool(name: String, args: JSONObject): String = when (name) {
        "get_weather" -> tools.weather(args.optString("city"), args.optString("day", "now"))
        "set_timer" -> tools.setTimer(args.optLong("seconds"), args.optString("reminder"))
        else -> "Nežinomas įrankis: $name"
    }

    private fun generate(key: String, contents: JSONArray): JSONObject {
        val body = JSONObject()
            .put("systemInstruction", turn("user", PhoneBrain.systemPrompt(SYSTEM_PROMPT)).apply { remove("role") })
            .put("contents", contents)
            .put("tools", JSONArray().put(JSONObject().put("functionDeclarations", FUNCTIONS)))
            .put("generationConfig", JSONObject().put("maxOutputTokens", 2048))
        val conn = URL("https://generativelanguage.googleapis.com/v1beta/models/$MODEL:generateContent")
            .openConnection() as HttpURLConnection
        try {
            conn.requestMethod = "POST"
            conn.connectTimeout = 10_000
            conn.readTimeout = 60_000
            conn.setRequestProperty("x-goog-api-key", key)
            conn.setRequestProperty("Content-Type", "application/json")
            conn.doOutput = true
            val bytes = body.toString().toByteArray()
            conn.setFixedLengthStreamingMode(bytes.size)
            conn.outputStream.use { it.write(bytes) }
            val code = conn.responseCode
            if (code !in 200..299) {
                val detail = conn.errorStream?.use { String(it.readBytes()) }.orEmpty()
                val message = runCatching { JSONObject(detail).getJSONObject("error").optString("message") }.getOrNull()
                throw GeminiException(code, message ?: detail.take(200))
            }
            return JSONObject(conn.inputStream.use { String(it.readBytes()) })
        } finally {
            conn.disconnect()
        }
    }

    private fun blockedText(response: JSONObject): String {
        val reason = response.optJSONObject("promptFeedback")?.optString("blockReason").orEmpty()
        return if (reason.isNotEmpty()) "Atsiprašau, į tai atsakyti negaliu." else "Gemini neatsakė. Pabandykite dar kartą."
    }

    private class GeminiException(val code: Int, message: String) : IOException(message)

    companion object {
        private const val TAG = "JarvisGemini"
        private const val MODEL = "gemini-3.8-flash"
        private const val MAX_TOOL_ROUNDS = 4

        private fun turn(role: String, text: String) = JSONObject()
            .put("role", role)
            .put("parts", JSONArray().put(JSONObject().put("text", text)))

        private val FUNCTIONS = JSONArray()
            .put(
                JSONObject()
                    .put("name", "get_weather")
                    .put("description", "Orų prognozė. Grąžina trumpą lietuvišką tekstą, kurį galima pasakyti.")
                    .put(
                        "parameters",
                        JSONObject().put("type", "object").put(
                            "properties",
                            JSONObject()
                                .put("city", JSONObject().put("type", "string")
                                    .put("description", "Miestas vardininku lietuviškai, pvz. Kaunas. Tuščia – vartotojo miestas."))
                                .put("day", JSONObject().put("type", "string")
                                    .put("enum", JSONArray(listOf("now", "tomorrow", "day_after")))),
                        ),
                    ),
            )
            .put(
                JSONObject()
                    .put("name", "set_timer")
                    .put("description", "Laikmatis arba priminimas: po nurodyto laiko telefonas pyptels ir pasakys priminimą.")
                    .put(
                        "parameters",
                        JSONObject().put("type", "object").put(
                            "properties",
                            JSONObject()
                                .put("seconds", JSONObject().put("type", "integer").put("description", "Po kiek sekundžių"))
                                .put("reminder", JSONObject().put("type", "string")
                                    .put("description", "Ką priminti, pvz. „išjungti orkaitę“. Tuščia – paprastas laikmatis.")),
                        ).put("required", JSONArray().put("seconds")),
                    ),
            )

        private val SYSTEM_PROMPT = PhoneBrain.SYSTEM_PROMPT.replace(
            "Jei reikia naujausios informacijos (orai, naujienos,\nkainos, rezultatai) – pasinaudok paieška internete.",
            "Orams naudok get_weather, laikmačiams ir priminimams – set_timer. Paieškos internete neturi: " +
                "jei klausiama naujienų, kainų ar rezultatų, pasakyk, ką žinai, ir kad informacija gali būti pasenusi.",
        )
    }
}
