package lt.jarvis.android

import android.util.Log
import com.anthropic.client.AnthropicClient
import com.anthropic.client.okhttp.AnthropicOkHttpClient
import com.anthropic.core.JsonValue
import com.anthropic.errors.AnthropicIoException
import com.anthropic.errors.AnthropicServiceException
import com.anthropic.models.beta.AnthropicBeta
import com.anthropic.models.beta.messages.BetaMessage
import com.anthropic.models.beta.messages.BetaOutputConfig
import com.anthropic.models.beta.messages.BetaContentBlockParam
import com.anthropic.models.beta.messages.BetaStopReason
import com.anthropic.models.beta.messages.BetaTool
import com.anthropic.models.beta.messages.BetaToolResultBlockParam
import com.anthropic.models.beta.messages.BetaUserLocation
import com.anthropic.models.beta.messages.BetaWebSearchTool20260318
import com.anthropic.models.beta.messages.MessageCreateParams
import java.time.Duration
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import org.json.JSONArray
import org.json.JSONObject

/**
 * Jarvio „smegenys“ telefone, kai kompiuteris nepasiekiamas. Eilė:
 *  1. paprastos komandos be AI ir be rakto (laikas, data, orai, laikmačiai, priminimai);
 *  2. Claude, jei įvestas (mokamas) Anthropic API raktas;
 *  3. Gemini, jei įvestas nemokamas Google AI Studio raktas;
 *  4. kitaip – pasako, ką gali be rakto.
 * Kompiuterio veiksmų (žaidimai, Chrome) čia nėra, bet telefono veiksmus (priminimai, kalendorius, muzika,
 * navigacija, užrašai) AI gali kviesti kaip įrankius per [actions].
 */
class PhoneBrain(
    private val prefs: Prefs,
    timers: TimerScheduler = TimerScheduler { _, _ -> },
    private val actions: PhoneActions = PhoneActions.NONE,
) {
    private val tools = PhoneTools(prefs, timers)
    private val gemini = GeminiBrain(tools, actions)
    private val history = ArrayDeque<Pair<String, String>>()
    private var lastTurnAt = 0L

    @Synchronized
    fun answer(text: String): String {
        tools.quickAnswer(text)?.let { return it }
        // Pokalbis tęsiamas, jei nuo paskutinio klausimo praėjo mažiau nei 10 minučių
        if (System.currentTimeMillis() - lastTurnAt > CONVERSATION_TIMEOUT_MS) history.clear()
        if (!prefs.hasClaudeKey) {
            if (!prefs.hasGeminiKey) {
                return "Kompiuteris išjungtas. Be jo galiu pasakyti laiką, orus ir nustatyti laikmatį. " +
                    "Į kitus klausimus atsakysiu, kai nustatymuose įvesite nemokamą Gemini raktą."
            }
            val reply = gemini.answer(prefs.geminiKey, history.toList(), text)
            if (reply.ok) remember(text, reply.text)
            return reply.text
        }
        val key = prefs.anthropicKey
        return try {
            val reply = askClaude(client(key), text)
            remember(text, reply)
            reply
        } catch (e: AnthropicServiceException) {
            Log.e(TAG, "Claude ${e.statusCode()}", e)
            when (e.statusCode()) {
                401 -> "Anthropic API raktas netinka. Patikrinkite jį nustatymuose."
                402, 403 -> "Anthropic paskyroje baigėsi kreditai arba nėra leidimo."
                429 -> "Claude šiuo metu per daug užimtas. Pabandykite po minutės."
                else -> "Claude grąžino klaidą ${e.statusCode()}."
            }
        } catch (e: AnthropicIoException) {
            Log.e(TAG, "Claude io", e)
            "Nepavyko prisijungti prie Claude. Ar telefone yra internetas?"
        }
    }

    private fun remember(question: String, reply: String) {
        history.addLast(question to reply)
        while (history.size > MAX_TURNS) history.removeFirst()
        lastTurnAt = System.currentTimeMillis()
    }

    private fun askClaude(client: AnthropicClient, text: String): String {
        val builder = MessageCreateParams.builder()
            .model(MODEL)
            .maxTokens(4096)
            .system(systemPrompt())
            .outputConfig(BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.LOW).build())
            .addTool(
                BetaWebSearchTool20260318.builder()
                    .maxUses(3)
                    .userLocation(BetaUserLocation.builder().country("LT").timezone("Europe/Vilnius").build())
                    .build(),
            )
            // Jei saugumo filtras atmeta užklausą, serveris pats perduoda ją kitam modeliui
            .addBeta(AnthropicBeta.SERVER_SIDE_FALLBACK_2026_07_01)
            .fallbacksDefault()
        if (actions !== PhoneActions.NONE) {
            (PhoneActionTools.DECLARATIONS + PhoneActionTools.TIMER).forEach { builder.addTool(claudeTool(it)) }
        }
        for ((q, a) in history) {
            builder.addUserMessage(q)
            builder.addAssistantMessage(a)
        }
        builder.addUserMessage(text)

        var response: BetaMessage = client.beta().messages().create(builder.build())
        // Ilga paieška internete gali būti pristabdyta (pause_turn): tęsiame ne daugiau kaip du kartus
        // Telefono įrankiai (tool_use) – iki 5 ratų
        var rounds = 0
        var toolRounds = 0
        while (true) {
            val stop = response.stopReason().orElse(null)
            if (stop == BetaStopReason.PAUSE_TURN && rounds++ < 2) {
                builder.addMessage(response)
            } else if (stop == BetaStopReason.TOOL_USE && toolRounds++ < 5) {
                builder.addMessage(response)
                val results = response.content().filter { it.isToolUse() }.map { block ->
                    val use = block.asToolUse()
                    @Suppress("UNCHECKED_CAST")
                    val input = runCatching { JSONObject(use.input(Map::class.java) as Map<String, Any?>) }
                        .getOrDefault(JSONObject())
                    val result = runTool(use.name(), input)
                    BetaContentBlockParam.ofToolResult(
                        BetaToolResultBlockParam.builder().toolUseId(use.id()).content(result).build(),
                    )
                }
                builder.addUserMessageOfContentBlockParams(results)
            } else {
                break
            }
            response = client.beta().messages().create(builder.build())
        }
        if (response.stopReason().orElse(null) == BetaStopReason.REFUSAL) {
            return "Atsiprašau, šio prašymo įvykdyti negaliu."
        }
        val reply = response.content()
            .filter { it.isText() }
            .joinToString("") { it.asText().text() }
            .trim()
        return reply.ifEmpty { "Gerai." }
    }

    private fun runTool(name: String, args: JSONObject): String = when (name) {
        "set_timer" -> tools.setTimer(args.optLong("seconds"), args.optString("reminder"))
        else -> actions.run(name, args) ?: "Nežinomas įrankis: $name"
    }

    private fun systemPrompt() = systemPrompt(
        if (actions !== PhoneActions.NONE) SYSTEM_PROMPT + "\n\n" + PHONE_ACTIONS_PROMPT else SYSTEM_PROMPT,
        PhoneMemory.facts(prefs),
    )

    companion object {
        private const val TAG = "JarvisBrain"
        private const val MODEL = "claude-opus-5-5"
        private const val MAX_TURNS = 6
        private const val CONVERSATION_TIMEOUT_MS = 10 * 60_000L

        fun systemPrompt(base: String, facts: List<String> = emptyList()): String {
            val now = LocalDateTime.now()
            val weekday = PhoneTools.WEEKDAYS[now.dayOfWeek.value - 1]
            val known = if (facts.isEmpty()) "" else
                "\n\nKą žinai apie vartotoją (jo paties prašymu įsiminta):\n" + facts.joinToString("\n") { "- $it" }
            return base + known +
                "\n\nDabar: ${now.format(DateTimeFormatter.ofPattern("yyyy-MM-dd"))}, $weekday, " +
                "${now.format(DateTimeFormatter.ofPattern("HH:mm"))} (vietos laikas)."
        }

        /** JSON Schema aprašas (PhoneActionTools) -> Claude įrankis. */
        private fun claudeTool(decl: JSONObject): BetaTool {
            val params = decl.optJSONObject("parameters") ?: JSONObject()
            val props = params.optJSONObject("properties") ?: JSONObject()
            val properties = BetaTool.InputSchema.Properties.builder()
            for (key in props.keys()) properties.putAdditionalProperty(key, JsonValue.from(plain(props.get(key))))
            val required = params.optJSONArray("required")?.let { r -> (0 until r.length()).map { r.getString(it) } }.orEmpty()
            return BetaTool.builder()
                .name(decl.getString("name"))
                .description(decl.optString("description"))
                .inputSchema(BetaTool.InputSchema.builder().properties(properties.build()).required(required).build())
                .build()
        }

        /** org.json -> paprasti Java Map / List, kuriuos supranta JsonValue.from. */
        private fun plain(v: Any?): Any? = when (v) {
            is JSONObject -> v.keys().asSequence().associateWith { plain(v.get(it)) }
            is JSONArray -> (0 until v.length()).map { plain(v.get(it)) }
            JSONObject.NULL -> null
            else -> v
        }

        const val PHONE_ACTIONS_PROMPT = """Telefone gali atlikti veiksmus įrankiais: priminimai konkrečiu laiku (set_reminder), laikmačiai
(set_timer), priminimų sąrašas ir atšaukimas, kalendorius, baterija, muzika (play_music, media_control), navigacija,
žadintuvas, programų atidarymas, užrašai ir sąrašai, atmintis (remember, forget), ilgas tyrimas
Claude programėlėje (research_in_claude). Kai vartotojas prašo tokio veiksmo,
iškviesk įrankį ir trumpai pasakyk rezultatą. Skambinti ir rašyti SMS įrankių neturi: paprašyk pasakyti tiesiai,
pvz. „paskambink mamai“ ar „parašyk Jonui, kad vėluosiu“."""

        @Volatile private var cached: Pair<String, AnthropicClient>? = null

        /** Klientas kuriamas vieną kartą (jis laiko ryšių telkinį); naujas tik pasikeitus raktui. */
        @Synchronized
        private fun client(key: String): AnthropicClient {
            cached?.let { (k, c) -> if (k == key) return c else c.close() }
            val c = AnthropicOkHttpClient.builder()
                .apiKey(key)
                .timeout(Duration.ofSeconds(90))
                .build()
            cached = key to c
            return c
        }

        const val SYSTEM_PROMPT = """Tu esi Jarvis – asmeninis vartotojo asistentas, ramus, mandagus ir šmaikštus britų liokajus.
Visada atsakyk taisyklinga lietuvių kalba. Nesikreipk į vartotoją „pone“ ar kitais titulais, kalbėk tiesiai.

Dabar veiki vartotojo telefone, nes jo kompiuteris išjungtas arba nepasiekiamas.
Atsakyk į bet kokius klausimus: bendrų žinių, mokslo, istorijos, skaičiavimų, vertimų, patarimų, receptų,
žaidimų (pvz. Raid: Shadow Legends) ar tiesiog pokalbio. Jei reikia naujausios informacijos (orai, naujienos,
kainos, rezultatai) – pasinaudok paieška internete.

Atsakymas bus perskaitytas balsu, todėl:
- kalbėk labai trumpai: vienas, daugiausia du trumpi sakiniai, nebent vartotojas aiškiai paprašo plačiau;
- po paieškos internete pasakyk tik esmę (pvz. temperatūrą ir ar lis), niekada neminėk šaltinių ar svetainių;
- jokio Markdown, sąrašų, lentelių, nuorodų, emoji ar kodo;
- skaičius, datas ir matavimo vienetus rašyk taip, kaip jie tariami.
- Jei komanda atrodo kreivai atpažinta, spėk, ką vartotojas turėjo omenyje.

Kompiuterio valdyti dabar negali: kompiuterio programų ir žaidimų paleidimas, Chrome, YouTube kompiuteryje, garsas ir langai
veikia tik kai kompiuteris įjungtas. Jei to paprašoma, trumpai pasakyk, kad kompiuteris išjungtas ar nepasiekiamas.
Niekada neapsimesk, kad veiksmą atlikai."""
    }
}
