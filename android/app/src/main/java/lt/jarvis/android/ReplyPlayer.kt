package lt.jarvis.android

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Groja serverio atsiųstą MP3 (ar telefono WAV) ir laukia, kol baigsis. */
class ReplyPlayer(private val context: Context) {
    fun playBlocking(audio: ByteArray, name: String = "reply.mp3") {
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
            start()
        }
        try {
            done.await(2, TimeUnit.MINUTES)
        } finally {
            player.release()
        }
    }
}
