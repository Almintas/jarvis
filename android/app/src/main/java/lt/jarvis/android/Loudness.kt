package lt.jarvis.android

import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Garsumo suvienodinimas – tas pats, kaip kompiuteryje (jarvis/voice/assistant.py: level, tame_bursts).
 * Gemini trumpas frazes („Minutėlę.“) dažnai įgarsina daug garsiau nei ilgus sakinius, o pirmą skiemenį
 * kartais ištaria su šūksniu. Kiekvienas įrašas suvedamas į tą patį vidutinį kalbos garsumą (RMS),
 * šūktelėti skiemenys patylinami, o frazės, kol Jarvis galvoja, skamba tyliau už atsakymą.
 */
object Loudness {
    const val TARGET_RMS = 0.08f // ~-22 dBFS: įprastas kalbos garsumas
    const val THINKING_GAIN = 0.5f // „Minutėlę.“, „Dar ieškau“ – tyliau už atsakymą
    const val MAX_BOOST = 2.0f // tylaus įrašo per daug nestipriname (kad neiškiltų triukšmas)
    private const val SILENCE = 0.01f // tylos pradžioje ir pabaigoje neskaičiuojame
    private const val BURST_MS = 60 // tiek trunka šūktelėtas skiemuo
    private const val BURST_CAP = 1.3 // garsiausia vieta ne daugiau kaip 1,3 karto garsesnė už įprastą lygį
    private const val PEAK = 0.95f

    fun gain(thinking: Boolean) = if (thinking) THINKING_GAIN else 1f

    /** Kiek kartų pagarsinti (patylinti), kad kalbos dalies RMS būtų TARGET_RMS × gain. */
    fun factor(samples: ShortArray, gain: Float = 1f): Float {
        var sum = 0.0
        var n = 0
        for (s in samples) {
            val x = s / 32768f
            if (x > SILENCE || x < -SILENCE) {
                sum += x.toDouble() * x
                n++
            }
        }
        if (n == 0) return 1f
        val rms = sqrt(sum / n).toFloat()
        return if (rms > 0f) min(MAX_BOOST, TARGET_RMS * gain / rms) else 1f
    }

    /** Suvienodina garsumą: kalbos RMS -> TARGET_RMS × gain, be perkrovos (smailės ≤ 0,95). */
    fun level(pcm: Pcm, gain: Float = 1f): Pcm {
        if (pcm.samples.isEmpty()) return pcm
        val x = FloatArray(pcm.samples.size) { pcm.samples[it] / 32768f }
        if (x.none { it > SILENCE || it < -SILENCE }) return pcm
        val tamed = tameBursts(x, max(1, pcm.rate * BURST_MS / 1000))
        var f = factor(ShortArray(tamed.size) { toShort(tamed[it]) }, gain)
        var peak = 0f
        for (v in tamed) peak = max(peak, kotlin.math.abs(v))
        if (peak * f > PEAK) f *= PEAK / (peak * f)
        return Pcm(ShortArray(tamed.size) { toShort(tamed[it] * f) }, pcm.rate)
    }

    /**
     * Švelnus kompresorius: kur trumpas langas garsesnis nei BURST_CAP × įprastas (mediana) kalbos lygis,
     * ten tas langas patylinamas iki šios ribos. Ramios kalbos nekeičia.
     */
    fun tameBursts(x: FloatArray, window: Int): FloatArray {
        if (x.size < window * 3) return x
        val power = movAvg(DoubleArray(x.size) { x[it].toDouble() * x[it] }, window)
        val env = DoubleArray(x.size) { sqrt(max(0.0, power[it])) }
        val speech = env.filter { it > 0.02 }.sorted()
        if (speech.isEmpty()) return x
        val median = if (speech.size % 2 == 1) speech[speech.size / 2]
        else (speech[speech.size / 2 - 1] + speech[speech.size / 2]) / 2
        val cap = median * BURST_CAP
        val gain = DoubleArray(x.size) { min(1.0, cap / max(env[it], 1e-9)) }
        if (gain.min() >= 0.999) return x
        val smooth = movAvg(gain, window) // be spragtelėjimų
        return FloatArray(x.size) { (x[it] * smooth[it]).toFloat() }
    }

    /** Centruotas slenkantis vidurkis (kaip numpy convolve mode="same"). */
    private fun movAvg(x: DoubleArray, w: Int): DoubleArray {
        val c = DoubleArray(x.size + 1)
        for (i in x.indices) c[i + 1] = c[i] + x[i]
        val half = (w - 1) / 2
        return DoubleArray(x.size) {
            val lo = (it - (w - 1 - half)).coerceIn(0, x.size)
            val hi = (it + half + 1).coerceIn(0, x.size)
            (c[hi] - c[lo]) / w
        }
    }

    private fun toShort(v: Float): Short = (v * 32768f).toInt().coerceIn(-32768, 32767).toShort()
}
