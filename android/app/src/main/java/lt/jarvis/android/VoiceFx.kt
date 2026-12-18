package lt.jarvis.android

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.pow
import kotlin.math.sin

/** 16-bit mono garsas. */
class Pcm(val samples: ShortArray, val rate: Int)

/**
 * „Jarvio“ stiliaus efektas telefono balsui – tas pats, kaip kompiuteryje (jarvis/voice/fx.py):
 * nupjauti žemi ūžesiai, paryškintas aiškumas, lengvas „plaukiojantis“ dvigubinimas ir trumpas
 * išsklaidytas aidas. Skamba kaip švarus AI asistentas, o ne metalinis šalmas.
 */
object VoiceFx {
    const val TAIL_S = 0.35
    private const val LOW_CUT_HZ = 90.0
    private const val AIR_HZ = 3500.0
    private const val AIR_GAIN = 0.22f
    private const val DOUBLE_MS = 9.0
    private const val DOUBLE_DEPTH_MS = 0.5
    private const val DOUBLE_LFO_HZ = 0.35
    private const val DOUBLE_GAIN = 0.2f
    private const val REVERB_RT_S = 0.4
    private val COMBS_MS = doubleArrayOf(29.7, 37.1, 41.1, 43.7)
    private val ALLPASS = listOf(5.0 to 0.5f, 1.7 to 0.5f)
    private const val WET = 0.14f
    private const val DRY = 0.9f
    private const val PEAK = 0.89f

    fun apply(pcm: Pcm): Pcm {
        val n = pcm.samples.size
        if (n == 0) return pcm
        val rate = pcm.rate
        val len = n + (rate * TAIL_S).toInt()
        val src = FloatArray(len)
        for (i in 0 until n) src[i] = pcm.samples[i] / 32768f
        val y = effect(src, rate)
        var peak = 0f
        for (v in y) peak = maxOf(peak, abs(v))
        val gain = if (peak > PEAK) PEAK / peak else 1f
        return Pcm(ShortArray(len) { (y[it] * gain * 32767f).toInt().coerceIn(-32768, 32767).toShort() }, rate)
    }

    /** Efektas be garsumo ribojimo. [offset] – kelintas mėginys tai yra visame įraše (srautu LFO nešokinėja). */
    internal fun effect(input: FloatArray, rate: Int, offset: Int = 0): FloatArray {
        val len = input.size
        val src = input.copyOf()
        val low = movAvg(src, (rate / LOW_CUT_HZ).toInt())
        for (i in 0 until len) src[i] -= low[i]
        val smooth = movAvg(src, (rate / AIR_HZ).toInt())
        val x = FloatArray(len) { src[it] + AIR_GAIN * (src[it] - smooth[it]) }
        val voice = FloatArray(len)
        for (i in 0 until len) {
            val lag = rate * (DOUBLE_MS + DOUBLE_DEPTH_MS * sin(2 * PI * DOUBLE_LFO_HZ * (i + offset) / rate)) / 1000
            val pos = i - lag
            val j = floor(pos).toInt()
            val f = (pos - j).toFloat()
            val a = if (j in 0 until len) x[j] else 0f
            val b = if (j + 1 in 0 until len) x[j + 1] else 0f
            voice[i] = x[i] + DOUBLE_GAIN * (a + f * (b - a))
        }
        val wet = reverb(voice, rate)
        return FloatArray(len) { DRY * voice[it] + WET * wet[it] }
    }

    /**
     * Tas pats efektas srautui (kaip kompiuteryje fx.LiveFx): garsas ateina gabalais ir groja, kol dar ateina
     * likęs. Kiekvieną kartą efektas perskaičiuojamas paskutiniam langui (HISTORY_S prieš negrotą dalį) – aidas
     * per tiek nuslopsta, todėl rezultatas praktiškai toks pat kaip viso įrašo. Paskutinės MARGIN_S negrojamos,
     * kol neateis tolesnis garsas. Garsumas ribojamas apkarpant (visas įrašas dar nežinomas).
     */
    class Live(private val rate: Int) {
        private var buf = FloatArray(rate * 4)
        private var size = 0
        private var done = 0

        /** Naujas gabalas -> paruoštas groti garsas (gali būti tuščias). */
        fun feed(samples: ShortArray): ShortArray {
            append(samples.size) { samples[it] / 32768f }
            val end = size - (rate * MARGIN_S).toInt()
            if (end - done < rate * STEP_S) return ShortArray(0)
            return emit(end)
        }

        /** Srautas baigėsi: likusi dalis su aido uodega. */
        fun finish(): ShortArray {
            append((rate * TAIL_S).toInt()) { 0f }
            return emit(size)
        }

        private inline fun append(n: Int, value: (Int) -> Float) {
            if (size + n > buf.size) buf = buf.copyOf(maxOf(buf.size * 2, size + n))
            for (i in 0 until n) buf[size + i] = value(i)
            size += n
        }

        private fun emit(end: Int): ShortArray {
            if (end <= done) return ShortArray(0)
            val start = maxOf(0, done - (rate * HISTORY_S).toInt())
            // skaičiuojama su visu jau gautu garsu (ir po `end`), kad filtrai matytų, kas toliau
            val y = effect(buf.copyOfRange(start, size), rate, start)
            val out = ShortArray(end - done) {
                (y[done - start + it] * 32767f).coerceIn(-32768f * PEAK, 32767f * PEAK).toInt().toShort()
            }
            done = end
            return out
        }

        private companion object {
            const val HISTORY_S = 1.0
            const val MARGIN_S = 0.02
            const val STEP_S = 0.1
        }
    }

    /** Centruotas slenkantis vidurkis (paprastas žemų dažnių filtras). */
    private fun movAvg(x: FloatArray, size: Int): FloatArray {
        val w = maxOf(1, size)
        if (w == 1) return x.copyOf()
        val c = DoubleArray(x.size + 1)
        for (i in x.indices) c[i + 1] = c[i] + x[i]
        val half = w / 2
        return FloatArray(x.size) {
            val lo = (it - half).coerceIn(0, x.size)
            val hi = (it - half + w).coerceIn(0, x.size)
            ((c[hi] - c[lo]) / w).toFloat()
        }
    }

    private fun reverb(x: FloatArray, rate: Int): FloatArray {
        var wet = FloatArray(x.size)
        for (ms in COMBS_MS) {
            val d = (rate * ms / 1000).toInt()
            val g = 10.0.pow(-3 * (ms / 1000) / REVERB_RT_S).toFloat()
            val comb = delayed(x, d)
            for (i in d until comb.size) comb[i] += g * comb[i - d]
            for (i in wet.indices) wet[i] += comb[i] / COMBS_MS.size
        }
        for ((ms, g) in ALLPASS) {
            val d = (rate * ms / 1000).toInt()
            val del = delayed(wet, d)
            val out = FloatArray(wet.size) { -g * wet[it] + del[it] }
            for (i in d until out.size) out[i] += g * out[i - d]
            wet = out
        }
        return movAvg(wet, 3)
    }

    private fun delayed(x: FloatArray, d: Int): FloatArray {
        val out = FloatArray(x.size)
        if (d > 0 && d < x.size) System.arraycopy(x, 0, out, d, x.size - d)
        return out
    }

    /** WAV (PCM 16-bit mono) -> mėginiai; null, jei formatas kitoks. */
    fun readWav(data: ByteArray): Pcm? {
        if (data.size < 12 || String(data, 0, 4, Charsets.US_ASCII) != "RIFF" ||
            String(data, 8, 4, Charsets.US_ASCII) != "WAVE"
        ) return null
        val b = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        var pos = 12
        var rate = 0
        var ok = false
        while (pos + 8 <= data.size) {
            val id = String(data, pos, 4, Charsets.US_ASCII)
            val size = b.getInt(pos + 4)
            val body = pos + 8
            if (id == "fmt " && body + 16 <= data.size) {
                val format = b.getShort(body).toInt()
                val channels = b.getShort(body + 2).toInt()
                rate = b.getInt(body + 4)
                val bits = b.getShort(body + 14).toInt()
                ok = format == 1 && channels == 1 && bits == 16 && rate > 0
            } else if (id == "data") {
                if (!ok) return null
                // kai kurie varikliai rašo dydį 0 ar per didelį (srautu) – imame likusį failą
                val end = if (size <= 0 || body + size > data.size) data.size else body + size
                val samples = ShortArray((end - body) / 2) { b.getShort(body + it * 2) }
                return Pcm(samples, rate)
            }
            if (size < 0) return null
            pos = body + size + (size and 1)
        }
        return null
    }

    fun writeWav(pcm: Pcm): ByteArray {
        val dataSize = pcm.samples.size * 2
        val b = ByteBuffer.allocate(44 + dataSize).order(ByteOrder.LITTLE_ENDIAN)
        b.put("RIFF".toByteArray(Charsets.US_ASCII)).putInt(36 + dataSize).put("WAVE".toByteArray(Charsets.US_ASCII))
        b.put("fmt ".toByteArray(Charsets.US_ASCII)).putInt(16).putShort(1).putShort(1)
            .putInt(pcm.rate).putInt(pcm.rate * 2).putShort(2).putShort(16)
        b.put("data".toByteArray(Charsets.US_ASCII)).putInt(dataSize)
        for (s in pcm.samples) b.putShort(s)
        return b.array()
    }
}
