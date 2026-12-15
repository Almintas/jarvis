package lt.jarvis.android

import java.text.Normalizer

/** Namų įrenginio komanda: siurblys (start, stop, pause, dock, status) arba televizorius. */
sealed class HomeCommand {
    data class Vacuum(val action: String) : HomeCommand()
    data class Tv(val action: String, val value: String = "", val amount: Int = 0) : HomeCommand()
}

/**
 * Siurblio ir televizoriaus komandų atpažinimas telefone (kai kompiuteris išjungtas).
 * Tos pačios frazės kaip kompiuterio jarvis/vacuum.py ir jarvis/tv.py.
 */
object HomeCommands {
    private val FILLER = setOf(
        "jarvis", "jarvi", "dzarvis", "hey", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "tai",
        "man", "mano", "per", "i", "ant", "is", "in", "on",
    )
    private val VACUUM_WORDS = listOf("siurb", "dulkiu", "robota", "robotas", "robotuk", "roboto")
    private val TV_WORDS = listOf("televizor", "teliki", "telika", "telikas", "televiz", "tely")
    private val START = setOf("ijunk", "paleisk", "pradek", "startuok", "siurbk", "pasiurbk", "issiurbk", "isvalyk",
        "valyk", "uzleisk", "start", "pradeti")
    private val STOP = setOf("isjunk", "sustabdyk", "stabdyk", "sustok", "stok", "stop", "baik", "nutrauk")
    private val PAUSE = setOf("pristabdyk", "pauze", "palauk")
    private val TV_ON = setOf("ijunk", "paleisk", "uzdek", "ijungti", "startuok", "pazadink")
    private val TV_OFF = setOf("isjunk", "isjungti", "uzgesink", "issijunk")

    fun plain(word: String): String =
        Normalizer.normalize(word.lowercase(), Normalizer.Form.NFD)
            .filter { it.isLetterOrDigit() && Character.getType(it) != Character.NON_SPACING_MARK.toInt() }

    private fun startsAny(w: String, prefixes: List<String>) = prefixes.any { w.startsWith(it) }

    /** @param accounts YouTube paskyrų vardai ta tvarka, kaip televizorius rodo „Kas žiūri?“ lange. */
    fun parse(text: String, vacuumName: String = "Siurbikas", accounts: List<String> = emptyList()): HomeCommand? =
        vacuum(text, vacuumName) ?: tv(text, accounts)

    private val ORDINALS = listOf("pirm" to 1, "antr" to 2, "trec" to 3, "ketvirt" to 4, "penkt" to 5)
    private val ACCOUNT_SKIP = listOf("paskyr", "profil", "akaunt", "account", "youtub", "pasirink", "rinkis", "isrink")

    /** „Ingrida“, „Ingridos“, „antrą“, „2“ -> paskyros eilės numeris (nuo 1) arba null (kaip jarvis/tv.py). */
    fun accountIndex(value: String, accounts: List<String>): Int? {
        val words = value.split(Regex("\\s+")).map { plain(it) }.filter { it.isNotEmpty() }
        for (w in words) {
            if (w.all(Char::isDigit)) w.toIntOrNull()?.takeIf { it in 1..9 }?.let { return it }
            ORDINALS.firstOrNull { w.startsWith(it.first) }?.let { return it.second }
        }
        accounts.forEachIndexed { i, name ->
            val first = name.trim().split(Regex("\\s+")).firstOrNull()?.let { plain(it) }.orEmpty()
            val stem = first.take(maxOf(4, first.length - 2))
            if (stem.isNotEmpty() && words.any { it.startsWith(stem) || it == first }) return i + 1
        }
        return null
    }

    /** „pasirink Ingridos paskyrą“, „YouTube antra paskyra“, „televizoriuje pasirink Almintą“. */
    private fun account(toks: List<Pair<String, String>>, tv: Boolean, accounts: List<String>): HomeCommand? {
        val words = toks.map { it.second }
        val aboutAccount = words.any { w -> listOf("paskyr", "profil", "akaunt", "account").any { w.startsWith(it) } }
        val youtube = words.any { it.startsWith("youtub") || it in setOf("jutub", "jutuba", "jutube") }
        val choose = words.any { w -> listOf("pasirink", "rinkis", "isrink").any { w.startsWith(it) } }
        val cands = toks.filter { (o, p) -> ACCOUNT_SKIP.none { p.startsWith(it) } && accountIndex(o, accounts) != null }
        val names = cands.filter { (_, p) -> !p.all(Char::isDigit) && ORDINALS.none { p.startsWith(it.first) } }
            .map { it.first }
        val value = when {
            aboutAccount && cands.isNotEmpty() && (tv || youtube || choose) -> names.firstOrNull() ?: cands.first().first
            choose && names.isNotEmpty() -> names.first() // „pasirink Ingridą“: tik su žinomu vardu
            else -> return null
        }
        return HomeCommand.Tv("youtube_account", value.trim(' ', ',', '.', '?', '!'))
    }

    private fun vacuum(text: String, name: String): HomeCommand? {
        val words = text.split(Regex("\\s+")).map { plain(it) }.filter { it.isNotEmpty() && it !in FILLER }
        if (words.isEmpty() || words.size > 7) return null
        val n = plain(name).take(6)
        if (words.none { "siurb" in it || startsAny(it, VACUUM_WORDS) || (n.isNotEmpty() && it.startsWith(n)) }) return null
        val act = when {
            words.any { startsAny(it, listOf("baz", "krov", "namo", "kraut", "grizk", "grizti", "grazink", "parvaziuok")) } -> "dock"
            words.any { startsAny(it, listOf("baterij", "busen", "veikia", "daro", "kur")) } ||
                words[0] in setOf("kiek", "ka", "ar") -> "status"
            words.any { it in STOP } -> "stop"
            words.any { it in PAUSE } -> "pause"
            words.any { it in START || startsAny(it, listOf("issiurb", "pasiurb", "valyk", "isvalyk")) } -> "start"
            else -> return null
        }
        return HomeCommand.Vacuum(act)
    }

    private fun tv(text: String, accounts: List<String>): HomeCommand? {
        val toks = text.split(Regex("\\s+"))
            .map { it.trim(',', '.', '!', '?', ':', ';', '„', '“', '"') to plain(it) }
            .filter { it.second.isNotEmpty() && it.second !in FILLER }
        if (toks.isEmpty() || toks.size > 9) return null
        val tvIdx = toks.indices.filter { startsAny(toks[it].second, TV_WORDS) || toks[it].second in setOf("tv", "lg") }
        account(toks, tvIdx.isNotEmpty(), accounts)?.let { return it }
        if (tvIdx.isEmpty()) return null
        val restToks = toks.filterIndexed { i, _ -> i !in tvIdx }
        val rest = restToks.map { it.second }
        val first = rest.firstOrNull().orEmpty()
        fun any(vararg p: String) = rest.any { w -> p.any { w.startsWith(it) } }
        fun number(max: Int) = rest.firstNotNullOfOrNull { it.toIntOrNull()?.takeIf { n -> n in 0..max } }

        if (any("susiek", "suporuok", "prijunk")) return HomeCommand.Tv("pair")
        val yt = rest.indexOfFirst { it.startsWith("youtub") || it in setOf("jutub", "jutuba", "jutube") }
        if (yt >= 0) {
            val query = restToks.drop(yt + 1).joinToString(" ") { it.first }.trim()
            return HomeCommand.Tv("youtube", query)
        }
        for ((prefix, app) in listOf("netfli" to "netflix", "spotif" to "spotify", "disney" to "disney",
            "prime" to "prime", "narsyk" to "browser")) {
            if (any(prefix)) return HomeCommand.Tv("open_app", app)
        }
        if (any("hdmi", "ivest", "saltin")) {
            val digit = rest.firstOrNull { it.all(Char::isDigit) } ?: rest.firstOrNull { it.startsWith("hdmi") }
                ?.filter(Char::isDigit).orEmpty()
            return HomeCommand.Tv("input", if (digit.isNotEmpty()) "HDMI $digit" else "")
        }
        if (any("garsas", "garsa", "garsuma")) number(100)?.let { return HomeCommand.Tv("set_volume", amount = it) }
        if (any("garsiau", "pagarsink", "garsint")) return HomeCommand.Tv("volume_up", amount = number(20) ?: 0)
        if (any("tyliau", "patylink", "pritildyk", "sumazink")) return HomeCommand.Tv("volume_down", amount = number(20) ?: 0)
        if (any("nutildyk", "tyla")) return HomeCommand.Tv("mute")
        if (any("kanal")) {
            return HomeCommand.Tv(if (any("ankstesn", "atgal", "zemyn", "praeit")) "channel_down" else "channel_up")
        }
        if (any("pauz", "pristabdyk", "sustabdyk")) return HomeCommand.Tv("pause")
        if (first in setOf("tesk", "testi") || "toliau" in rest) return HomeCommand.Tv("play")
        if (first in TV_OFF) return HomeCommand.Tv("off")
        if (first in TV_ON) return HomeCommand.Tv("on")
        return null
    }
}
