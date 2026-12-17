package lt.jarvis.android

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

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
        try {
            synchronized(lock) {
                if (hushed) return
                player.start()
                current = player to done
            }
            done.await(2, TimeUnit.MINUTES)
        } finally {
            synchronized(lock) {
                if (current?.first === player) current = null
                player.release()
            }
        }
    }

    companion object {
        private val lock = Any()
        private var current: Pair<MediaPlayer, CountDownLatch>? = null

        @Volatile
        var hushed = false
            private set

        /** Nutildo dabar grojantį įrašą ir neleidžia groti naujiems. */
        fun hush() {
            synchronized(lock) {
                hushed = true
                current?.let { (player, done) ->
                    runCatching { player.stop() }
                    done.countDown()
                }
            }
        }

        fun unhush() {
            hushed = false
        }
    }
}
