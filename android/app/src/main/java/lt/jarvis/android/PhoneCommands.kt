package lt.jarvis.android

import java.text.Normalizer

/** Telefono valdymo komanda, atpažinta iš teksto be jokio AI (veikia ir be interneto rakto). */
sealed class PhoneCommand {
    /** @param who kam skambinti, kaip pasakyta (dažniausiai naudininku: „mamai“). @param number jei pasakytas numeris. */
    data class Call(val who: String, val number: String?) : PhoneCommand()

    /** @param words žodžiai po „parašyk“: gavėjas ir žinutė („mamai kad vėluosiu“). @param explicit pasakyta „žinutę“ ar „SMS“. */
    data class Sms(val words: List<String>, val explicit: Boolean) : PhoneCommand()

    /** @param saidPhone pasakyta „telefone“: kai kompiuteris įjungtas, tik tada atidaroma telefone. */
    data class OpenApp(val name: String, val saidPhone: Boolean) : PhoneCommand()

    /** @param on null – perjungti. */
    data class Flashlight(val on: Boolean?) : PhoneCommand()

    data class Alarm(val hour: Int, val minute: Int) : PhoneCommand()

    data class Volume(val change: Change, val percent: Int = 0, val saidPhone: Boolean) : PhoneCommand() {
        enum class Change { UP, DOWN, SET, MUTE, UNMUTE }
    }

    data object ReadMessages : PhoneCommand()

    /** Atsakyti į paskutinę perskaitytą žinutę (Messenger, Discord ir kt.). @param direct pasakyta „jam“, „jai“ ar „kad“. */
    data class Reply(val text: String, val direct: Boolean) : PhoneCommand()
}

/** Lietuviškų telefono komandų atpažinimas. Grynas Kotlin, todėl testuojamas be Android. */
object PhoneCommands {

    fun parse(raw: String): PhoneCommand? {
        val t = clean(raw)
        if (t.isEmpty()) return null
        val saidPhone = "telefon" in t
        parseAlarm(t)?.let { return it }
        if (FLASHLIGHT.containsMatchIn(t)) {
            val on = when {
                OFF.containsMatchIn(t) -> false
                ON.containsMatchIn(t) -> true
                else -> null
            }
            return PhoneCommand.Flashlight(on)
        }
        (CALL.find(t) ?: DIAL.find(t))?.let { m ->
            val rest = m.groupValues[1]
                .replace(rx("^(man\\s+)?(į\\s+|numeriu\\s+|numeriui\\s+|numerį\\s+)"), "")
                .replace(rx("\\s+(telefonu|per telefoną|iš telefono|dabar|prašau)$"), "")
                .trim()
            if (rest.isEmpty()) return null
            val digits = rest.filter { it.isDigit() || it == '+' }
            val isNumber = digits.count { it.isDigit() } >= 3 && rest.count { it.isLetter() } == 0
            return PhoneCommand.Call(rest, if (isNumber) digits else null)
        }
        if (READ_MESSAGES.any { it.containsMatchIn(t) }) return PhoneCommand.ReadMessages
        REPLY.find(t)?.let { m ->
            val direct = m.groupValues[1].isNotBlank()
            val text = m.groupValues[2].trim()
            if (text.isNotEmpty()) return PhoneCommand.Reply(text, direct)
        }
        SMS.find(t)?.let { m ->
            val explicit = m.groupValues[2].isNotBlank()
            val words = m.groupValues[3].split(' ').filter { it.isNotBlank() }
            if (words.isNotEmpty()) return PhoneCommand.Sms(words, explicit)
        }
        parseVolume(t, saidPhone)?.let { return it }
        OPEN_APP.find(t)?.let { m ->
            val name = m.groupValues[1]
                .replace(rx("\\b(telefone|telefono|mano|programėlę|programėlė|programą|aplikaciją|appsą)\\b"), " ")
                .replace(rx("\\s+"), " ")
                .trim()
            // „įjunk Go3“ be „telefone“ – Go3 televizoriuje (HomeCommands), „įjunk Go3 telefone“ – čia
            val go3 = HomeCommands.go3Word(name.split(' ').map { HomeCommands.plain(it) }).isNotEmpty()
            if (name.isNotEmpty() && (saidPhone || !go3)) return PhoneCommand.OpenApp(name, saidPhone)
        }
        return null
    }

    // ---------- Patvirtinimas ----------

    enum class Answer { YES, NO, OTHER }

    fun answer(raw: String): Answer {
        val t = clean(raw)
        return when {
            NO.containsMatchIn(t) -> Answer.NO
            YES.containsMatchIn(t) -> Answer.YES
            else -> Answer.OTHER
        }
    }

    // ---------- Žadintuvas ----------

    private fun parseAlarm(t: String): PhoneCommand.Alarm? {
        if (!ALARM.containsMatchIn(t)) return null
        val (h, m) = parseTime(t) ?: return null
        val evening = rx("\\b(vakaro|vakare|popiet|po pietų)\\b").containsMatchIn(t)
        val hour = if (evening && h in 1..11) h + 12 else h
        if (hour !in 0..23 || m !in 0..59) return null
        return PhoneCommand.Alarm(hour, m)
    }

    /** „7:30“, „7.30“, „7 valandai“, „7 30“, „septintą“, „septintą trisdešimt“, „pusę aštuonių“. */
    fun parseTime(t: String): Pair<Int, Int>? {
        rx("\\b(\\d{1,2})[:.](\\d{2})\\b").find(t)?.let { return it.groupValues[1].toInt() to it.groupValues[2].toInt() }
        rx("\\b(\\d{1,2})\\s*(?:val\\S*\\s*)?(\\d{2})\\b").find(t)?.let {
            return it.groupValues[1].toInt() to it.groupValues[2].toInt()
        }
        rx("\\b(\\d{1,2})\\b").find(t)?.let { return it.groupValues[1].toInt() to 0 }
        rx("\\bpus(ę|e|ei)\\s+(\\S+)").find(t)?.let { m ->
            val h = HOUR_GENITIVE.firstOrNull { m.groupValues[2].startsWith(it.first) }?.second ?: return null
            return (h - 1).let { if (it == 0) 12 else it } to 30
        }
        val words = t.split(' ')
        for ((i, w) in words.withIndex()) {
            if ("dien" in w) continue // „pirmadienį“ – ne valanda
            val h = ORDINALS.firstOrNull { w.startsWith(it.first) }?.second ?: continue
            val minute = words.getOrNull(i + 1)?.let { next ->
                MINUTE_WORDS.firstOrNull { next.startsWith(it.first) }?.second
            } ?: 0
            return h to minute
        }
        return null
    }

    // ---------- Garsumas ----------

    private fun parseVolume(t: String, saidPhone: Boolean): PhoneCommand.Volume? {
        val change = when {
            rx("\\b(nutildyk|išjunk garsą|be garso)").containsMatchIn(t) -> PhoneCommand.Volume.Change.MUTE
            rx("\\b(įjunk garsą|grąžink garsą)").containsMatchIn(t) -> PhoneCommand.Volume.Change.UNMUTE
            rx("\\bgars\\S*\\b.*\\b(\\d{1,3})\\s*(proc|%)").containsMatchIn(t) ||
                rx("\\b(\\d{1,3})\\s*(proc\\S*|%)\\s*gars").containsMatchIn(t) -> PhoneCommand.Volume.Change.SET
            rx("\\b(garsiau|pagarsink|padidink garsą|garsą didesnį|daugiau garso)").containsMatchIn(t) ->
                PhoneCommand.Volume.Change.UP
            rx("\\b(tyliau|patylink|pritildyk|sumažink garsą|mažiau garso)").containsMatchIn(t) ->
                PhoneCommand.Volume.Change.DOWN
            else -> return null
        }
        val percent = rx("(\\d{1,3})\\s*(proc|%)").find(t)?.groupValues?.get(1)?.toInt()?.coerceIn(0, 100) ?: 0
        return PhoneCommand.Volume(change, percent, saidPhone)
    }

    // ---------- Kontaktai ----------

    data class Contact(val name: String, val starred: Boolean = false)

    data class ContactMatch(val contact: Contact, val wordsUsed: Int, val score: Double)

    /**
     * Randa kontaktą pagal pirmus 1–3 žodžius („mamai“, „jonui petraičiui“). Žodžiai dažniausiai
     * naudininku, o kontaktai – vardininku, todėl lyginamos šaknys be galūnių.
     */
    fun matchContact(words: List<String>, contacts: List<Contact>): ContactMatch? {
        var best: ContactMatch? = null
        for (k in minOf(3, words.size) downTo 1) {
            val phrase = words.take(k).map(::stem).filter { it.isNotEmpty() }
            if (phrase.size != k) continue
            for (c in contacts) {
                val tokens = c.name.split(rx("[\\s\\-_.,]+")).map(::stem).filter { it.isNotEmpty() }
                if (tokens.isEmpty()) continue
                val score = phraseScore(phrase, tokens) ?: continue
                val total = score + if (c.starred) 0.01 else 0.0
                val better = best == null || k > best.wordsUsed || (k == best.wordsUsed && total > best.score)
                if (better) best = ContactMatch(c, k, total)
            }
            if (best != null) return best
        }
        return null
    }

    /**
     * Kai aiškiai pasakyta „žinutę“, bet vardas išgirstas kreivai (logai: „parašyk žinu ten gridai“ = „žinutę
     * Ingridai“): leidžiamos dvi klaidos ilgame varde ir perskeltas vardas. Prieš siunčiant vis tiek paklausiama.
     */
    fun matchContactLoosely(words: List<String>, contacts: List<Contact>): ContactMatch? {
        matchContact(words, contacts)?.let { return it }
        val found = mutableListOf<Pair<ContactMatch, Int>>()
        for (k in 1..minOf(2, words.size)) {
            val said = stem(words.take(k).joinToString(""))
            for (c in contacts) {
                val first = stem(c.name.split(rx("[\\s\\-_.,]+")).first())
                if (minOf(said.length, first.length) < 6) continue
                val errors = levenshtein(said, first)
                if (errors <= 2) found += ContactMatch(c, k, 0.7) to errors
            }
        }
        val least = found.minOfOrNull { it.second } ?: return null
        // Du vienodai panašūs žmonės – geriau nespėlioti
        return found.filter { it.second == least }.takeIf { m -> m.distinctBy { it.first.contact }.size == 1 }?.first()?.first
    }

    private fun phraseScore(phrase: List<String>, tokens: List<String>): Double? {
        val free = tokens.toMutableList()
        var sum = 0.0
        for (w in phrase) {
            val (i, s) = free.withIndex().map { it.index to similarity(w, it.value) }.maxByOrNull { it.second } ?: return null
            if (s < 0.7) return null
            sum += s
            free.removeAt(i)
        }
        // Pilnas vardas ir pavardė vertinami šiek tiek labiau nei dalinis
        return sum / phrase.size + 0.1 * phrase.size / tokens.size
    }

    private fun similarity(a: String, b: String): Double = when {
        a == b -> 1.0
        minOf(a.length, b.length) >= 3 && (a.startsWith(b) || b.startsWith(a)) -> 0.8
        minOf(a.length, b.length) >= 4 && levenshtein(a, b) <= 1 -> 0.75
        else -> 0.0
    }

    /** Žodžio šaknis: be diakritikų ir be linksnio galūnės („tėčiui“ ir „tėtis“ -> „tet“). */
    fun stem(word: String): String {
        var w = plain(word).replace('y', 'i').filter { it.isLetterOrDigit() }
        if (w.any { it.isDigit() }) return w
        for (end in ENDINGS) {
            if (w.endsWith(end) && w.length - end.length >= 2) {
                w = w.dropLast(end.length)
                break
            }
        }
        // Minkštinimas prieš galūnę: tėtis/tėčiui, Kęstutis/Kęstučiui, Džiugas? (dž lieka)
        if (w.endsWith("c") && w.length >= 3) w = w.dropLast(1) + "t"
        if (w.endsWith("dz") && w.length >= 4) w = w.dropLast(2) + "d"
        return w
    }

    fun plain(s: String): String =
        Normalizer.normalize(s.lowercase(), Normalizer.Form.NFD).replace(rx("\\p{M}+"), "")

    private fun levenshtein(a: String, b: String): Int {
        val d = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            var prev = d[0]
            d[0] = i
            for (j in 1..b.length) {
                val tmp = d[j]
                d[j] = minOf(d[j] + 1, d[j - 1] + 1, prev + if (a[i - 1] == b[j - 1]) 0 else 1)
                prev = tmp
            }
        }
        return d[b.length]
    }

    /** Žinutės tekstas po gavėjo: be „kad“, dvitaškio, su didžiąja raide. */
    fun messageAfter(words: List<String>, used: Int): String {
        val rest = words.drop(used).joinToString(" ")
            .replace(rx("^(žinutę|žinutė|sms|kad|:|,|\\s)+"), "")
            .trim()
        return rest.replaceFirstChar { it.uppercase() }
    }

    /** Mažosios raidės, be skyrybos (išskyrus laiką „7:30“), be „Jarvis“ pradžioje. */
    fun clean(raw: String): String =
        raw.lowercase()
            .replace(rx("(?<!\\d)[.:](?!\\d)|[,!?;„“\"«»–—]"), " ")
            .replace(rx("\\s+"), " ")
            .trim()
            .replace(rx("^(hey |ei |labas )?(d?žarvis|jarvis|džarvi)\\s*"), "")
            .trim()

    private val FLASHLIGHT = rx("\\b(žibintuvėl|žibintuvel|fakel|prožektori)")
    private val ON = rx("\\b(įjunk|įjungti|uždek|įžiebk|įsijunk)")
    private val OFF = rx("\\b(išjunk|išjungti|užgesink|išsijunk)")
    private val ALARM = rx("\\b(žadintuv\\S*|pažadink|prikelk)\\b")
    private val CALL = rx("\\b(?:pa)?skambin(?:k|kite|ti|am|kit)\\b\\s*(.*)$")
    private val DIAL = rx("\\bsurink\\s+(?:numerį\\s+)?(.*)$")
    private val SMS = rx(
        // „prašyk žiniutę“, „parašyk žinu …“ – taip Whisper užrašo „parašyk žinutę“
        "\\b(pa|nu|iš|p)?(?:rašyk|siųsk|rašykit|siųskit)\\b\\s*((?:sms|žini?ut\\S*|žinui?|esemesą|esemes)\\s+)?(.*)$",
    )
    private val READ_MESSAGES = listOf(
        rx("\\b(perskaityk|paskaityk|skaityk|kokios|kokių|ar yra|ar gavau|ar turiu|ar atėjo|naujos|naujų|kas)\\b.*\\b(žinut|žinuč|pranešim)"),
        rx("\\b(žinut|žinuč|pranešim)\\S*\\s+(perskaityk|paskaityk)"),
        rx("\\bkas\\s+(man\\s+)?(pa)?rašė\\b"),
    )
    private val REPLY = rx("^(?:atsakyk|atrašyk|atrašyk)\\s+((?:jam|jai|jiems|jos|jo)\\s+)?(?:kad\\s+)?(.*)$")
    private val OPEN_APP = rx("^(?:atidaryk|atsidaryk|paleisk|įjunk)\\s+(.+)$")
    private val YES = rx("^(taip|gerai|skambink|siųsk|aha|jo|žinoma|patvirtinu|pirmyn|okei|ok|yes|galima|varyk|tvarkoj|teisingai|atsakyk)\\b")
    private val NO = rx("^(ne|nereikia|atšauk\\S*|stop|neskambink|nesiųsk|palauk|nieko|no)\\b")

    // Galūnės, ilgiausios pirmos. „y“ jau pakeista į „i“, diakritikai pašalinti.
    private val ENDINGS = listOf(
        "ijai", "iui", "iai", "ijos", "ija", "ius", "ams", "oms", "ui", "ai", "ei", "as", "is", "us", "es",
        "a", "e", "i", "u", "o",
    )
    private val ORDINALS = listOf(
        "pirm" to 1, "antr" to 2, "treči" to 3, "trečią" to 3, "ketvirt" to 4, "penkt" to 5, "šešt" to 6,
        "septint" to 7, "aštunt" to 8, "devint" to 9, "dešimt" to 10, "vienuolikt" to 11, "dvylikt" to 12,
    )
    // „Pusė aštuonių“ = 7:30: kiekinio skaitvardžio kilmininkas
    private val HOUR_GENITIVE = listOf(
        "pirmos" to 1, "dviej" to 2, "trij" to 3, "keturi" to 4, "penki" to 5, "šeši" to 6,
        "septyni" to 7, "aštuoni" to 8, "devyni" to 9, "dešimt" to 10, "vienuolik" to 11, "dvylik" to 12,
    )

    /** Kaip Regex, bet „\\b“ veikia ir su lietuviškomis raidėmis (Java \\b jų nelaiko raidėmis). */
    private fun rx(pattern: String) = Regex(pattern.replace("\\b", BOUNDARY))

    private const val W = "[\\p{L}\\p{N}]"
    private const val BOUNDARY = "(?:(?<!$W)(?=$W)|(?<=$W)(?!$W))"

    private val MINUTE_WORDS = listOf(
        "penkiolika" to 15, "trisdešimt" to 30, "keturiasdešimt" to 40,
        "penkiasdešimt" to 50, "dvidešimt" to 20, "dešimt" to 10, "penkios" to 5,
    )
}
