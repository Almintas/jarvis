package lt.jarvis.android

import android.content.Context
import java.io.File
import java.security.MessageDigest

/**
 * Trumpi, dažnai kartojami atsakymai („Paleidžiu Raid.“) laikomi telefone, kad Jarvis atsakytų iškart,
 * nelaukdamas balso iš kompiuterio. Kaip ir kompiuterio talpykla: tik iki 200 simbolių.
 * Talpykla pradedama iš naujo po programėlės atnaujinimo ir kai kompiuteris praneša kitą balsą
 * (X-Jarvis-Voice: pakeistas balsas ar įjungtas efektas), kad nebūtų grojami seni įrašai.
 */
class ReplyCache(private val dir: File) {
    constructor(context: Context) : this(File(context.cacheDir, "tts-${BuildConfig.VERSION_CODE}")) {
        context.cacheDir.listFiles { f -> f.isDirectory && f.name.startsWith("tts-") && f != dir }
            ?.forEach { it.deleteRecursively() }
    }

    private val voiceFile = File(dir, "voice.txt")

    fun get(text: String, fetch: (String) -> Speech): ByteArray = get(text, null, fetch)

    /** @param lang vertimo kalba (kitas balsas, todėl ir kitas failas). */
    fun get(text: String, lang: String?, fetch: (String) -> Speech): ByteArray {
        if (text.length > MAX_CHARS) return fetch(text).also { remember(it.voice) }.mp3
        val key = if (lang.isNullOrBlank() || lang == "lt") text else "$lang|$text"
        val file = File(dir, sha1(key) + ".mp3")
        if (file.isFile && file.length() > 0) {
            file.setLastModified(System.currentTimeMillis())
            return file.readBytes()
        }
        val speech = fetch(text)
        runCatching {
            remember(speech.voice)
            dir.mkdirs()
            val tmp = File(dir, file.name + ".tmp")
            tmp.writeBytes(speech.mp3)
            tmp.renameTo(file)
            trim()
        }
        return speech.mp3
    }

    /** Išsaugo jau turimą įrašą (pvz. srautu įgarsintą frazę). */
    fun put(text: String, audio: ByteArray, lang: String? = null) {
        if (text.length > MAX_CHARS || audio.isEmpty()) return
        val key = if (lang.isNullOrBlank() || lang == "lt") text else "$lang|$text"
        val file = File(dir, sha1(key) + ".mp3")
        runCatching {
            dir.mkdirs()
            val tmp = File(dir, file.name + ".tmp")
            tmp.writeBytes(audio)
            tmp.renameTo(file)
            trim()
        }
    }

    /** Jau išsaugotas įrašas (be kompiuterio) arba null. */
    fun peek(text: String, lang: String? = null): ByteArray? {
        if (text.length > MAX_CHARS) return null
        val key = if (lang.isNullOrBlank() || lang == "lt") text else "$lang|$text"
        val file = File(dir, sha1(key) + ".mp3")
        return if (file.isFile && file.length() > 0) runCatching { file.readBytes() }.getOrNull() else null
    }

    /** Kompiuteris kalba kitu balsu nei išsaugoti įrašai – jie išmetami. */
    @Synchronized
    private fun remember(voice: String?) {
        if (voice.isNullOrBlank()) return
        val known = runCatching { voiceFile.readText() }.getOrNull()
        if (known == voice) return
        dir.listFiles { f -> f.name.endsWith(".mp3") }?.forEach { it.delete() }
        runCatching {
            dir.mkdirs()
            voiceFile.writeText(voice)
        }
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
