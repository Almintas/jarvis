package lt.jarvis.android

import android.util.Log
import com.anthropic.client.AnthropicClient
import com.anthropic.client.okhttp.AnthropicOkHttpClient
import com.anthropic.errors.AnthropicIoException
import com.anthropic.errors.AnthropicServiceException
import com.anthropic.models.beta.AnthropicBeta
import com.anthropic.models.beta.messages.BetaMessage
import com.anthropic.models.beta.messages.BetaOutputConfig
import com.anthropic.models.beta.messages.BetaStopReason
import com.anthropic.models.beta.messages.BetaUserLocation
import com.anthropic.models.beta.messages.BetaWebSearchTool20260318
import com.anthropic.models.beta.messages.MessageCreateParams
import java.time.Duration
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/**
 * Jarvio „smegenys“ telefone: kai kompiuteris nepasiekiamas, telefonas pats kalbasi su Claude
 * (Anthropic API su vartotojo raktu). Kompiuterio veiksmų (žaidimai, Chrome) čia nėra.
 * Laiką ir datą pasako ir be rakto.
 */
class PhoneBrain(private val prefs: Prefs) {
    private val history = ArrayDeque<Pair<String, String>>()
    private var lastTurnAt = 0L

    @Synchronized
    fun answer(text: String): String {
        localAnswer(text)?.let { return it }
        val key = prefs.anthropicKey
        if (!prefs.hasClaudeKey) {
            return "Kompiuteris išjungtas, o be Anthropic API rakto telefone galiu pasakyti tik laiką ir datą."
        }
        // Pokalbis tęsiamas, jei nuo paskutinio klausimo praėjo mažiau nei 10 minučių
        if (System.currentTimeMillis() - lastTurnAt > CONVERSATION_TIMEOUT_MS) history.clear()
        return try {
            val reply = askClaude(client(key), text)
            history.addLast(text to reply)
            while (history.size > MAX_TURNS) history.removeFirst()
            lastTurnAt = System.currentTimeMillis()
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
        for ((q, a) in history) {
            builder.addUserMessage(q)
            builder.addAssistantMessage(a)
        }
        builder.addUserMessage(text)

        var response: BetaMessage = client.beta().messages().create(builder.build())
        // Ilga paieška internete gali būti pristabdyta (pause_turn): tęsiame ne daugiau kaip du kartus
        var rounds = 0
        while (response.stopReason().orElse(null) == BetaStopReason.PAUSE_TURN && rounds++ < 2) {
            builder.addMessage(response)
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

    private fun systemPrompt(): String {
        val now = LocalDateTime.now()
        val weekday = WEEKDAYS[now.dayOfWeek.value - 1]
        return SYSTEM_PROMPT +
            "\n\nDabar: ${now.format(DateTimeFormatter.ofPattern("yyyy-MM-dd"))}, $weekday, " +
            "${now.format(DateTimeFormatter.ofPattern("HH:mm"))} (vietos laikas)."
    }

    companion object {
        private const val TAG = "JarvisBrain"
        private const val MODEL = "claude-opus-5-5"
        private const val MAX_TURNS = 6
        private const val CONVERSATION_TIMEOUT_MS = 10 * 60_000L

        private val WEEKDAYS = listOf(
            "pirmadienis", "antradienis", "trečiadienis", "ketvirtadienis", "penktadienis", "šeštadienis", "sekmadienis",
        )
        private val MONTHS = listOf(
            "sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio",
            "liepos", "rugpjūčio", "rugsėjo", "spalio", "lapkričio", "gruodžio",
        )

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

        /** Paprasti klausimai, į kuriuos telefonas atsako pats, be interneto. */
        fun localAnswer(text: String, now: LocalDateTime = LocalDateTime.now()): String? {
            val t = text.lowercase()
            if (("kiek" in t && "valand" in t) || "koks laikas" in t || "kiek laiko" in t) {
                return "Dabar %d:%02d.".format(now.hour, now.minute)
            }
            if ("kokia" in t && ("diena" in t || "data" in t || "šiandien" in t)) {
                val weekday = WEEKDAYS[now.dayOfWeek.value - 1]
                return "Šiandien $weekday, ${MONTHS[now.monthValue - 1]} ${now.dayOfMonth} diena."
            }
            return null
        }

        private const val SYSTEM_PROMPT = """Tu esi Jarvis – asmeninis vartotojo asistentas, ramus, mandagus ir šmaikštus britų liokajus.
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

Kompiuterio valdyti dabar negali: programų ir žaidimų paleidimas, Chrome, YouTube kompiuteryje, garsas ir langai
veikia tik kai kompiuteris įjungtas. Jei to paprašoma, trumpai pasakyk, kad kompiuteris išjungtas ar nepasiekiamas.
Niekada neapsimesk, kad veiksmą atlikai."""
    }
}
