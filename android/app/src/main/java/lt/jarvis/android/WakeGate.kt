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
 */
class WakeGate(private val patience: Int = PATIENCE) {
    private val levels = ArrayDeque<Double>()
    private var above = 0
    private var rejectedLogged = false

    /** Aplinkos triukšmo lygis (RMS), atnaujinamas, kai modelis tikras, kad „Hey Jarvis“ nėra. */
    var noise = 300.0
        private set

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
        if (score < 0.1f) noise = noise * 0.97 + rms * 0.03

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
        private const val SPEECH_OVER_NOISE = 2.0
        private const val MIN_SPEECH_RMS = 250.0
    }
}
