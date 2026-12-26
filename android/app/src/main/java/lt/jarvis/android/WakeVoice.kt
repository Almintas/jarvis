package lt.jarvis.android

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Base64
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Savininko „Hey Jarvis“ pavyzdžiai: garsas lyginamas su tuo, kaip vardą taria pats žmogus.
 *
 * „Hey Jarvis“ modelis išmokytas angliškai, todėl lietuviškai ištartam vardui dažnai duoda tik 0,2–0,3.
 * Panašumas į pavyzdžius (kosinusas tarp ~0,8 s garso požymių) tai ištaiso, bet vien jo neužtenka:
 * modelis irgi turi bent silpnai išgirsti vardą ([MIN_SCORE]), kitaip pažadintų panašūs žodžiai.
 *
 * @param threshold panašumas, nuo kurio garsas laikomas savininko „Hey Jarvis“.
 */
class WakeVoice(private val templates: List<FloatArray>, val threshold: Float) {
    private val recent = ArrayDeque<FloatArray>()
    private val held = ArrayDeque<Float>()
    private var last = 0f

    fun reset() {
        recent.clear()
        held.clear()
        last = 0f
    }

    /** @param score „Hey Jarvis“ modelio tikimybė. @return true – tai savininko „Hey Jarvis“. */
    fun feed(embedding: FloatArray, score: Float): Boolean {
        recent.addLast(embedding)
        while (recent.size > STEPS) recent.removeFirst()
        if (recent.size < STEPS) return false
        val now = similarity(window(recent.toList()), templates)
        held.addLast(min(now, last)) // du gabalai iš eilės, kad nesuveiktų vienas šuolis
        last = now
        // Modelio tikimybė pakyla keliais gabalais vėliau, nei garsas labiausiai panašus į pavyzdį
        while (held.size > HOLD) held.removeFirst()
        return score >= MIN_SCORE && held.max() >= threshold
    }

    /** Nustatymams: slenkstis ir pavyzdžiai viena eilute (tik požymiai, garsas nesaugomas). */
    fun encode(): String {
        val bytes = ByteBuffer.allocate(4 + templates.size * SIZE * 4).order(ByteOrder.LITTLE_ENDIAN)
        bytes.putFloat(threshold)
        templates.forEach { t -> t.forEach { bytes.putFloat(it) } }
        return Base64.getEncoder().encodeToString(bytes.array())
    }

    companion object {
        /** Kiek 80 ms gabalų požymių sudaro vieną pavyzdį. */
        const val STEPS = 10
        const val MIN_THRESHOLD = 0.55f
        const val MIN_SCORE = 0.1f
        private const val HOLD = 9
        private const val EMBED_DIM = 96
        private const val SIZE = STEPS * EMBED_DIM

        fun decode(text: String): WakeVoice? {
            if (text.isBlank()) return null
            val raw = runCatching { Base64.getDecoder().decode(text) }.getOrNull() ?: return null
            if (raw.size <= 4 || (raw.size - 4) % (SIZE * 4) != 0) return null
            val bytes = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN)
            val threshold = bytes.getFloat()
            return WakeVoice(List((raw.size - 4) / (SIZE * 4)) { FloatArray(SIZE) { bytes.getFloat() } }, threshold)
        }

        /** [STEPS] požymių iš eilės → vienetinio ilgio vektorius be to, kas bendra visai kalbai ([SPEECH_MEAN]). */
        fun window(embeddings: List<FloatArray>): FloatArray {
            val out = FloatArray(SIZE)
            embeddings.forEachIndexed { i, e -> for (j in 0 until EMBED_DIM) out[i * EMBED_DIM + j] = e[j] - SPEECH_MEAN[j] }
            var sum = 0.0
            for (x in out) sum += x.toDouble() * x
            val norm = max(sqrt(sum), 1e-6).toFloat()
            for (i in out.indices) out[i] /= norm
            return out
        }

        fun similarity(window: FloatArray, templates: List<FloatArray>): Float {
            var best = -1f
            for (t in templates) {
                var dot = 0f
                for (i in window.indices) dot += window[i] * t[i]
                best = max(best, dot)
            }
            return best
        }

        /** Vidutiniai lietuviškos kalbos požymiai (embedding_model.onnx, ~1 val. dirbtinių balsų). */
        private val SPEECH_MEAN = floatArrayOf(
            -10.2f, 19.6f, 3.5f, 2.2f, 4.4f, 23.1f, 10.6f, -5.8f, 8.5f, 13.3f, -16.5f, -3.5f,
            12.4f, -3.5f, -4.8f, 5.8f, 2.3f, -3.8f, 6.5f, -14.6f, 2.5f, 20.0f, -13.3f, 0.1f,
            -3.1f, 6.7f, -19.6f, 7.2f, 11.1f, 0.6f, -18.1f, 9.5f, -22.6f, -0.9f, -6.0f, 4.7f,
            27.2f, 21.8f, 1.4f, 25.1f, -6.2f, 3.6f, 42.6f, -20.0f, -9.1f, -6.9f, -18.4f, 4.5f,
            16.1f, -0.7f, -12.0f, 10.3f, 11.5f, -4.3f, -11.8f, -15.0f, -8.6f, 25.2f, -16.7f, -2.6f,
            4.0f, 6.5f, 3.8f, -9.4f, 21.4f, 14.3f, 1.5f, -11.4f, -5.5f, -5.5f, -0.9f, 15.6f,
            5.0f, -10.9f, 19.0f, 0.9f, -4.3f, -5.3f, -19.2f, -28.0f, 4.4f, 14.0f, 16.8f, -5.8f,
            13.4f, 5.3f, 5.0f, -5.0f, 0.0f, 24.8f, 2.9f, 13.1f, 21.5f, -22.8f, 6.0f, 15.2f,
        )
    }
}

/**
 * Ar žmogus kartoja tą patį: „beveik“ išgirstas bandymas įsimenamas ir kitas garsas lyginamas su juo.
 * Du kartus pasakytas „Hey Jarvis“ skamba panašiai, o du atsitiktiniai pokalbio žodžiai – ne.
 */
class WakeRepeat {
    private val recent = ArrayDeque<FloatArray>()
    private val windows = ArrayDeque<FloatArray>()
    private var peak = 0f
    private var peakWindows = emptyList<FloatArray>()
    private var previous: WakeVoice? = null

    fun reset() {
        recent.clear()
        windows.clear()
        peak = 0f
        previous = null
    }

    /** @return true – garsas panašus į ankstesnį „beveik“ išgirstą bandymą. */
    fun feed(embedding: FloatArray, score: Float): Boolean {
        val same = previous?.feed(embedding, score) == true
        recent.addLast(embedding)
        while (recent.size > WakeVoice.STEPS) recent.removeFirst()
        if (recent.size == WakeVoice.STEPS) {
            windows.addLast(WakeVoice.window(recent.toList()))
            // Tikimybė didžiausia kiek vėliau, nei baigiasi vardas, todėl įsimenami ir ankstesni gabalai
            while (windows.size > KEPT) windows.removeFirst()
        }
        if (score >= WakeGate.ATTEMPT_END) {
            if (score > peak) {
                peak = score
                peakWindows = windows.toList()
            }
        } else {
            if (peak >= WakeGate.NEAR_MISS_MIN && peakWindows.isNotEmpty()) {
                previous = WakeVoice(peakWindows, WakeVoice.MIN_THRESHOLD)
            }
            peak = 0f
        }
        return same
    }

    private companion object {
        const val KEPT = 9
    }
}
