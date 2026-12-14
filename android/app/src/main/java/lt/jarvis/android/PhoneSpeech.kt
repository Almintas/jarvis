package lt.jarvis.android

import android.content.Context
import android.media.AudioAttributes
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import java.io.File
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Telefono balsas, kai kompiuterio balsas nepasiekiamas. Jei įvestas Gemini raktas – Gemini Jarvio balsas
 * (ramus britų liokajaus stilius, GeminiVoice), kitaip Android TextToSpeech.
 * Lietuviškai kalba Google balsų variklis (Speech Services by Google), jei jame įdiegtas lietuvių balsas.
 * Lietuviški atsakymai įrašomi į failą ir pagrojami su tuo pačiu „Jarvio“ efektu kaip kompiuteryje;
 * jei nepavyksta, kalbama tiesiog.
 */
class PhoneSpeech(context: Context) {
    private val app = context.applicationContext
    private val failed = ConcurrentHashMap.newKeySet<String>()
    private val ready = CountDownLatch(1)
    @Volatile private var ok = false
    private val tts: TextToSpeech = TextToSpeech(context.applicationContext) { status ->
        ok = status == TextToSpeech.SUCCESS
        ready.countDown()
    }

    /** Pasako tekstą ir laukia, kol baigs. Grąžina false, jei balsas neveikia. */
    fun speakBlocking(text: String, locale: Locale = Locale("lt", "LT")): Boolean {
        if (locale.language == "lt" || locale.language == "en") {
            val prefs = Prefs(app)
            if (prefs.hasGeminiKey && runCatching { speakWithGemini(prefs, text) }
                    .onFailure { Log.w(TAG, "gemini", it) }.getOrDefault(false)
            ) return true
        }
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
        if (locale.language == "lt" && runCatching { speakWithFx(text) }.onFailure { Log.w(TAG, "fx", it) }
                .getOrDefault(false)
        ) return true
        val id = UUID.randomUUID().toString()
        val done = listen(id)
        if (tts.speak(text, TextToSpeech.QUEUE_FLUSH, Bundle(), id) != TextToSpeech.SUCCESS) return false
        done.await(2, TimeUnit.MINUTES)
        return true
    }

    private fun speakWithGemini(prefs: Prefs, text: String): Boolean {
        val pcm = GeminiVoice.synthesize(prefs.geminiKey, text, prefs.geminiVoice) ?: return false
        if (pcm.samples.isEmpty()) return false
        ReplyPlayer(app).playBlocking(VoiceFx.writeWav(VoiceFx.apply(pcm)), "phone-gemini.wav")
        return true
    }

    /** Įrašo balsą į WAV, uždeda efektą ir pagroja. false – nepavyko (tada kalbama be efekto). */
    private fun speakWithFx(text: String): Boolean {
        val raw = File(app.cacheDir, "phone-tts.wav").apply { delete() }
        val id = UUID.randomUUID().toString()
        val done = listen(id)
        if (tts.synthesizeToFile(text, Bundle(), raw, id) != TextToSpeech.SUCCESS) return false
        if (!done.await(30, TimeUnit.SECONDS) || failed.remove(id)) return false
        val pcm = VoiceFx.readWav(raw.readBytes()) ?: return false
        if (pcm.samples.isEmpty()) return false
        ReplyPlayer(app).playBlocking(VoiceFx.writeWav(VoiceFx.apply(pcm)), "phone-fx.wav")
        return true
    }

    private fun listen(id: String): CountDownLatch {
        val done = CountDownLatch(1)
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {}
            override fun onDone(utteranceId: String?) { if (utteranceId == id) done.countDown() }
            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) { if (utteranceId == id) fail(id, done) }
            override fun onError(utteranceId: String?, errorCode: Int) { if (utteranceId == id) fail(id, done) }
        })
        return done
    }

    private fun fail(id: String, done: CountDownLatch) {
        failed.add(id)
        done.countDown()
    }

    fun close() {
        runCatching { tts.stop() }
        runCatching { tts.shutdown() }
    }

    companion object {
        private const val TAG = "JarvisTts"
    }
}
