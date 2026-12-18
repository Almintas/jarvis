package lt.jarvis.android

import android.content.Context
import android.media.AudioAttributes
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import java.io.File
import java.io.IOException
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Callable
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Telefono balsas, kai kompiuterio balsas nepasiekiamas. Gemini Jarvio balsas (GeminiVoice) – tas pats, kuriuo
 * kalba kompiuteris (nustatymus telefonas pasiima iš jo, Prefs.voiceConfig), arba telefone įvestas raktas;
 * kitaip Android TextToSpeech. Frazė, kurią kompiuteris jau buvo pasakęs, groja iš jo talpyklos iškart.
 * Lietuviškai kalba Google balsų variklis (Speech Services by Google), jei jame įdiegtas lietuvių balsas.
 * Lietuviški atsakymai įrašomi į failą ir pagrojami su tuo pačiu „Jarvio“ efektu kaip kompiuteryje;
 * jei nepavyksta, kalbama tiesiog.
 * Lietuviškam balsui taikomas tarimo žodynas (Pronunciation); trumpi Gemini įrašai laikomi talpykloje,
 * o ilgo atsakymo pirmas sakinys skamba, kol įgarsinamas likęs tekstas.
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
    private val later = Executors.newSingleThreadExecutor()

    /**
     * Pasako tekstą ir laukia, kol baigs. Grąžina false, jei balsas neveikia.
     * @param thinking „Minutėlę.“ kol galvojama – tyliau už atsakymą (kaip kompiuteryje).
     */
    fun speakBlocking(text: String, locale: Locale = Locale("lt", "LT"), thinking: Boolean = false): Boolean {
        if (ReplyPlayer.hushed) return true // pertraukta kalbant – nebekalbame
        val spoken = if (locale.language == "lt") Pronunciation.apply(text) else text
        if (locale.language == "lt") {
            // Kompiuterio balsu jau pasakyta frazė (pvz. „Minutėlę.“) – iš jo talpyklos, be laukimo
            ReplyCache(app).peek(text)?.let { mp3 ->
                if (runCatching { ReplyPlayer(app).playBlocking(mp3) }.isSuccess) return true
            }
        }
        if (locale.language == "lt" || locale.language == "en") {
            val cfg = Prefs(app).voiceConfig
            if (cfg != null && runCatching { speakWithGemini(cfg, spoken, locale, thinking) }
                    .onFailure {
                        Log.w(TAG, "gemini", it)
                        WakeLog.add(app, "Gemini balsas nepavyko (${it.message}), kalba Android balsas")
                    }.getOrDefault(false)
            ) return true
        }
        return speakAndroid(spoken, locale, thinking)
    }

    /** Iš anksto įgarsina trumpas frazes („Minutėlę.“) Gemini balsu, kad jos skambėtų iškart. */
    fun warm(phrases: List<String>) {
        val cfg = Prefs(app).voiceConfig ?: return
        for (p in phrases) {
            if (geminiPaused()) return
            // Taip pat dalimis, kaip bus kalbama: pirmas sakinys ir likusi dalis
            val (first, rest) = Thinking.splitFirstSentence(Pronunciation.apply(p))
            val thinking = p in Thinking.ALL
            runCatching { geminiWav(cfg, first, thinking); if (rest.isNotEmpty()) geminiWav(cfg, rest, thinking) }
                .onFailure { Log.w(TAG, "warm", it) }
        }
    }

    private fun speakAndroid(text: String, locale: Locale, thinking: Boolean = false): Boolean {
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
        if (locale.language == "lt" && runCatching { speakWithFx(text, thinking) }.onFailure { Log.w(TAG, "fx", it) }
                .getOrDefault(false)
        ) return true
        val id = UUID.randomUUID().toString()
        val done = listen(id)
        if (ReplyPlayer.hushed) return true
        val params = Bundle().apply { if (thinking) putFloat(TextToSpeech.Engine.KEY_PARAM_VOLUME, Loudness.THINKING_GAIN) }
        if (tts.speak(text, TextToSpeech.QUEUE_FLUSH, params, id) != TextToSpeech.SUCCESS) return false
        done.await(2, TimeUnit.MINUTES)
        return true
    }

    /** Jarvis pertrauktas kalbant: Android balsas nutyla iškart. */
    fun hush() {
        runCatching { tts.stop() }
    }

    private fun speakWithGemini(cfg: VoiceConfig, text: String, locale: Locale, thinking: Boolean): Boolean {
        val (first, rest) = Thinking.splitFirstSentence(text)
        if (geminiPaused() && rest.isNotEmpty()) return false // ilgas tekstas talpykloje nebūna
        val next = if (rest.isNotEmpty()) later.submit(Callable { geminiWav(cfg, rest, thinking) }) else null
        // Naujas sakinys – srautu: groja, kol Gemini dar įgarsina (pirmas garsas po ~2 s vietoj ~4,5 s)
        val streamed = runCatching { streamGemini(cfg, first, thinking) }
            .onFailure { Log.w(TAG, "gemini stream", it) }.getOrDefault(false)
        if (!streamed) {
            val wav = try {
                geminiWav(cfg, first, thinking)
            } catch (e: Exception) {
                next?.cancel(true)
                throw e
            }
            ReplyPlayer(app).playBlocking(wav, "phone-gemini.wav")
        }
        if (next != null) {
            val more = runCatching { next.get(60, TimeUnit.SECONDS) }.onFailure { Log.w(TAG, "gemini rest", it) }.getOrNull()
            if (more != null) ReplyPlayer(app).playBlocking(more, "phone-gemini-2.wav") else speakAndroid(rest, locale, thinking)
        }
        return true
    }

    /**
     * Srautinis Gemini balsas (kaip kompiuteryje assistant._start_stream): groti pradedama susikaupus
     * [STREAM_PREBUFFER_S] garso, efektas uždedamas gabalais (VoiceFx.Live), garsumas suvienodinamas pagal
     * pirmą dalį. Visas įrašas išsaugomas talpykloje. false – srautas nepavyko iki pirmo garso (tada įprastai).
     */
    private fun streamGemini(cfg: VoiceConfig, text: String, thinking: Boolean): Boolean {
        if (!GeminiVoice.canStream(cfg) || geminiPaused() || ReplyPlayer.hushed) return false
        val cache = geminiCache(cacheKey(cfg, thinking))
        if (cache.peek(text) != null) return false // jau įgarsinta – groja iškart iš talpyklos
        val rate = GeminiVoice.STREAM_RATE
        val stream = try {
            GeminiVoice.stream(cfg, text)
        } catch (e: GeminiVoiceException) {
            if (e.quota) pausedUntil = System.currentTimeMillis() + QUOTA_PAUSE_MS
            throw e
        }
        stream.use {
            val live = if (cfg.fx) VoiceFx.Live(rate) else null
            val raw = ArrayList<ShortArray>()
            val head = ArrayList<ShortArray>()
            var have = 0
            var ended = false
            while (have < STREAM_PREBUFFER_S * rate) {
                if (!stream.hasNext()) {
                    ended = true
                    break
                }
                val chunk = stream.next()
                raw += chunk
                val out = live?.feed(chunk) ?: chunk
                head += out
                have += out.size
            }
            if (ended) live?.let { head += it.finish() }
            val first = concat(head)
            if (first.isEmpty()) return false
            val factor = Loudness.factor(first, Loudness.gain(thinking))
            fun scaled(x: ShortArray) = ShortArray(x.size) {
                (x[it] * factor).coerceIn(-32768f * 0.95f, 32767f * 0.95f).toInt().toShort()
            }
            var complete = ended
            val chunks = iterator {
                yield(scaled(first))
                if (!ended) {
                    try {
                        while (stream.hasNext()) {
                            val chunk = stream.next()
                            raw += chunk
                            val out = live?.feed(chunk) ?: chunk
                            if (out.isNotEmpty()) yield(scaled(out))
                        }
                        complete = true
                    } catch (e: Exception) {
                        Log.w(TAG, "Srautinis įgarsinimas nutrūko", e)
                    }
                    live?.let { yield(scaled(it.finish())) }
                }
            }
            ReplyPlayer(app).playStream(chunks, rate)
            if (complete && !ReplyPlayer.hushed) {
                // Kitą kartą ta pati frazė – iš talpyklos, kaip įprastai įgarsinta
                runCatching {
                    val pcm = Pcm(concat(raw), rate)
                    cache.put(text, VoiceFx.writeWav(Loudness.level(if (cfg.fx) VoiceFx.apply(pcm) else pcm, Loudness.gain(thinking))))
                }.onFailure { Log.w(TAG, "stream cache", it) }
            }
        }
        return true
    }

    private fun concat(parts: List<ShortArray>): ShortArray {
        val out = ShortArray(parts.sumOf { it.size })
        var pos = 0
        for (p in parts) {
            System.arraycopy(p, 0, out, pos, p.size)
            pos += p.size
        }
        return out
    }

    private fun cacheKey(cfg: VoiceConfig, thinking: Boolean) = cfg.cacheId + if (thinking) ":thinking" else ""

    /**
     * Gemini įrašas (WAV su „Jarvio“ efektu ir suvienodintu garsumu); trumpi laikomi talpykloje.
     * Išnaudojus limitą – tik iš talpyklos.
     */
    private fun geminiWav(cfg: VoiceConfig, text: String, thinking: Boolean = false): ByteArray =
        geminiCache(cacheKey(cfg, thinking)).get(text) { t ->
            if (geminiPaused()) throw IOException("Gemini balsas laikinai nenaudojamas (limitas)")
            val pcm = try {
                GeminiVoice.synthesize(cfg, t)
            } catch (e: GeminiVoiceException) {
                if (e.quota) {
                    // Kitaip kiekvienas atsakymas pirma lauktų Gemini atsisakymo ir tik tada kalbėtų telefono balsu
                    pausedUntil = System.currentTimeMillis() + QUOTA_PAUSE_MS
                    Log.w(TAG, "Gemini balso limitas: ${QUOTA_PAUSE_MS / 60_000} min. kalbu telefono balsu")
                }
                throw e
            }
            if (pcm == null || pcm.samples.isEmpty()) throw IOException("Gemini negrąžino garso")
            // Efektas – kaip kompiuteryje (JARVIS_VOICE_FX=none – be jo), tada garsumas
            Speech(VoiceFx.writeWav(Loudness.level(if (cfg.fx) VoiceFx.apply(pcm) else pcm, Loudness.gain(thinking))), null)
        }

    private fun geminiCache(voice: String): ReplyCache {
        val dir = File(app.cacheDir, "$GEMINI_CACHE-${BuildConfig.VERSION_CODE}")
        if (!cacheCleaned) {
            cacheCleaned = true
            app.cacheDir.listFiles { f -> f.isDirectory && f.name.startsWith("$GEMINI_CACHE-") && f != dir }
                ?.forEach { it.deleteRecursively() }
        }
        // Balso parašas (balsas, modelis, stilius, efektas) – failo vardui saugus trumpinys
        val name = voice.filter { it.isLetterOrDigit() || it == '_' || it == '-' }.take(40) +
            "-" + Integer.toHexString(voice.hashCode())
        return ReplyCache(File(dir, name))
    }

    /** Įrašo balsą į WAV, uždeda efektą ir pagroja. false – nepavyko (tada kalbama be efekto). */
    private fun speakWithFx(text: String, thinking: Boolean = false): Boolean {
        val raw = File(app.cacheDir, "phone-tts.wav").apply { delete() }
        val id = UUID.randomUUID().toString()
        val done = listen(id)
        if (tts.synthesizeToFile(text, Bundle(), raw, id) != TextToSpeech.SUCCESS) return false
        if (!done.await(30, TimeUnit.SECONDS) || failed.remove(id)) return false
        val pcm = VoiceFx.readWav(raw.readBytes()) ?: return false
        if (pcm.samples.isEmpty()) return false
        ReplyPlayer(app).playBlocking(VoiceFx.writeWav(Loudness.level(VoiceFx.apply(pcm), Loudness.gain(thinking))), "phone-fx.wav")
        return true
    }

    private fun listen(id: String): CountDownLatch {
        val done = CountDownLatch(1)
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {}
            override fun onDone(utteranceId: String?) { if (utteranceId == id) done.countDown() }
            override fun onStop(utteranceId: String?, interrupted: Boolean) { if (utteranceId == id) done.countDown() }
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
        later.shutdownNow()
        runCatching { tts.stop() }
        runCatching { tts.shutdown() }
    }

    companion object {
        private const val TAG = "JarvisTts"
        private const val GEMINI_CACHE = "gemini-tts"
        // Mokamame plane 429 – minutės limitas ar pasibaigęs kreditas: atsarginis balsas 10 min. (kaip kompiuteryje)
        private const val QUOTA_PAUSE_MS = 10 * 60_000L
        // Srautas: groti pradedama, kai susikaupia tiek garso (kad nenutrūktų, jei tinklas stabtels)
        private const val STREAM_PREBUFFER_S = 0.4
        @Volatile private var pausedUntil = 0L
        @Volatile private var cacheCleaned = false

        fun geminiPaused() = System.currentTimeMillis() < pausedUntil
    }
}
