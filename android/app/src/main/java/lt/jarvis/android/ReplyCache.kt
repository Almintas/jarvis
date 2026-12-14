package lt.jarvis.android

import android.content.Context
import java.io.File
import java.security.MessageDigest

/**
 * Trumpi, dažnai kartojami atsakymai („Paleidžiu Raid.“) laikomi telefone, kad Jarvis atsakytų iškart,
 * nelaukdamas balso iš kompiuterio. Kaip ir kompiuterio talpykla: tik iki 200 simbolių.
 * Po programėlės atnaujinimo talpykla pradedama iš naujo (jei pasikeitė balsas).
 */
class ReplyCache(context: Context) {
    private val dir = File(context.cacheDir, "tts-${BuildConfig.VERSION_CODE}")

    init {
        context.cacheDir.listFiles { f -> f.isDirectory && f.name.startsWith("tts-") && f != dir }
            ?.forEach { it.deleteRecursively() }
    }

    fun get(text: String, fetch: (String) -> ByteArray): ByteArray = get(text, null, fetch)

    /** @param lang vertimo kalba (kitas balsas, todėl ir kitas failas). */
    fun get(text: String, lang: String?, fetch: (String) -> ByteArray): ByteArray {
        if (text.length > MAX_CHARS) return fetch(text)
        val key = if (lang.isNullOrBlank() || lang == "lt") text else "$lang|$text"
        val file = File(dir, sha1(key) + ".mp3")
        if (file.isFile && file.length() > 0) {
            file.setLastModified(System.currentTimeMillis())
            return file.readBytes()
        }
        val mp3 = fetch(text)
        runCatching {
            dir.mkdirs()
            val tmp = File(dir, file.name + ".tmp")
            tmp.writeBytes(mp3)
            tmp.renameTo(file)
            trim()
        }
        return mp3
    }

    private fun trim() {
        val files = dir.listFiles { f -> f.name.endsWith(".mp3") } ?: return
        if (files.size <= MAX_FILES) return
        files.sortedBy { it.lastModified() }.take(files.size - MAX_FILES).forEach { it.delete() }
    }

    private fun sha1(text: String) =
        MessageDigest.getInstance("SHA-1").digest(text.toByteArray()).joinToString("") { "%02x".format(it) }

    companion object {
        private const val MAX_CHARS = 200
        private const val MAX_FILES = 100
    }
}
