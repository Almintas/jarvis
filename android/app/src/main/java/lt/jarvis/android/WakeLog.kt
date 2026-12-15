package lt.jarvis.android

import android.content.Context
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Paskutinių pažadinimų žurnalas telefone (Nustatymai → „Paskutiniai pažadinimai“): kada, kodėl
 * Jarvis įsijungė ir ką išgirdo. Taip matosi, ar įsijungė „Hey Jarvis“ modelis, kompiuterio Whisper,
 * žinutės skaitymas ar pokalbio tęsinys, net kai kompiuteris išjungtas.
 */
object WakeLog {
    private const val KEY = "wake_log"
    private const val MAX_LINES = 60

    fun add(context: Context, text: String) {
        val sp = context.getSharedPreferences("jarvis", Context.MODE_PRIVATE)
        val time = SimpleDateFormat("MM-dd HH:mm:ss", Locale.US).format(Date())
        synchronized(this) {
            sp.edit().putString(KEY, append(sp.getString(KEY, "") ?: "", "$time  $text")).apply()
        }
    }

    /** Naujausi viršuje. */
    fun read(context: Context): String =
        context.getSharedPreferences("jarvis", Context.MODE_PRIVATE).getString(KEY, "") ?: ""

    fun clear(context: Context) {
        context.getSharedPreferences("jarvis", Context.MODE_PRIVATE).edit().remove(KEY).apply()
    }

    internal fun append(log: String, line: String, max: Int = MAX_LINES): String {
        val clean = line.replace('\n', ' ').take(200)
        return (listOf(clean) + log.lines().filter { it.isNotBlank() }).take(max).joinToString("\n")
    }
}
