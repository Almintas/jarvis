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

    /**
     * Vykdo `work` kitoje gijoje; jei per [afterMs] atsakymo nėra – `say(„Minutėlę.“)`, po [stillAfterMs] –
     * `say(„Dar ieškau...“)`. Klaida perduodama kvietėjui tokia, kokia buvo.
     */
    fun <T> withFiller(
        executor: ExecutorService,
        say: (String) -> Unit,
        afterMs: Long = AFTER_MS,
        stillAfterMs: Long = STILL_AFTER_MS,
        pick: () -> String = { PHRASES.random() },
        pickStill: () -> String = { STILL_PHRASES.random() },
        work: () -> T,
    ): T {
        val future = executor.submit(Callable { work() })
        try {
            try {
                return future.get(afterMs, TimeUnit.MILLISECONDS)
            } catch (_: TimeoutException) {
            }
            val started = System.currentTimeMillis()
            runCatching { say(pick()) }
            val left = stillAfterMs - afterMs - (System.currentTimeMillis() - started)
            try {
                return future.get(left.coerceAtLeast(0), TimeUnit.MILLISECONDS)
            } catch (_: TimeoutException) {
            }
            runCatching { say(pickStill()) }
            return future.get()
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
