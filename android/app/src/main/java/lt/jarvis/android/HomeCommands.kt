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
    private val FIND_VERBS = setOf("surask", "rask", "ieskok", "parodyk", "rodyk", "pastatyk", "uzleisk", "leisk",
        "paleisti", "paleist", "pales", "paleis", "ijungti")
    private val MEDIA_WORDS = listOf("video", "vaizdo", "klip", "dain", "filmuk", "irasa", "irasas")
    private val NEWEST_WORDS = listOf("naujaus", "naujiaus", "naugiaus", "naujause", "paskutin", "newest", "latest", "naujas", "nauja", "nauju", "naujo")
    private val QUERY_SKIP = TV_ON + FIND_VERBS + setOf("ir", "ta", "dabar", "ten", "kokia", "koki", "kazkoki")

    /** „naujausias Samoškos video“ -> („Samoškos“, true): ką ieškoti YouTube ir ar rikiuoti pagal datą. */
    fun youtubeSearch(query: String): Pair<String, Boolean> {
        val words = query.split(Regex("\\s+")).filter { it.isNotBlank() }
        if (words.none { w -> NEWEST_WORDS.any { plain(w).startsWith(it) } }) return query to false
        val kept = words.filter { w -> (NEWEST_WORDS + MEDIA_WORDS).none { plain(w).startsWith(it) } }
        return (kept.joinToString(" ").ifBlank { query }) to true
    }

    fun plain(word: String): String =
        Normalizer.normalize(word.lowercase(), Normalizer.Form.NFD)
            .filter { it.isLetterOrDigit() && Character.getType(it) != Character.NON_SPACING_MARK.toInt() }

    private fun startsAny(w: String, prefixes: List<String>) = prefixes.any { w.startsWith(it) }

    /** „televizorių“ ir kreivai išgirsti „tevizoriu“, „tebeviziorius“ (kaip jarvis/tv.py is_tv_word). */
    fun isTvWord(w: String): Boolean {
        if (startsAny(w, TV_WORDS)) return true
        return w.length >= 8 && w.startsWith("te") &&
            listOf("televizoriu", "televizoriuje", "televizorius").any { similarity(w, it) >= 0.75 }
    }

    /** 2 * bendro poseko ilgis / abiejų ilgių suma (0..1). */
    private fun similarity(a: String, b: String): Double {
        val dp = Array(a.length + 1) { IntArray(b.length + 1) }
        for (i in 1..a.length) for (j in 1..b.length) {
            dp[i][j] = if (a[i - 1] == b[j - 1]) dp[i - 1][j - 1] + 1 else maxOf(dp[i - 1][j], dp[i][j - 1])
        }
        return 2.0 * dp[a.length][b.length] / (a.length + b.length)
    }

    /**
     * @param accounts YouTube paskyrų vardai ta tvarka, kaip televizorius rodo „Kas žiūri?“ lange.
     * @param go3Profiles Go3 profilių vardai ta tvarka, kaip ekrane; @param go3Channels Go3 kanalai numerių tvarka.
     */
    fun parse(
        text: String, vacuumName: String = "Siurbikas", accounts: List<String> = emptyList(),
        go3Profiles: List<String> = emptyList(), go3Channels: List<String> = emptyList(),
    ): HomeCommand? = vacuum(text, vacuumName) ?: tv(text, accounts, go3Profiles, go3Channels)

    // ---------------- Go3 (kaip jarvis/tv.py) ----------------

    private val DIGIT_WORDS = mapOf("vienas" to "1", "du" to "2", "trys" to "3", "tris" to "3", "tri" to "3",
        "keturi" to "4", "penki" to "5", "sesi" to "6", "septyni" to "7", "astuoni" to "8", "devyni" to "9",
        "plius" to "plus", "pliusas" to "plus")
    /** Skaičiai žodžiais ir kelintiniai: „penki“, „penktas“, „dvylika“ -> 5, 5, 12. */
    private val NUMBER_STEMS = listOf("dvidesimt" to 20, "devyniolik" to 19, "astuoniolik" to 18, "septyniolik" to 17,
        "sesiolik" to 16, "penkiolik" to 15, "keturiolik" to 14, "trylik" to 13, "dvylik" to 12, "vienuolik" to 11,
        "desimt" to 10, "devyn" to 9, "devint" to 9, "astuon" to 8, "astunt" to 8, "septyn" to 7, "septint" to 7,
        "ses" to 6, "sest" to 6, "penk" to 5, "ketur" to 4, "ketvirt" to 4, "trys" to 3, "tris" to 3, "trec" to 3,
        "antr" to 2, "du" to 2, "vien" to 1, "pirm" to 1)
    private val PROFILE_WORDS = listOf("profil", "paskyr", "akaunt", "account")

    fun channelKey(text: String): String =
        text.split(Regex("\\s+")).joinToString("") { plain(it).let { p -> DIGIT_WORDS[p] ?: p } }

    /** Žodžių, kurie sudaro „Go3“ („go3“, „go 3“, „gou trys“), indeksai; tuščia, jei Go3 nepaminėtas. */
    fun go3Word(words: List<String>): List<Int> {
        words.forEachIndexed { i, w ->
            if (w in setOf("go3", "gou3", "go3tv")) return listOf(i)
            if (w in setOf("go", "gou", "gol") && words.getOrNull(i + 1) in setOf("3", "trys", "tris", "tri")) return listOf(i, i + 1)
        }
        return emptyList()
    }

    private fun wordNumber(w: String): Int? =
        if (w.isNotEmpty() && w.all(Char::isDigit)) w.toIntOrNull()?.takeIf { it in 1..999 }
        else NUMBER_STEMS.firstOrNull { (stem, n) -> if (n == 2 && stem == "du") w == "du" else w.startsWith(stem) }?.second

    /** Kanalo numeris Go3 pagal pavadinimą (iš go3Channels): „LRT Plius“ -> 5. */
    fun go3ChannelIndex(value: String, channels: List<String>): Int? {
        val key = channelKey(value)
        if (key.isEmpty()) return null
        val keys = channels.map { channelKey(it) }
        keys.indexOf(key).takeIf { it >= 0 }?.let { return it + 1 }
        // ilgiausias pavadinimas, esantis frazėje („LRT Plius“, ne „LRT“)
        return keys.withIndex().filter { it.value.isNotEmpty() && it.value in key }.maxByOrNull { it.value.length }
            ?.let { it.index + 1 }
    }

    /** „5“, „penktas“, „LRT“, „TV trys“ -> kanalo numeris Go3. */
    fun go3ChannelNumber(value: String, channels: List<String>): Int? {
        val words = value.split(Regex("\\s+")).map { plain(it) }.filter { it.isNotEmpty() }
        words.forEachIndexed { i, w ->
            if (i > 0 && words[i - 1] == "tv") return@forEachIndexed // „TV trys“ – pavadinimas, ne numeris
            wordNumber(w)?.let { n ->
                val unit = words.getOrNull(i + 1)?.let { wordNumber(it) }
                return if (n == 20 && unit != null && unit < 10) n + unit else n
            }
        }
        return go3ChannelIndex(value, channels)
    }

    private fun go3(toks: List<Pair<String, String>>, profiles: List<String>, channels: List<String>): HomeCommand? {
        val words = toks.map { it.second }
        val idx = go3Word(words)
        if (words.any { it.startsWith("telefon") }) return null // „atidaryk Go3 telefone“ – telefono programėlė
        val channelWord = words.any { it.startsWith("kanal") }
        if (idx.isEmpty()) {
            // be „Go3“: tik žinomas kanalo pavadinimas su žodžiu „kanalas“ arba „perjunk į ...“
            if (channels.isEmpty() || !(channelWord || words[0].startsWith("perjunk") || words[0].startsWith("persijunk"))) return null
            if (words.any { w -> listOf("youtub", "hdmi", "ivest").any { w.startsWith(it) } }) return null
            val skip = listOf("kanal", "perjunk", "persijunk", "ijunk", "paleisk", "rodyk", "parodyk")
            val rest = toks.filter { (_, p) -> skip.none { p.startsWith(it) } && !startsAny(p, TV_WORDS) }
            val i = go3ChannelIndex(rest.joinToString(" ") { it.first }, channels) ?: return null
            return HomeCommand.Tv("go3_channel", channels[i - 1])
        }
        val restToks = toks.filterIndexed { i, _ -> i !in idx }
        val rest = restToks.map { it.second }
        if (rest.any { startsAny(it, PROFILE_WORDS) }) {
            val c = restToks.firstOrNull { (o, p) -> !startsAny(p, PROFILE_WORDS) && accountIndex(o, profiles) != null }
            return if (c != null) HomeCommand.Tv("go3_profile", c.first) else HomeCommand.Tv("go3")
        }
        if (profiles.isNotEmpty() && rest.any { startsAny(it, listOf("pasirink", "rinkis", "isrink")) }) {
            restToks.firstOrNull { (o, _) -> accountIndex(o, profiles) != null }?.let { return HomeCommand.Tv("go3_profile", it.first) }
        }
        if (channelWord) {
            if (rest.any { startsAny(it, listOf("ankstesn", "atgal", "zemyn", "praeit")) }) return HomeCommand.Tv("channel_down")
            if (rest.any { startsAny(it, listOf("kit", "sekant", "auksty", "toliau")) } && rest.none { it.first().isDigit() }) {
                return HomeCommand.Tv("channel_up")
            }
        }
        val skip = listOf("kanal", "ijunk", "paleisk", "atidaryk", "perjunk", "persijunk", "rodyk", "parodyk", "nr", "numer")
        val value = restToks.filter { (_, p) -> skip.none { p.startsWith(it) } && !startsAny(p, TV_WORDS) }
            .joinToString(" ") { it.first }.trim(' ', ',', '.', '?', '!')
        if (value.isNotEmpty() && go3ChannelNumber(value, channels) != null) {
            val named = go3ChannelIndex(value, channels)
            val spokenNumber = value.split(Regex("\\s+")).map { plain(it) }
                .any { it.firstOrNull()?.isDigit() == true || ORDINALS.any { o -> it.startsWith(o.first) } }
            return HomeCommand.Tv("go3_channel", if (named != null && !spokenNumber) channels[named - 1] else value)
        }
        return HomeCommand.Tv("go3")
    }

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
    private fun account(
        toks: List<Pair<String, String>>, tv: Boolean, accounts: List<String>, go3Profiles: List<String> = emptyList(),
    ): HomeCommand? {
        val words = toks.map { it.second }
        val aboutAccount = words.any { w -> listOf("paskyr", "profil", "akaunt", "account").any { w.startsWith(it) } }
        val youtube = words.any { it.startsWith("youtub") || it in setOf("jutub", "jutuba", "jutube") }
        val choose = words.any { w -> listOf("pasirink", "rinkis", "isrink").any { w.startsWith(it) } }
        val cands = toks.filter { (o, p) ->
            ACCOUNT_SKIP.none { p.startsWith(it) } &&
                (accountIndex(o, accounts) != null || (!youtube && accountIndex(o, go3Profiles) != null))
        }
        val names = cands.filter { (_, p) -> !p.all(Char::isDigit) && ORDINALS.none { p.startsWith(it.first) } }
            .map { it.first }
        val value = when {
            aboutAccount && cands.isNotEmpty() && (tv || youtube || choose) -> names.firstOrNull() ?: cands.first().first
            choose && names.isNotEmpty() -> names.first() // „pasirink Ingridą“: tik su žinomu vardu
            else -> return null
        }
        // vardas yra tik tarp Go3 profilių – renkamės Go3 profilį
        val go3 = !youtube && names.isNotEmpty() && accountIndex(value, accounts) == null
        return HomeCommand.Tv(if (go3) "go3_profile" else "youtube_account", value.trim(' ', ',', '.', '?', '!'))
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

    private fun tv(text: String, accounts: List<String>, go3Profiles: List<String>, go3Channels: List<String>): HomeCommand? {
        val toks = text.split(Regex("\\s+"))
            .map { it.trim(',', '.', '!', '?', ':', ';', '„', '“', '"') to plain(it) }
            .filter { it.second.isNotEmpty() && it.second !in FILLER }
        if (toks.isEmpty() || toks.size > 12) return null
        go3(toks, go3Profiles, go3Channels)?.let { return it }
        val tvWords = toks.indices.filter {
            val w = toks[it].second
            val next = toks.getOrNull(it + 1)?.second.orEmpty()
            (isTvWord(w) || w in setOf("tv", "lg")) &&
                !(w == "tv" && (next.firstOrNull()?.isDigit() == true || next in DIGIT_WORDS)) // „TV 3“ – kanalas
        }
        // „video apie televizorių“: atpažinimas dažnai „per“ išgirsta kaip „apie“
        val tvIdx = tvWords + toks.indices.filter { i ->
            toks[i].second == "apie" && (i + 1 in tvWords ||
                (i + 2 in tvWords && toks.getOrNull(i + 1)?.second.orEmpty().startsWith("youtub")))
        }
        account(toks, tvIdx.isNotEmpty(), accounts, go3Profiles)?.let { return it }
        if (tvIdx.isEmpty()) return null
        val restToks = toks.filterIndexed { i, _ -> i !in tvIdx }
        val rest = restToks.map { it.second }
        val first = rest.firstOrNull().orEmpty()
        fun any(vararg p: String) = rest.any { w -> p.any { w.startsWith(it) } }
        fun number(max: Int) = rest.firstNotNullOfOrNull { it.toIntOrNull()?.takeIf { n -> n in 0..max } }

        if (any("susiek", "suporuok", "prijunk")) return HomeCommand.Tv("pair")
        val yt = rest.indexOfFirst { it.startsWith("youtub") || it in setOf("jutub", "jutuba", "jutube") }
        if (yt >= 0) {
            // paieška gali būti ir prieš „YouTube“: „Samoškos naujausią YouTube video per televizorių“
            val before = restToks.take(yt).filter { it.second !in QUERY_SKIP }
            var after = restToks.drop(yt + 1)
            while (after.firstOrNull()?.second.let { it == "ir" || it == "ta" }) after = after.drop(1)
            val query = (before + after).joinToString(" ") { it.first }.trim()
            return HomeCommand.Tv("youtube", query)
        }
        if ((first in TV_ON || first in FIND_VERBS) && rest.any { w -> MEDIA_WORDS.any { w.startsWith(it) } }) {
            // „paleisk Samoškos naujausią video per televizorių“ – YouTube paieška, ne televizoriaus įjungimas
            return HomeCommand.Tv("youtube", restToks.filter { it.second !in QUERY_SKIP }.joinToString(" ") { it.first })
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
