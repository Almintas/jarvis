package lt.jarvis.android

/**
 * Stebi, ar Android neatėmė mikrofono. Dvi paprastos programėlės vienu metu įrašinėti negali: garsą gauna ta,
 * kurios langas ekrane, o kita (fone klausantis Jarvis) be jokios klaidos gauna vien nulius.
 *
 * Būsena išlieka ir perkūrus AudioRecord, todėl klaida nedingsta, kol garsas iš tikrųjų negrįžta.
 */
class MicWatch(
    private val lostAfter: Int = LOST_AFTER_CHUNKS,
    private val retryMs: Long = RETRY_MS,
) {
    enum class Event { NONE, LOST, RETRY, BACK }

    var lost = false
        private set
    private var badChunks = 0
    private var retryAt = 0L

    fun reset() {
        lost = false
        badChunks = 0
    }

    /**
     * Vienas mikrofono gabalas (80 ms).
     * @param zeros gabale vien nuliai (tikras mikrofonas ir tyloje duoda triukšmo).
     * @param silenced Android pats sako, kad šį įrašymą nutildė (AudioRecordingConfiguration.isClientSilenced).
     */
    fun feed(zeros: Boolean, silenced: Boolean, nowMs: Long): Event {
        if (!zeros && !silenced) {
            badChunks = 0
            if (!lost) return Event.NONE
            lost = false
            return Event.BACK
        }
        if (!lost) {
            if (++badChunks < lostAfter) return Event.NONE
            lost = true
            retryAt = nowMs + retryMs
            return Event.LOST
        }
        if (nowMs < retryAt) return Event.NONE
        retryAt = nowMs + retryMs
        return Event.RETRY
    }

    companion object {
        const val LOST_AFTER_CHUNKS = 50 // ~4 s
        const val RETRY_MS = 60_000L
    }
}
