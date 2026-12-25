package lt.jarvis.android

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import java.io.Closeable
import java.nio.FloatBuffer

/**
 * „Hey Jarvis“ atpažinimas telefone su openWakeWord modeliais (ONNX), be interneto.
 *
 * Tas pats srautinis algoritmas kaip openwakeword/utils.py AudioFeatures:
 *  1. Kas 80 ms (1280 garso pavyzdžių, 16 kHz) melspectrogram.onnx gauna tuos 1280 + 480 ankstesnių
 *     pavyzdžių ir grąžina 8 mel kadrus (32 juostos); jie transformuojami x / 10 + 2.
 *  2. embedding_model.onnx iš paskutinių 76 mel kadrų padaro 96 skaičių vektorių.
 *  3. hey_jarvis_v0.1.onnx iš paskutinių 16 vektorių (~1,3 s) grąžina tikimybę 0..1.
 */
class WakeWordDetector(context: Context) : Closeable {
    private val env = OrtEnvironment.getEnvironment()
    private val mel: OrtSession
    private val embedding: OrtSession
    private val wakeWord: OrtSession

    private val tail = FloatArray(MEL_CONTEXT)
    private val input = FloatArray(MEL_CONTEXT + CHUNK)
    private val melFrames = ArrayDeque<FloatArray>()
    private val features = ArrayDeque<FloatArray>()
    private var predictions = 0

    /** Paskutinio gabalo garso požymiai (96 skaičiai), palyginimui su savininko pavyzdžiais (WakeVoice). */
    var lastEmbedding = FloatArray(EMBED_DIM)
        private set

    init {
        val opts = OrtSession.SessionOptions().apply {
            setIntraOpNumThreads(1)
            setInterOpNumThreads(1)
            setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
        }
        fun load(name: String) = env.createSession(context.assets.open(name).use { it.readBytes() }, opts)
        mel = load("melspectrogram.onnx")
        embedding = load("embedding_model.onnx")
        wakeWord = load("hey_jarvis_v0.1.onnx")
        reset()
    }

    /** Išvalo atmintį (po suveikimo, kad tas pats „Hey Jarvis“ nesuveiktų antrą kartą). */
    fun reset() {
        tail.fill(0f)
        melFrames.clear()
        repeat(EMBED_WINDOW) { melFrames.addLast(FloatArray(MEL_BINS) { 1f }) }
        features.clear()
        predictions = 0
    }

    /** @param chunk lygiai 1280 pavyzdžių (16 kHz, 16-bit). @return tikimybė 0..1. */
    fun process(chunk: ShortArray): Float {
        require(chunk.size == CHUNK)
        System.arraycopy(tail, 0, input, 0, MEL_CONTEXT)
        for (i in 0 until CHUNK) input[MEL_CONTEXT + i] = chunk[i].toFloat()
        System.arraycopy(input, CHUNK, tail, 0, MEL_CONTEXT)

        // 1. Mel spektrograma
        OnnxTensor.createTensor(env, FloatBuffer.wrap(input), longArrayOf(1, input.size.toLong())).use { t ->
            mel.run(mapOf(mel.inputNames.first() to t)).use { out ->
                @Suppress("UNCHECKED_CAST")
                val frames = (out[0].value as Array<Array<Array<FloatArray>>>)[0][0]
                for (f in frames) {
                    melFrames.addLast(FloatArray(MEL_BINS) { f[it] / 10f + 2f })
                }
            }
        }
        while (melFrames.size > EMBED_WINDOW) melFrames.removeFirst()

        // 2. Garso požymiai (embedding)
        val melInput = FloatArray(EMBED_WINDOW * MEL_BINS)
        melFrames.forEachIndexed { i, f -> System.arraycopy(f, 0, melInput, i * MEL_BINS, MEL_BINS) }
        val shape = longArrayOf(1, EMBED_WINDOW.toLong(), MEL_BINS.toLong(), 1)
        OnnxTensor.createTensor(env, FloatBuffer.wrap(melInput), shape).use { t ->
            embedding.run(mapOf(embedding.inputNames.first() to t)).use { out ->
                @Suppress("UNCHECKED_CAST")
                val v = (out[0].value as Array<Array<Array<FloatArray>>>)[0][0][0]
                lastEmbedding = v.copyOf()
                features.addLast(lastEmbedding)
            }
        }
        while (features.size > FEATURE_WINDOW) features.removeFirst()
        if (features.size < FEATURE_WINDOW) return 0f

        // 3. „Hey Jarvis“ tikimybė
        val featInput = FloatArray(FEATURE_WINDOW * EMBED_DIM)
        features.forEachIndexed { i, f -> System.arraycopy(f, 0, featInput, i * EMBED_DIM, EMBED_DIM) }
        val score = OnnxTensor.createTensor(
            env, FloatBuffer.wrap(featInput), longArrayOf(1, FEATURE_WINDOW.toLong(), EMBED_DIM.toLong()),
        ).use { t ->
            wakeWord.run(mapOf(wakeWord.inputNames.first() to t)).use { out ->
                @Suppress("UNCHECKED_CAST")
                (out[0].value as Array<FloatArray>)[0][0]
            }
        }
        // Kaip openWakeWord: pirmi keli rezultatai po paleidimo nepatikimi
        return if (++predictions <= 5) 0f else score
    }

    override fun close() {
        mel.close()
        embedding.close()
        wakeWord.close()
    }

    companion object {
        const val SAMPLE_RATE = 16000
        const val CHUNK = 1280
        private const val MEL_CONTEXT = 480
        private const val MEL_BINS = 32
        private const val EMBED_WINDOW = 76
        private const val EMBED_DIM = 96
        private const val FEATURE_WINDOW = 16
    }
}
