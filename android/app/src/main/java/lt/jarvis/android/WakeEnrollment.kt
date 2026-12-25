package lt.jarvis.android

import kotlin.math.max
import kotlin.math.min

/**
 * „Hey Jarvis“ pavyzdžių rinkimas: [SAMPLES] kartus pasakomas vardas, tada bet koks sakinys.
 * Pagal sakinį parenkama riba, kad Jarvis nepabustų nuo įprastos to paties žmogaus kalbos.
 * Čia tik logika (be mikrofono), kad ją būtų galima patikrinti testais.
 */
class WakeEnrollment {
    enum class Step { QUIET, NAME, SENTENCE, DONE }

    var step = Step.QUIET
        private set
    val collected get() = samples.size

    /** Ką pasakyti žmogui, jei paskutinis bandymas netiko; tuščia – viskas gerai. */
    var problem = ""
        private set
    var result: WakeVoice? = null
        private set

    private val embeddings = ArrayList<FloatArray>()
    private val levels = ArrayList<Double>()
    private val samples = ArrayList<FloatArray>()
    private var speechLevel = MIN_SPEECH_RMS
    private var speechStart = -1
    private var lastLoud = -1
    private var mismatches = 0
    private var sentenceFrom = 0
    private var sentenceLoud = 0

    fun feed(embedding: FloatArray, rms: Double) {
        embeddings.add(embedding)
        levels.add(rms)
        when (step) {
            Step.QUIET -> if (levels.size >= QUIET_CHUNKS) {
                speechLevel = max(levels.sorted()[levels.size / 2] * SPEECH_OVER_NOISE, MIN_SPEECH_RMS)
                step = Step.NAME
            }
            Step.NAME -> name(rms)
            Step.SENTENCE -> sentence(rms)
            Step.DONE -> Unit
        }
    }

    private fun name(rms: Double) {
        val i = levels.lastIndex
        if (rms > speechLevel) {
            if (speechStart < 0) speechStart = i
            lastLoud = i
        }
        if (speechStart < 0 || i - lastLoud < END_SILENCE) return
        val from = speechStart
        val length = lastLoud - from + 1
        speechStart = -1
        problem = when {
            length < MIN_NAME -> "Per trumpai, pakartok."
            length > MAX_NAME -> "Per ilgai: sakyk tik „Hey Jarvis“."
            else -> add(from, lastLoud)
        }
    }

    /** @return kodėl pavyzdys netiko, arba tuščia. */
    private fun add(from: Int, to: Int): String {
        val loudest = (from..to).maxOf { levels[it] }
        val end = (to downTo from).first { levels[it] > loudest * TAIL }
        val sample = window(end)
        if (samples.isNotEmpty() && WakeVoice.similarity(sample, samples) < MIN_MATCH) {
            // Gal netikęs buvo pats pirmas pavyzdys: po kelių nesutapimų pradedama iš naujo
            if (++mismatches < MAX_MISMATCHES) return "Skambėjo kitaip nei anksčiau, pakartok."
            restart()
            return "Pavyzdžiai per skirtingi, pradėkime iš naujo."
        }
        mismatches = 0
        samples.add(sample)
        if (samples.size == SAMPLES) {
            step = Step.SENTENCE
            sentenceFrom = levels.size + WINDOW_AUDIO // kad į sakinį nepatektų ką tik pasakytas vardas
            sentenceLoud = 0
        }
        return ""
    }

    private fun sentence(rms: Double) {
        val i = levels.lastIndex
        if (i < sentenceFrom) return
        if (rms > speechLevel) {
            sentenceLoud++
            lastLoud = i
        }
        if (sentenceLoud < SENTENCE_LOUD || i - lastLoud < END_SILENCE && sentenceLoud < SENTENCE_MAX) return
        var other = -1f
        var before = -1f
        for (k in sentenceFrom..i) {
            val now = WakeVoice.similarity(window(k), samples)
            other = max(other, min(now, before))
            before = now
        }
        val threshold = max(WakeVoice.MIN_THRESHOLD, other + MARGIN)
        val own = samples.minOf { s -> WakeVoice.similarity(s, samples.filter { it !== s }) }
        if (threshold > own) {
            restart()
            problem = "Vardo nepavyko atskirti nuo kitos kalbos. Pabandykime iš naujo tylesnėje vietoje."
            return
        }
        problem = ""
        result = WakeVoice(samples.toList(), threshold)
        step = Step.DONE
    }

    private fun window(end: Int) = WakeVoice.window(embeddings.subList(end - WakeVoice.STEPS + 1, end + 1))

    private fun restart() {
        samples.clear()
        mismatches = 0
        speechStart = -1
        step = Step.NAME
    }

    companion object {
        const val SAMPLES = 4
        const val QUIET_CHUNKS = 25 // 2 s: aplinkos triukšmas; kartu modelis sukaupia garso istoriją
        const val END_SILENCE = 7 // ~0,6 s
        const val WINDOW_AUDIO = 20 // pavyzdžio langas kartu su požymių istorija ~1,6 s
        const val SENTENCE_LOUD = 20 // bent ~1,6 s kalbos
        private const val SENTENCE_MAX = 100
        private const val MIN_NAME = 4 // ~0,3 s
        private const val MAX_NAME = 22 // ~1,8 s
        private const val MAX_MISMATCHES = 3
        private const val MIN_SPEECH_RMS = 250.0
        private const val SPEECH_OVER_NOISE = 2.5
        private const val TAIL = 0.2 // vardo pabaiga: paskutinis gabalas, siekiantis penktadalį garsumo
        private const val MIN_MATCH = 0.5f
        private const val MARGIN = 0.08f
    }
}
