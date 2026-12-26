package lt.jarvis.android

import kotlin.math.max

/**
 * Sprendžia, ar openWakeWord rezultatas tikrai „Hey Jarvis“, kad Jarvis neįsijungtų savaime.
 *
 * Anksčiau užteko vieno 80 ms gabalo su tikimybe ≥ slenkstis. Modelis kartais trumpam „šokteli“
 * nuo ventiliatoriaus, šaldytuvo, televizoriaus ar tylos šnaresio, ir Jarvis pyptelėdavo, kai
 * niekas nieko nesakė. Dabar reikia abiejų:
 *  1. tikimybė ≥ slenkstis bent [PATIENCE] gabalus iš eilės (tikras „Hey Jarvis“ laikosi 3–10 gabalų);
 *  2. per paskutinę ~1,3 s buvo garsas, aiškiai garsesnis už aplinkos triukšmą (kažkas kalbėjo).
 *
 * Aplinkos triukšmas – tyliausių paskutinių ~5 s gabalų lygis (20-as procentilis), ne vidurkis.
 * Anksčiau vidurkis apimdavo ir paties žmogaus ar televizoriaus kalbą, triukšmo lygis išaugdavo
 * iki kalbos lygio, ir „Hey Jarvis“ tekdavo rėkti kelis kartus.
 *
 * Modelis išmokytas angliškai: lietuviškai ištartam „Hei Džarvis“ dažnai duoda tik 0,2–0,3. Todėl po
 * „beveik“ išgirsto vardo [REPEAT_CHUNKS] gabalų slenkstis žemesnis, bet tik jei dabartinis garsas panašus į
 * aną bandymą (WakeRepeat). Vien laiko neužtenka: įprastame pokalbyje „beveik“ pasitaiko dažnai, ir du
 * skirtingi žodžiai iš eilės pažadindavo Jarvį, kai jo niekas nekvietė.
 */
class WakeGate(private val patience: Int = PATIENCE) {
    private val levels = ArrayDeque<Double>()
    private val history = ArrayDeque<Double>()
    private var above = 0
    private var rejectedLogged = false
    private var attempt = 0f // didžiausia dabartinio bandymo tikimybė
    private var repeatLeft = 0 // kiek gabalų dar galioja žemesnis slenkstis

    /** Ar paskutinį kartą pabusta tik dėl žemesnio slenksčio kartojant (žurnalui). */
    var wokeOnRepeat = false
        private set

    /** Aplinkos triukšmo lygis (RMS): tyliausi paskutinių ~5 s gabalai. */
    val noise: Double
        get() {
            if (history.size < MIN_HISTORY) return DEFAULT_NOISE
            val sorted = history.sorted()
            return sorted[sorted.size / 5]
        }

    /** Paskutinio atmesto bandymo priežastis (žurnalui), arba null. */
    var rejected: String? = null
        private set

    fun reset() {
        levels.clear()
        above = 0
        rejectedLogged = false
        attempt = 0f
        repeatLeft = 0
    }

    /**
     * @param voiceMatch garsas sutampa su savininko pavyzdžiais (WakeVoice): slenksčio siekti nebereikia.
     * @param repeatMatch garsas panašus į ką tik „beveik“ išgirstą bandymą (WakeRepeat): galioja žemesnis slenkstis.
     * @return true – Jarvis turi pabusti.
     */
    fun feed(
        score: Float, rms: Double, threshold: Float, voiceMatch: Boolean = false, repeatMatch: Boolean = false,
    ): Boolean {
        rejected = null
        levels.addLast(rms)
        while (levels.size > WINDOW) levels.removeFirst()
        history.addLast(rms)
        while (history.size > HISTORY) history.removeFirst()

        val limit = if (repeatLeft > 0 && repeatMatch) threshold * REPEAT_RATIO else threshold
        if (repeatLeft > 0) repeatLeft--
        trackAttempt(score)
        if (score >= limit) above++ else above = 0
        if (above < patience && !voiceMatch) {
            if (above == 0) rejectedLogged = false
            return false
        }

        val loudest = this.loudest
        val speech = speechLevel
        if (loudest < speech) {
            // Tylus garsas: modelis „išgirdo“ triukšme. Žurnale tik kartą per vieną tokį šuolį.
            if (!rejectedLogged) {
                rejected = "per tylu (%.0f < %.0f)".format(loudest, speech)
                rejectedLogged = true
            }
            return false
        }
        wokeOnRepeat = score < threshold && above >= patience
        return true
    }

    private val loudest get() = levels.maxOrNull() ?: 0.0
    private val speechLevel get() = max(noise * SPEECH_OVER_NOISE, MIN_SPEECH_RMS)

    /** Bandymas baigiasi tikimybei nukritus; „beveik“ išgirstas ir garsiai pasakytas įjungia žemesnį slenkstį. */
    private fun trackAttempt(score: Float) {
        if (score >= ATTEMPT_END) {
            attempt = max(attempt, score)
            return
        }
        if (attempt >= NEAR_MISS_MIN && loudest >= speechLevel) repeatLeft = REPEAT_CHUNKS
        attempt = 0f
    }

    companion object {
        /** Kiek 80 ms gabalų iš eilės tikimybė turi būti virš slenksčio. */
        const val PATIENCE = 2
        /** Mažesnė tikimybė nelaikoma bandymu pasakyti „Hey Jarvis“. */
        const val NEAR_MISS_MIN = 0.15f
        /** Tikimybei nukritus žemiau, bandymas baigtas. */
        const val ATTEMPT_END = 0.05f
        const val REPEAT_CHUNKS = 250 // ~20 s
        const val REPEAT_RATIO = 0.6f
        private const val WINDOW = 16 // ~1,3 s, kaip „Hey Jarvis“ modelio langas
        private const val HISTORY = 64 // ~5 s
        private const val MIN_HISTORY = 12
        private const val DEFAULT_NOISE = 150.0
        private const val SPEECH_OVER_NOISE = 2.0
        private const val MIN_SPEECH_RMS = 180.0
    }
}
