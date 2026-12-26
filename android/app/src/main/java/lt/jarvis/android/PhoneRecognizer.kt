package lt.jarvis.android

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Komandos atpažinimas pačiame telefone (Android SpeechRecognizer, lietuvių kalba),
 * kai kompiuterio Whisper nepasiekiamas. Kviečiamas iš fono gijos ir laukia rezultato.
 */
class PhoneRecognizer(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())

    sealed class Result {
        data class Text(val text: String) : Result()
        data object NothingHeard : Result()
        /** @param transient trumpas sutrikimas: verta bandyti dar kartą su nauju atpažinimu. */
        data class Error(val message: String, val transient: Boolean = false) : Result()
    }

    val isAvailable: Boolean
        get() = SpeechRecognizer.isRecognitionAvailable(context)

    fun recognizeBlocking(): Result {
        if (!isAvailable) {
            return Result.Error("Telefone nėra kalbos atpažinimo (įdiekite ar įjunkite Google programą)")
        }
        val done = CountDownLatch(1)
        var result: Result = Result.NothingHeard
        var recognizer: SpeechRecognizer? = null

        main.post {
            try {
                val r = SpeechRecognizer.createSpeechRecognizer(context)
                recognizer = r
                r.setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() {}
                    override fun onPartialResults(partialResults: Bundle?) {}
                    override fun onEvent(eventType: Int, params: Bundle?) {}

                    override fun onResults(results: Bundle?) {
                        val text = results
                            ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                            ?.firstOrNull()
                            ?.trim()
                            .orEmpty()
                        result = if (text.isEmpty()) Result.NothingHeard else Result.Text(text)
                        done.countDown()
                    }

                    override fun onError(error: Int) {
                        result = when (error) {
                            SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> Result.NothingHeard
                            SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT ->
                                Result.Error("Kalbos atpažinimui reikia interneto")
                            SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> Result.Error("Nėra mikrofono leidimo")
                            else -> Result.Error(
                                if (isTransient(error)) "Telefono kalbos atpažinimas neatsako ($error). Pabandykite dar kartą"
                                else "Kalbos atpažinimo klaida ($error)",
                                isTransient(error),
                            )
                        }
                        done.countDown()
                    }
                })
                val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "lt-LT")
                    .putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, "lt-LT")
                    .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                    .putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
                    // Dažni žodžiai, kuriuos atpažinimas iškraipydavo (kaip kompiuterio Whisper užuominos);
                    // Android 13+ juos pirmenybiškai renkasi, senesni šį nustatymą tiesiog ignoruoja
                    .putStringArrayListExtra(RecognizerIntent.EXTRA_BIASING_STRINGS, ArrayList(HOTWORDS))
                r.startListening(intent)
            } catch (e: Exception) {
                Log.e(TAG, "startListening", e)
                result = Result.Error("Kalbos atpažinimas neprasidėjo: ${e.message}")
                done.countDown()
            }
        }

        if (!done.await(30, TimeUnit.SECONDS)) result = Result.NothingHeard
        main.post { recognizer?.destroy() }
        return result
    }

    companion object {
        private const val TAG = "JarvisStt"

        /**
         * Klaidos, kurios praeina sukūrus naują atpažinimą: nutrūko ryšys su atpažinimo paslauga (11),
         * ji dar užimta (8), per daug užklausų (10), paslaugos ar garso sutrikimas (3, 4, 5).
         */
        internal fun isTransient(error: Int) = when (error) {
            SpeechRecognizer.ERROR_SERVER_DISCONNECTED, SpeechRecognizer.ERROR_RECOGNIZER_BUSY,
            SpeechRecognizer.ERROR_TOO_MANY_REQUESTS, SpeechRecognizer.ERROR_SERVER,
            SpeechRecognizer.ERROR_CLIENT, SpeechRecognizer.ERROR_AUDIO -> true
            else -> false
        }

        private val HOTWORDS = listOf(
            "paleisk", "įjunk", "uždaryk", "išjunk", "atidaryk", "sustabdyk", "Raid", "Siurbikas", "siurblį", "bazę",
            "YouTube", "vaizdo įrašą", "televizorių", "garsiau", "tyliau", "pauzė", "paskyrą",
        )
    }
}
