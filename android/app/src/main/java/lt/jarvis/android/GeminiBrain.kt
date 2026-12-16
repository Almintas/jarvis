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
class GeminiBrain(private val tools: PhoneTools, private val actions: PhoneActions = PhoneActions.NONE) {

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
                val response = try {
                    generate(key, contents, search = !searchUnsupported)
                } catch (e: GeminiException) {
                    // Jei šis raktas ar modelis paieškos kartu su įrankiais nepalaiko – toliau be paieškos
                    if (e.code != 400 || searchUnsupported || "API key" in e.message.orEmpty()) throw e
                    Log.w(TAG, "Gemini be paieškos: ${e.message}")
                    searchUnsupported = true
                    generate(key, contents, search = false)
                }
                val candidate = response.optJSONArray("candidates")?.optJSONObject(0)
                    ?: return Reply(blockedText(response), false)
                val content = candidate.optJSONObject("content") ?: return Reply("Gerai.", true)
                val parts = content.optJSONArray("parts") ?: JSONArray()
                // Paieškos (toolCall / toolResponse) dalis Gemini atlieka pats; mums – tik telefono įrankiai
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
                    429 -> "Gemini užklausų limitas baigėsi arba klausiama per dažnai. Pabandykite po minutės."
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
        else -> actions.run(name, args) ?: "Nežinomas įrankis: $name"
    }

    private fun generate(key: String, contents: JSONArray, search: Boolean): JSONObject {
        val functions = JSONArray()
        for (i in 0 until FUNCTIONS.length()) functions.put(FUNCTIONS.get(i))
        if (actions !== PhoneActions.NONE) PhoneActionTools.DECLARATIONS.forEach { functions.put(it) }
        val toolList = JSONArray().put(JSONObject().put("functionDeclarations", functions))
        val body = JSONObject()
            .put("systemInstruction", turn("user", systemPrompt(search)).apply { remove("role") })
            .put("contents", contents)
            .put("generationConfig", JSONObject().put("maxOutputTokens", 2048))
        if (search) {
            // Google paieška (naujienos, kainos, rezultatai) kartu su telefono įrankiais
            toolList.put(JSONObject().put("googleSearch", JSONObject()))
            body.put(
                "toolConfig",
                JSONObject()
                    .put("includeServerSideToolInvocations", true)
                    .put("functionCallingConfig", JSONObject().put("mode", "VALIDATED")),
            )
        }
        body.put("tools", toolList)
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

    private fun systemPrompt(search: Boolean): String {
        val base = if (search) SYSTEM_PROMPT else SYSTEM_PROMPT_NO_SEARCH
        val withPhone = if (actions !== PhoneActions.NONE) base + "\n\n" + PhoneBrain.PHONE_ACTIONS_PROMPT else base
        return PhoneBrain.systemPrompt(withPhone, PhoneMemory.facts(tools.prefs))
    }

    private class GeminiException(val code: Int, message: String) : IOException(message)

    companion object {
        private const val TAG = "JarvisGemini"
        private const val MODEL = "gemini-3.8-flash"
        private const val MAX_TOOL_ROUNDS = 5

        /** Raktas ar modelis nepalaiko paieškos kartu su įrankiais (iki programėlės perkrovimo). */
        @Volatile private var searchUnsupported = false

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

        private const val SEARCH_SENTENCE =
            "Jei reikia naujausios informacijos (orai, naujienos,\nkainos, rezultatai) – pasinaudok paieška internete."

        private val SYSTEM_PROMPT = PhoneBrain.SYSTEM_PROMPT.replace(
            SEARCH_SENTENCE,
            "Orams naudok get_weather, laikmačiams „po N minučių“ – set_timer. Naujienoms, kainoms, rezultatams, " +
                "renginiams ir kitai naujausiai informacijai naudok Google paiešką.",
        )

        private val SYSTEM_PROMPT_NO_SEARCH = PhoneBrain.SYSTEM_PROMPT.replace(
            SEARCH_SENTENCE,
            "Orams naudok get_weather, laikmačiams „po N minučių“ – set_timer. Paieškos internete neturi: " +
                "jei klausiama naujienų, kainų ar rezultatų, pasakyk, ką žinai, ir kad informacija gali būti pasenusi.",
        )
    }
}
