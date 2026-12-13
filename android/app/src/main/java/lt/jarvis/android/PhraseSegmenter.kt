package lt.jarvis.android

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max

/**
 * Režimas „Jarvis“: nuolat klausosi ir išskiria atskiras frazes (kalba iki tylos).
 * Telefone tik matuojamas garsumas (beveik nenaudoja baterijos), o ar frazė prasideda „Jarvis“,
 * nusprendžia kompiuterio Whisper (POST /hear). Tyla ir triukšmas niekur nesiunčiami.
 */
class PhraseSegmenter {
    private val preroll = ArrayDeque<ShortArray>()
    private val frames = ArrayList<ShortArray>()
    private var speech = 0
    private var quiet = 0

    /** Aplinkos triukšmo lygis (RMS); naudojamas ir komandos įrašymui. */
    var noise = 300.0
        private set

    private val threshold get() = max(MIN_LEVEL, noise * RATIO)

    fun reset() {
        frames.clear()
        speech = 0
        quiet = 0
    }

    /** @return visa frazė (16-bit PCM), kai ji baigiasi; kitaip null. */
    fun feed(chunk: ShortArray): ShortArray? {
        val level = CommandRecorder.rms(chunk)
        val loud = level >= threshold
        if (frames.isEmpty()) {
            if (!loud) {
                noise = noise * 0.95 + level * 0.05
                preroll.addLast(chunk.copyOf())
                while (preroll.size > PREROLL_CHUNKS) preroll.removeFirst()
                return null
            }
            frames.addAll(preroll) // kad nenukirstų pirmo „Jar-“ skiemens
            preroll.clear()
        }
        frames.add(chunk.copyOf())
        if (loud) {
            speech++
            quiet = 0
        } else {
            quiet++
        }
        if (quiet >= END_SILENCE_CHUNKS || frames.size >= MAX_CHUNKS) {
            val enough = speech >= MIN_SPEECH_CHUNKS
            val out = if (enough) concat(frames) else null
            reset()
            return out
        }
        return null
    }

    companion object {
        // Vienas gabalas = 80 ms
        private const val PREROLL_CHUNKS = 4 // 0,32 s prieš kalbą
        private const val END_SILENCE_CHUNKS = 9 // ~0,7 s tylos baigia frazę
        private const val MAX_CHUNKS = 100 // ilgiausia frazė 8 s
        private const val MIN_SPEECH_CHUNKS = 3 // trumpesni garsai (trinktelėjimai) ignoruojami
        private const val RATIO = 3.0
        private const val MIN_LEVEL = 500.0

        fun concat(chunks: List<ShortArray>): ShortArray {
            val out = ShortArray(chunks.sumOf { it.size })
            var off = 0
            for (c in chunks) {
                System.arraycopy(c, 0, out, off, c.size)
                off += c.size
            }
            return out
        }

        fun wav(pcm: ShortArray): ByteArray {
            val bb = ByteBuffer.allocate(pcm.size * 2).order(ByteOrder.LITTLE_ENDIAN)
            pcm.forEach { bb.putShort(it) }
            return Wav.encode(bb.array(), WakeWordDetector.SAMPLE_RATE)
        }
    }
}
