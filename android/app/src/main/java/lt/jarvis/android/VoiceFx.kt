package lt.jarvis.android

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs

/** 16-bit mono garsas. */
class Pcm(val samples: ShortArray, val rate: Int)

/**
 * „Jarvio“ stiliaus efektas telefono balsui (kai kompiuteris nepasiekiamas): tas pats, kaip kompiuteryje
 * (jarvis/voice/fx.py) – lengvas metalinis atspalvis ir trumpas kambario aidas.
 */
object VoiceFx {
    private val METAL = listOf(5.0 to 0.32f, 9.0 to 0.22f, 13.0 to 0.12f)
    private val ROOM = listOf(29.0 to 0.16f, 43.0 to 0.11f, 61.0 to 0.07f, 83.0 to 0.045f, 109.0 to 0.03f)
    private const val DRY = 0.78f
    private const val TAIL_S = 0.15
    private const val PEAK = 0.89f

    fun apply(pcm: Pcm): Pcm {
        val n = pcm.samples.size
        if (n == 0) return pcm
        val len = n + (pcm.rate * TAIL_S).toInt()
        val x = FloatArray(len)
        for (i in 0 until n) x[i] = pcm.samples[i] / 32768f
        val y = FloatArray(len)
        for (i in 0 until len) y[i] = DRY * x[i]
        for ((ms, g) in METAL) addDelayed(y, x, delay(ms, pcm.rate), g)
        val room = y.copyOf()
        for ((ms, g) in ROOM) addDelayed(room, y, delay(ms, pcm.rate), g)
        var peak = 0f
        for (v in room) peak = maxOf(peak, abs(v))
        val gain = if (peak > PEAK) PEAK / peak else 1f
        return Pcm(ShortArray(len) { (room[it] * gain * 32767f).toInt().coerceIn(-32768, 32767).toShort() }, pcm.rate)
    }

    private fun delay(ms: Double, rate: Int) = (rate * ms / 1000).toInt()

    private fun addDelayed(out: FloatArray, src: FloatArray, d: Int, g: Float) {
        if (d <= 0 || d >= src.size) return
        for (i in d until out.size) out[i] += g * src[i - d]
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
