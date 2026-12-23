package lt.jarvis.android

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.max
import kotlin.math.sqrt

/**
 * Po „Hey Jarvis“ renka komandos garsą, kol žmogus nutyla.
 * Kalba atpažįstama pagal garsumą (RMS), lyginant su aplinkos triukšmu prieš pažadinimą.
 */
class CommandRecorder(noiseFloor: Double, private val noSpeechChunks: Int = NO_SPEECH_CHUNKS) {
    private val pcm = ByteArrayOutputStream()
    // Kaip kompiuteryje (audio.SPEECH_RATIO): su 3,0 tyliai kalbant ar per atstumą komanda kartais nepradėdavo
    private val speechLevel = max(noiseFloor * SPEECH_RATIO, MIN_SPEECH_RMS)
    private var chunks = 0
    private var speechChunks = 0
    private var silentAfterSpeech = 0

    enum class Result { CONTINUE, DONE, NOTHING_HEARD }

    fun add(chunk: ShortArray): Result {
        val bb = ByteBuffer.allocate(chunk.size * 2).order(ByteOrder.LITTLE_ENDIAN)
        chunk.forEach { bb.putShort(it) }
        pcm.write(bb.array())
        chunks++

        val loud = rms(chunk) > speechLevel
        if (loud) {
            speechChunks++
            silentAfterSpeech = 0
        } else if (speechChunks > 0) {
            silentAfterSpeech++
        }
        return when {
            speechChunks >= MIN_SPEECH_CHUNKS && silentAfterSpeech >= END_SILENCE_CHUNKS -> Result.DONE
            chunks >= MAX_CHUNKS -> if (speechChunks >= MIN_SPEECH_CHUNKS) Result.DONE else Result.NOTHING_HEARD
            speechChunks == 0 && chunks >= noSpeechChunks -> Result.NOTHING_HEARD
            else -> Result.CONTINUE
        }
    }

    fun wav(): ByteArray = Wav.encode(pcm.toByteArray(), WakeWordDetector.SAMPLE_RATE)

    companion object {
        // Vienas gabalas = 80 ms
        private const val END_SILENCE_CHUNKS = 11 // ~0,9 s tylos pabaigia komandą
        const val NO_SPEECH_CHUNKS = 50 // 4 s nieko nepasakius – atšaukiama
        private const val MAX_CHUNKS = 125 // ilgiausia komanda 10 s
        private const val MIN_SPEECH_CHUNKS = 3
        private const val MIN_SPEECH_RMS = 450.0 // buvo 600: per atstumą komanda kartais nepradėdavo
        const val SPEECH_RATIO = 2.5

        fun rms(chunk: ShortArray): Double {
            var sum = 0.0
            for (s in chunk) sum += s.toDouble() * s
            return sqrt(sum / chunk.size)
        }
    }
}

object Wav {
    /** 16-bit mono PCM → WAV failas (tokio formato laukia serverio POST /voice). */
    fun encode(pcm: ByteArray, sampleRate: Int): ByteArray {
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("RIFF".toByteArray()); putInt(36 + pcm.size); put("WAVE".toByteArray())
            put("fmt ".toByteArray()); putInt(16); putShort(1); putShort(1)
            putInt(sampleRate); putInt(sampleRate * 2); putShort(2); putShort(16)
            put("data".toByteArray()); putInt(pcm.size)
        }
        return header.array() + pcm
    }
}
