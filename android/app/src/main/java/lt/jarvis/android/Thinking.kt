package lt.jarvis.android

import java.util.concurrent.Callable
import java.util.concurrent.ExecutionException
import java.util.concurrent.ExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * Kaip kompiuteryje (jarvis/voice/assistant.py): kol Claude galvoja ar ieško internete, Jarvis trumpai
 * praneša, kad girdėjo („Minutėlę.“), o ilgas atsakymas įgarsinamas dalimis – pirmas sakinys skamba,
 * kol ruošiamas likęs tekstas.
 */
object Thinking {
    const val AFTER_MS = 1_500L
    const val STILL_AFTER_MS = 9_000L
    val PHRASES = listOf("Minutėlę.", "Žiūriu.", "Tuoj pažiūrėsiu.", "Sekundėlę.", "Galvoju.", "Pažiūrėkim.", "Tuojau.")
    const val STILL = "Dar ieškau, minutėlę."
    /** Kai ilgai užtrunka – vis kita frazė, kad neskambėtų visada tas pats „Dar ieškau“. */
    val STILL_PHRASES = listOf(STILL, "Vis dar galvoju.", "Dar truputį.", "Jau netrukus.", "Dar dirbu su tuo.")
    private const val SPLIT_MIN_CHARS = 90

    /** Visos frazės, kurias verta įgarsinti iš anksto (talpykloje jos skamba iškart). */
    val ALL: List<String> get() = PHRASES + STILL_PHRASES

    const val POLL_MS = 700L // kaip dažnai klausti kompiuterio, ką jis daro
    const val GAP_MS = 2_500L // naują veiksmą sakyti ne dažniau nei tiek
    const val REPEAT_GAP_MS = 6_000L // tas pats veiksmas kartojasi (antra paieška) – ne dažniau nei tiek
    const val MAX_STILL = 2 // „Vis dar …“ ne daugiau kaip tiek kartų per vieną atsakymą

    /**
     * Ką kompiuteris dabar daro (GET /activity): [seq] didėja su kiekvienu veiksmu (ir kai tas pats
     * kartojasi), [text] – pagrindinė frazė („Ieškau internete.“, tuščia – tik galvoja), kiti – jos variantai.
     */
    data class Doing(
        val seq: Int,
        val text: String,
        val say: List<String> = emptyList(),
        val again: List<String> = emptyList(),
        val still: List<String> = emptyList(),
    ) {
        companion object {
            fun fromJson(json: org.json.JSONObject): Doing {
                val phrases = json.optJSONObject("phrases")
                fun list(name: String): List<String> {
                    val a = phrases?.optJSONArray(name) ?: return emptyList()
                    return (0 until a.length()).map { a.optString(it) }.filter { it.isNotBlank() }
                }
                val text = json.optString("text")
                return Doing(json.optInt("seq"), text, list("say").ifEmpty { listOfNotNull(text.ifBlank { null }) },
                    list("again"), list("still"))
            }
        }
    }

    /** Neseniai pasakytos frazės – jų vengiama, kad neskambėtų kaip įstrigusi plokštelė (kaip activity.Picker). */
    private val recent = ArrayDeque<String>()

    @Synchronized
    fun pickFrom(options: List<String>): String {
        val unique = options.distinct()
        val choice = (unique.filter { it !in recent }.ifEmpty { unique }).random()
        recent.addLast(choice)
        while (recent.size > 8) recent.removeFirst()
        return choice
    }

    /**
     * Vykdo `work` kitoje gijoje; jei per [afterMs] atsakymo nėra – pasako, ką Jarvis daro („Ieškau internete.“,
     * kai kompiuteris tai praneša per [activity], kitaip „Minutėlę.“). Kol laukiama: naujas veiksmas – jo frazė,
     * tas pats kartojasi – „Tikrinu dar vieną šaltinį.“, ilgai nieko naujo – „Vis dar galvoju.“ (iki [maxStill]
     * kartų, pirmą kartą po [stillAfterMs] nuo pradžios). Kaip kompiuteryje (assistant._say_activity).
     * Klaida perduodama kvietėjui tokia, kokia buvo.
     */
    fun <T> withFiller(
        executor: ExecutorService,
        say: (String) -> Unit,
        afterMs: Long = AFTER_MS,
        stillAfterMs: Long = STILL_AFTER_MS,
        pick: () -> String = { pickFrom(PHRASES) },
        pickStill: () -> String = { pickFrom(STILL_PHRASES) },
        activity: (() -> Doing?)? = null,
        maxStill: Int = MAX_STILL,
        work: () -> T,
    ): T {
        val future = executor.submit(Callable { work() })
        try {
            try {
                return future.get(afterMs, TimeUnit.MILLISECONDS)
            } catch (_: TimeoutException) {
            }
            var current = activity?.invoke()
            runCatching { say(current?.takeIf { it.text.isNotBlank() }?.let { pickFrom(it.say) } ?: pick()) }
            var lastSaid = System.currentTimeMillis()
            var stills = 0
            val stillGap = (stillAfterMs - afterMs).coerceAtLeast(1)
            while (true) {
                val untilStill = if (stills < maxStill) lastSaid + stillGap * (1 + stills) - System.currentTimeMillis()
                else Long.MAX_VALUE
                val wait = if (activity != null) minOf(POLL_MS, untilStill) else untilStill
                try {
                    return if (wait == Long.MAX_VALUE) future.get()
                    else future.get(wait.coerceAtLeast(0), TimeUnit.MILLISECONDS)
                } catch (_: TimeoutException) {
                }
                val now = activity?.invoke()
                val quiet = System.currentTimeMillis() - lastSaid
                val news = now != null && now.seq != (current?.seq ?: 0) && now.text.isNotBlank()
                var adopt = news
                val phrase = when {
                    news && now!!.text != current?.text && quiet >= GAP_MS -> pickFrom(now.say)
                    news && now!!.text == current?.text && quiet >= REPEAT_GAP_MS -> pickFrom(now.again.ifEmpty { now.say })
                    stills < maxStill && quiet >= stillGap * (1 + stills) -> {
                        stills++
                        adopt = false // naujas veiksmas (jei buvo) dar nepasakytas – pasakys kitą kartą
                        val doing = current
                        if (doing != null && doing.text.isNotBlank() && doing.still.isNotEmpty()) pickFrom(doing.still)
                        else pickStill()
                    }
                    else -> null
                } ?: continue
                if (adopt) current = now
                runCatching { say(phrase) }
                lastSaid = System.currentTimeMillis()
            }
        } catch (e: ExecutionException) {
            throw e.cause ?: e
        }
    }

    /** (pirmas sakinys, likusi dalis) – tik ilgiems tekstams; trumpi lieka vientisi (ir talpykloje). */
    fun splitFirstSentence(text: String): Pair<String, String> {
        if (text.length < SPLIT_MIN_CHARS) return text to ""
        val m = Regex("[.!?…](?=\\s+\\S)").find(text) ?: return text to ""
        val end = m.range.last + 1
        if (end < 15 || text.length - end < 15) return text to ""
        return text.substring(0, end).trim() to text.substring(end).trim()
    }
}
