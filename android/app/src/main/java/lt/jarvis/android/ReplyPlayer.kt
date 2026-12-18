package lt.jarvis.android

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.media.MediaPlayer
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Groja serverio atsiųstą MP3 (ar telefono WAV) ir laukia, kol baigsis.
 * [hush] nutraukia grojimą iš kitos gijos (Jarvis pertrauktas kalbant); kol [unhush] neiškviestas, kiti
 * įrašai negroja (kad po pertraukimo neskambėtų likęs atsakymo sakinys).
 */
class ReplyPlayer(private val context: Context) {
    fun playBlocking(audio: ByteArray, name: String = "reply.mp3") {
        if (hushed) return
        val file = File(context.cacheDir, name).apply { writeBytes(audio) }
        val done = CountDownLatch(1)
        val player = MediaPlayer().apply {
            setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            setDataSource(file.absolutePath)
            setOnCompletionListener { done.countDown() }
            setOnErrorListener { _, _, _ -> done.countDown(); true }
            prepare()
        }
        val stop = {
            runCatching { player.stop() }
            done.countDown()
        }
        try {
            synchronized(lock) {
                if (hushed) return
                player.start()
                current = stop
            }
            done.await(2, TimeUnit.MINUTES)
        } finally {
            synchronized(lock) {
                if (current === stop) current = null
                player.release()
            }
        }
    }

    /**
     * Groja garsą, kol jis dar ateina (srautinis Gemini balsas), ir laukia, kol baigsis. Kaip [playBlocking]:
     * [hush] nutraukia iškart. `chunks` skaitomas šioje gijoje (tinklas), AudioTrack.write blokuoja, kol
     * buferyje atsiranda vietos – todėl garsas groja tolygiai.
     */
    fun playStream(chunks: Iterator<ShortArray>, rate: Int) {
        if (hushed) return
        val min = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(rate)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build(),
            )
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(maxOf(min, rate / 2 * 2)) // ~0,5 s
            .build()
        val halted = AtomicBoolean(false)
        val stop = {
            halted.set(true)
            runCatching { track.pause(); track.flush() }
            Unit
        }
        try {
            synchronized(lock) {
                if (hushed) return
                track.play()
                current = stop
            }
            var written = 0L
            val step = maxOf(1, rate / 10) // po 0,1 s, kad hush() suveiktų greitai
            while (!halted.get() && chunks.hasNext()) {
                val chunk = chunks.next()
                var i = 0
                while (i < chunk.size && !halted.get()) {
                    val n = track.write(chunk, i, minOf(step, chunk.size - i))
                    if (n <= 0) return
                    i += n
                    written += n
                }
            }
            if (halted.get()) return
            // Visa parašyta: laukiame, kol suskambės buferio likutis
            val deadline = System.currentTimeMillis() + written * 1000 / rate + 2_000
            while (!halted.get() && (track.playbackHeadPosition.toLong() and 0xffffffffL) < written &&
                System.currentTimeMillis() < deadline
            ) Thread.sleep(20)
        } finally {
            synchronized(lock) {
                if (current === stop) current = null
                runCatching { track.stop() }
                track.release()
            }
        }
    }

    companion object {
        private val lock = Any()
        private var current: (() -> Unit)? = null

        @Volatile
        var hushed = false
            private set

        /** Nutildo dabar grojantį įrašą ir neleidžia groti naujiems. */
        fun hush() {
            synchronized(lock) {
                hushed = true
                current?.invoke()
            }
        }

        fun unhush() {
            hushed = false
        }
    }
}
