package lt.jarvis.android

import org.json.JSONArray

/**
 * Ką Jarvis žino apie vartotoją („prisimink, kad mėgstu Imagine Dragons“). Faktų kopija pasiimama iš
 * kompiuterio, todėl telefono Gemini ar Claude juos žino ir be kompiuterio. Telefone įsiminti ar pamiršti
 * faktai nusiunčiami kompiuteriui, kai jis vėl pasiekiamas.
 */
object PhoneMemory {
    private const val MAX = 100

    @Synchronized
    fun facts(prefs: Prefs): List<String> = strings(prefs.memoryFacts)

    @Synchronized
    fun remember(prefs: Prefs, fact: String): String {
        val f = fact.trim().trimEnd('.').replaceFirstChar { it.uppercase() }
        if (f.length < 3) return "Nepasakėte, ką įsiminti."
        val facts = facts(prefs)
        if (facts.none { PhoneCommands.plain(it) == PhoneCommands.plain(f) }) {
            prefs.memoryFacts = JSONArray((facts + f).takeLast(MAX)).toString()
            prefs.memoryAdd = JSONArray(strings(prefs.memoryAdd) + f).toString()
        }
        return "Gerai, įsiminiau."
    }

    @Synchronized
    fun forget(prefs: Prefs, query: String): String {
        val words = query.split(Regex("\\s+")).map { PhoneCommands.stem(it) }.filter { it.length > 2 }
        if (words.isEmpty()) return "Nepasakėte, ką pamiršti."
        val facts = facts(prefs)
        val gone = facts.filter { f ->
            val fw = f.split(Regex("\\s+")).map { PhoneCommands.stem(it) }
            words.count { w -> fw.any { it.startsWith(w) || w.startsWith(it) } } * 2 >= words.size
        }
        if (gone.isEmpty()) return "Tokio dalyko neprisimenu."
        prefs.memoryFacts = JSONArray(facts - gone.toSet()).toString()
        prefs.memoryForget = JSONArray(strings(prefs.memoryForget) + gone).toString()
        return "Gerai, pamiršau."
    }

    fun summary(prefs: Prefs): String {
        val facts = facts(prefs)
        if (facts.isEmpty()) return "Kol kas apie jus nieko neįsiminiau."
        return "Prisimenu: " + facts.takeLast(10).joinToString("; ") { it.trimEnd('.') } + "."
    }

    /** Nusiunčia telefone padarytus pakeitimus ir pasiima visus kompiuterio faktus. */
    fun sync(prefs: Prefs, api: JarvisApi) {
        val add: List<String>
        val forget: List<String>
        synchronized(this) {
            add = strings(prefs.memoryAdd)
            forget = strings(prefs.memoryForget)
        }
        val fresh = api.memory(JSONArray(add), JSONArray(forget))
        synchronized(this) {
            prefs.memoryAdd = JSONArray(strings(prefs.memoryAdd).drop(add.size)).toString()
            prefs.memoryForget = JSONArray(strings(prefs.memoryForget).drop(forget.size)).toString()
            prefs.memoryFacts = fresh.toString()
        }
    }

    private fun strings(raw: String): List<String> {
        val arr = runCatching { JSONArray(raw) }.getOrDefault(JSONArray())
        return (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotBlank() }
    }
}
