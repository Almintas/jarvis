package lt.jarvis.android

import android.content.Context
import android.media.AudioAttributes
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Telefono balsas (Android TextToSpeech), kai kompiuterio Leono balsas nepasiekiamas.
 * Lietuviškai kalba Google balsų variklis (Speech Services by Google), jei jame įdiegtas lietuvių balsas.
 */
class PhoneSpeech(context: Context) {
    private val ready = CountDownLatch(1)
    @Volatile private var ok = false
    private val tts: TextToSpeech = TextToSpeech(context.applicationContext) { status ->
        ok = status == TextToSpeech.SUCCESS
        ready.countDown()
    }

    /** Pasako tekstą ir laukia, kol baigs. Grąžina false, jei balsas neveikia. */
    fun speakBlocking(text: String, locale: Locale = Locale("lt", "LT")): Boolean {
        if (!ready.await(5, TimeUnit.SECONDS) || !ok) return false
        val lang = tts.setLanguage(locale)
        if (lang == TextToSpeech.LANG_MISSING_DATA || lang == TextToSpeech.LANG_NOT_SUPPORTED) {
            Log.w(TAG, "Balso kalbai $locale nėra ($lang), kalbama numatytuoju")
        }
        tts.setSpeechRate(0.95f)
        tts.setPitch(0.9f)
        tts.setAudioAttributes(
            AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ASSISTANT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build(),
        )
        val done = CountDownLatch(1)
        val id = UUID.randomUUID().toString()
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {}
            override fun onDone(utteranceId: String?) { if (utteranceId == id) done.countDown() }
            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) { if (utteranceId == id) done.countDown() }
            override fun onError(utteranceId: String?, errorCode: Int) { if (utteranceId == id) done.countDown() }
        })
        if (tts.speak(text, TextToSpeech.QUEUE_FLUSH, Bundle(), id) != TextToSpeech.SUCCESS) return false
        done.await(2, TimeUnit.MINUTES)
        return true
    }

    fun close() {
        runCatching { tts.stop() }
        runCatching { tts.shutdown() }
    }

    companion object {
        private const val TAG = "JarvisTts"
    }
}
