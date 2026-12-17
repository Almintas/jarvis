package lt.jarvis.android

import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.Normalizer
import java.util.Locale

/** Ką išversti ir į kokią kalbą (kalbos kodas, pvz. „en“). */
data class TranslateRequest(val text: String, val to: String)

/**
 * Vertėjas telefone, kai kompiuteris išjungtas: „kaip angliškai labas rytas“, „išversk į vokiečių ...“.
 * Verčia nemokamai per Google Translate (be rakto), vertimą taria tos kalbos telefono balsu.
 * Kai kompiuteris įjungtas, verčia jis (ir taria Edge balsu).
 */
object PhoneTranslator {
    private val LANGS: Map<String, String> = buildMap {
        fun add(code: String, vararg words: String) = words.forEach { put(it, code) }
        add("en", "angliskai", "anglu", "anglisku", "english")
        add("de", "vokiskai", "vokieciu", "vokisku")
        add("ru", "rusiskai", "rusu", "rusisku")
        add("pl", "lenkiskai", "lenku", "lenkisku")
        add("fr", "prancuziskai", "prancuzu", "prancuzisku")
        add("es", "ispaniskai", "ispanu", "ispanisku")
        add("it", "italiskai", "italu", "italisku")
        add("pt", "portugaliskai", "portugalu")
        add("nl", "olandiskai", "olandu")
        add("lv", "latviskai", "latviu", "latvisku")
        add("et", "estiskai", "estu")
        add("fi", "suomiskai", "suomiu")
        add("sv", "svediskai", "svedu")
        add("no", "norvegiskai", "norvegu")
        add("da", "daniskai", "danu")
        add("cs", "cekiskai", "ceku")
        add("uk", "ukrainietiskai", "ukrainieciu", "ukrainiskai")
        add("tr", "turkiskai", "turku")
        add("ja", "japoniskai", "japonu")
        add("zh", "kiniskai", "kinu")
        add("lt", "lietuviskai", "lietuviu")
    }
    private val PREFIXES = listOf(
        "kaip bus", "kaip pasakyti", "kaip pasakyt", "kaip sakoma", "kaip sakyti", "kaip isversti", "kaip yra",
        "kaip", "isversk", "isverskite", "versk", "pasakyk",
    ).map { it.split(" ") }
    private val FILLER = setOf("jarvis", "jarvi", "prasau", "gal", "gali", "nu")

    fun plain(word: String): String =
        Normalizer.normalize(word.lowercase(), Normalizer.Form.NFD).filter { it.isLetterOrDigit() }

    /** Atpažįsta „kaip angliškai ...“ ir „išversk į ... kalbą ...“. Kitaip null. */
    fun parse(text: String): TranslateRequest? {
        var words = text.split(Regex("\\s+")).filter { plain(it).isNotEmpty() }
        while (words.isNotEmpty() && plain(words[0]) in FILLER) words = words.drop(1)
        val norm = words.map(::plain)
        if (norm.any { it.startsWith("ekran") }) return null
        for (prefix in PREFIXES) {
            if (norm.size <= prefix.size || norm.subList(0, prefix.size) != prefix) continue
            val i = prefix.size
            langAt(norm, i)?.let { (code, n) ->
                if (i + n < norm.size) return TranslateRequest(rest(words, i + n, words.size), code)
            }
            for (k in i + 1 until norm.size) {
                val found = langAt(norm, k) ?: continue
                if (k + found.second == norm.size) return TranslateRequest(rest(words, i, k), found.first)
            }
            return null
        }
        return null
    }

    private fun langAt(norm: List<String>, i: Int): Pair<String, Int>? {
        var j = i
        if (j < norm.size && norm[j] == "i") j++
        val code = norm.getOrNull(j)?.let { LANGS[it] } ?: return null
        j++
        if (j < norm.size && norm[j] in setOf("kalba", "kalbos", "kalbai")) j++
        return code to (j - i)
    }

    private fun rest(words: List<String>, from: Int, to: Int) =
        words.subList(from, to).joinToString(" ").trim(' ', ',', '.', ':', ';', '–', '-', '„', '“', '"')

    /** Vertimas per Google Translate (nemokamai, be rakto). */
    fun translate(text: String, to: String): String {
        val tl = if (to == "zh") "zh-CN" else to
        val url = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=$tl&dt=t&q=" +
            URLEncoder.encode(text, "UTF-8")
        val conn = URL(url).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 8_000
            conn.readTimeout = 10_000
            conn.setRequestProperty("User-Agent", "Mozilla/5.0")
            if (conn.responseCode != 200) throw java.io.IOException("Vertimas nepavyko (${conn.responseCode})")
            val parts = JSONArray(conn.inputStream.use { String(it.readBytes()) }).getJSONArray(0)
            return (0 until parts.length()).joinToString("") { parts.getJSONArray(it).optString(0) }.trim()
        } finally {
            conn.disconnect()
        }
    }

    fun locale(code: String): Locale = when (code) {
        "zh" -> Locale.SIMPLIFIED_CHINESE
        "no" -> Locale("nb", "NO")
        else -> Locale(code)
    }
}

/** Pokalbio pabaiga: po šių žodžių Jarvis nebeklauso tęsinio. */
object Conversation {
    private val GOODBYES = setOf(
        "aciu", "aciu labai", "labai aciu", "dekui", "dekoju", "viskas", "viskas aciu", "aciu viskas", "tiek", "tiek to",
        "nieko", "nieko nereikia", "nebereikia", "gerai", "gerai aciu", "ok", "okei", "puiku", "puiku aciu",
        "ne", "ne aciu", "ne nereikia", "gali eiti", "nesvarbu",
        // Pertraukus kalbant: „užteks“, „gana“ – tiesiog nutilti
        "uzteks", "uzteks aciu", "gana", "gana aciu", "tylek", "nutilk", "stop", "sustok", "pakaks",
    )

    fun isGoodbye(text: String): Boolean =
        text.split(Regex("\\s+")).map(PhoneTranslator::plain)
            .filter { it.isNotEmpty() && it != "jarvis" && it != "dzarvis" }
            .joinToString(" ") in GOODBYES
}
