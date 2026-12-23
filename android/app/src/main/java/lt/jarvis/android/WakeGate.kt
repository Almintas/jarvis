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
 */
class WakeGate(private val patience: Int = PATIENCE) {
    private val levels = ArrayDeque<Double>()
    private val history = ArrayDeque<Double>()
    private var above = 0
    private var rejectedLogged = false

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
    }

    /** @return true – Jarvis turi pabusti. */
    fun feed(score: Float, rms: Double, threshold: Float): Boolean {
        rejected = null
        levels.addLast(rms)
        while (levels.size > WINDOW) levels.removeFirst()
        history.addLast(rms)
        while (history.size > HISTORY) history.removeFirst()

        if (score < threshold) {
            above = 0
            rejectedLogged = false
            return false
        }
        above++
        if (above < patience) return false

        val loudest = levels.maxOrNull() ?: 0.0
        val speech = max(noise * SPEECH_OVER_NOISE, MIN_SPEECH_RMS)
        if (loudest < speech) {
            // Tylus garsas: modelis „išgirdo“ triukšme. Žurnale tik kartą per vieną tokį šuolį.
            if (!rejectedLogged) {
                rejected = "per tylu (%.0f < %.0f)".format(loudest, speech)
                rejectedLogged = true
            }
            return false
        }
        return true
    }

    companion object {
        /** Kiek 80 ms gabalų iš eilės tikimybė turi būti virš slenksčio. */
        const val PATIENCE = 2
        private const val WINDOW = 16 // ~1,3 s, kaip „Hey Jarvis“ modelio langas
        private const val HISTORY = 64 // ~5 s
        private const val MIN_HISTORY = 12
        private const val DEFAULT_NOISE = 150.0
        private const val SPEECH_OVER_NOISE = 2.0
        private const val MIN_SPEECH_RMS = 180.0
    }
}
