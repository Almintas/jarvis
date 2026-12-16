package lt.jarvis.android

import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.temporal.ChronoUnit
import java.time.temporal.TemporalAdjusters

/** Papildomos telefono komandos (priminimai, muzika, kalendorius...), atpažįstamos be AI. */
sealed class ExtraCommand {
    /** „Primink 18:30 paskambinti mamai“, „primink rytoj nupirkti pieno“. */
    data class RemindAt(val at: LocalDateTime, val text: String) : ExtraCommand()

    data object ListReminders : ExtraCommand()

    /** @param all „atšauk visus priminimus“; kitaip atšaukiamas artimiausias. @param timersOnly „atšauk laikmatį“. */
    data class CancelReminders(val all: Boolean, val timersOnly: Boolean) : ExtraCommand()

    data class Media(val action: Action, val saidPhone: Boolean) : ExtraCommand() {
        enum class Action { PLAY, PAUSE, NEXT, PREVIOUS }
    }

    /** @param app „spotify“, „youtube“ arba null (kas įdiegta). */
    data class PlayMusic(val query: String, val app: String?, val saidPhone: Boolean) : ExtraCommand()

    data class Battery(val saidPhone: Boolean) : ExtraCommand()

    data class Navigate(val destination: String) : ExtraCommand()

    data class Calendar(val range: Range, val saidPhone: Boolean) : ExtraCommand() {
        enum class Range { TODAY, TOMORROW, WEEK, NEXT }
    }

    data object Morning : ExtraCommand()

    data class Remember(val fact: String) : ExtraCommand()

    data class Forget(val fact: String) : ExtraCommand()

    data object Recall : ExtraCommand()

    /** Ilgas tyrimas Claude programėlėje: „ištirk Claude programėlėje, kokį elektromobilį pirkti“. */
    data class Research(val query: String) : ExtraCommand()
}

/** Lietuviškų papildomų komandų atpažinimas. Grynas Kotlin, todėl testuojamas be Android. */
object ExtraCommands {

    fun parse(raw: String, now: LocalDateTime = LocalDateTime.now()): ExtraCommand? {
        val t = PhoneCommands.clean(raw)
        if (t.isEmpty()) return null
        val saidPhone = "telefon" in t
        if (MORNING.containsMatchIn(t)) return ExtraCommand.Morning
        parseResearch(t)?.let { return it }
        parseMemory(t)?.let { return it }
        if (LIST_REMINDERS.containsMatchIn(t)) return ExtraCommand.ListReminders
        CANCEL_REMINDERS.find(t)?.let { m ->
            val what = m.groupValues[2]
            val all = m.groupValues[1].isNotBlank() || what.endsWith("us") || what.endsWith("ius")
            return ExtraCommand.CancelReminders(all, what.startsWith("laikma"))
        }
        parseReminder(t, now)?.let { return it }
        NAVIGATE.find(t)?.let { m ->
            val dest = m.groupValues[1].replace(rx("\\s+(prašau|dabar|telefone)$"), "").trim()
            if (dest.isNotEmpty()) return ExtraCommand.Navigate(dest)
        }
        parseMusic(t, saidPhone)?.let { return it }
        if (BATTERY.containsMatchIn(t) && !OTHER_DEVICE.containsMatchIn(t)) return ExtraCommand.Battery(saidPhone)
        if (CALENDAR.containsMatchIn(t)) {
            val range = when {
                rx("\\b(kitas|kitą|artimiausias|artimiausią|kada)\\b").containsMatchIn(t) -> ExtraCommand.Calendar.Range.NEXT
                "rytoj" in t -> ExtraCommand.Calendar.Range.TOMORROW
                "savait" in t -> ExtraCommand.Calendar.Range.WEEK
                else -> ExtraCommand.Calendar.Range.TODAY
            }
            return ExtraCommand.Calendar(range, saidPhone)
        }
        return null
    }

    // ---------- Tyrimas Claude programėlėje ----------

    private fun parseResearch(t: String): ExtraCommand.Research? {
        val m = RESEARCH_CLAUDE_FIRST.find(t) ?: RESEARCH_VERB_FIRST.find(t) ?: return null
        val query = m.groupValues[1]
            .replace(CLAUDE_PLACE, " ")
            .replace(rx("^(apie|kad|ar)\\s+"), "")
            .replace(rx("\\s+"), " ")
            .trim()
        return if (query.length >= 3) ExtraCommand.Research(query.replaceFirstChar { it.uppercase() }) else null
    }

    // ---------- Atmintis ----------

    private fun parseMemory(t: String): ExtraCommand? {
        if (RECALL.containsMatchIn(t)) return ExtraCommand.Recall
        REMEMBER.find(t)?.let { m ->
            val fact = m.groupValues[1].trim()
            return if (fact.length >= 3) ExtraCommand.Remember(fact.replaceFirstChar { it.uppercase() }) else null
        }
        FORGET.find(t)?.let { m ->
            val fact = m.groupValues[1].trim()
            return if (fact.length >= 3) ExtraCommand.Forget(fact) else null
        }
        return null
    }

    // ---------- Priminimai konkrečiu laiku ----------

    /**
     * „Primink 18:30 paskambinti mamai“, „primink rytoj 8 ryto nupirkti pieno“, „primink penktadienį sumokėti“.
     * „Primink po 20 minučių ...“ čia nepriklauso (tai laikmatis, PhoneTools.parseTimer).
     */
    fun parseReminder(t: String, now: LocalDateTime): ExtraCommand.RemindAt? {
        val remind = REMIND.find(t) ?: return null
        // „po 20 minučių“, „laikmatis“ – laikmatis; bet „primink 9 valandą“ – konkretus laikas
        if (PhoneTools.parseTimer(t) != null && rx("\\b(po|laikmat\\S*|pusvaland\\S*)\\b").containsMatchIn(t)) return null
        val cut = ArrayList<IntRange>()
        cut.add(remind.range)

        var date: LocalDate? = null
        when {
            "poryt" in t -> rx("\\bporyt\\S*").find(t)?.let { cut.add(it.range); date = now.toLocalDate().plusDays(2) }
            else -> rx("\\brytoj\\b").find(t)?.let { cut.add(it.range); date = now.toLocalDate().plusDays(1) }
        }
        if (date == null) {
            rx("\\bšiandien\\b").find(t)?.let { cut.add(it.range); date = now.toLocalDate() }
        }
        if (date == null) {
            WEEKDAY.find(t)?.let { m ->
                val idx = WEEKDAY_STEMS.indexOfFirst { m.groupValues[1].startsWith(it) }
                if (idx >= 0) {
                    cut.add(m.range)
                    date = now.toLocalDate().with(TemporalAdjusters.next(DayOfWeek.of(idx + 1)))
                }
            }
        }

        var time: LocalTime? = null
        val evening = rx("\\b(vakaro|vakare|popiet|po pietų|dienos)\\b").find(t)
        val morning = rx("\\b(ryto|ryte)\\b").find(t)
        val clock = rx("\\b(?:apie\\s+|į\\s+|iki\\s+)?(\\d{1,2})[:.](\\d{2})\\b").find(t)
        val hourOnly = rx("\\b(?:apie\\s+|į\\s+)?(\\d{1,2})\\s*(?:val\\S*)?\\s*(?=ryto|vakaro|vakare|dienos|popiet|val)").find(t)
            ?: rx("\\b(?:apie\\s+|į\\s+)?(\\d{1,2})\\s*val\\S*").find(t)
        val ordinal = rx("\\b(?:apie\\s+|į\\s+)?(\\S+)\\s+(valandą|valandai|ryto|vakaro|dienos|vakare|popiet)\\b").find(t)
            ?.takeIf { m -> ORDINALS.any { m.groupValues[1].startsWith(it.first) } }
        when {
            clock != null -> {
                cut.add(clock.range)
                val h = clock.groupValues[1].toInt()
                val m = clock.groupValues[2].toInt()
                if (h in 0..23 && m in 0..59) time = LocalTime.of(h, m)
            }
            hourOnly != null -> {
                cut.add(hourOnly.range)
                val h = hourOnly.groupValues[1].toInt()
                if (h in 0..23) time = LocalTime.of(h, 0)
            }
            ordinal != null -> {
                cut.add(ordinal.range)
                val h = ORDINALS.first { ordinal.groupValues[1].startsWith(it.first) }.second
                time = LocalTime.of(h, 0)
            }
        }
        if (time != null && time.hour in 1..11 && evening != null && (evening.groupValues[1] != "dienos" || time.hour <= 6)) {
            time = time.plusHours(12)
        }
        evening?.let { cut.add(it.range) }
        morning?.let { cut.add(it.range) }
        if (time == null && date == null) {
            // „Primink vakare ...“: šiandien 19:00, „primink ryte ...“: rytoj 9:00
            time = when {
                evening != null && evening.groupValues[1] != "dienos" -> LocalTime.of(19, 0)
                morning != null -> LocalTime.of(9, 0)
                else -> return null
            }
        }
        val day = date ?: now.toLocalDate()
        var at = LocalDateTime.of(day, time ?: if (evening != null && evening.groupValues[1] != "dienos") LocalTime.of(19, 0) else LocalTime.of(9, 0))
        if (!at.isAfter(now)) {
            at = when {
                // „Primink 8 ...“ 10 valandą ryto: greičiausiai vakaro 8
                day == now.toLocalDate() && time != null && time.hour < 12 && at.plusHours(12).isAfter(now) &&
                    evening == null && morning == null ->
                    at.plusHours(12)
                date == null -> at.plusDays(1)
                else -> return null
            }
        }
        val text = label(t, cut)
        return ExtraCommand.RemindAt(at.truncatedTo(ChronoUnit.MINUTES), text)
    }

    private fun label(t: String, cut: List<IntRange>): String {
        val sb = StringBuilder(t)
        for (r in cut.sortedByDescending { it.first }) {
            for (i in r) if (i < sb.length) sb.setCharAt(i, ' ')
        }
        return sb.toString()
            .replace(rx("\\s+"), " ")
            .trim()
            .replace(rx("^(man|mums)\\s+"), "")
            .replace(rx("^(kad|jog|apie tai kad|apie)\\s+"), "")
            .replace(rx("^(man|mums)\\s+"), "")
            .trim()
    }

    // ---------- Muzika ----------

    private fun parseMusic(text: String, saidPhone: Boolean): ExtraCommand? {
        if (OTHER_DEVICE.containsMatchIn(text)) return null
        val t = text.replace(rx("\\b(telefone|per telefoną)\\b"), " ").replace(rx("\\s+"), " ").trim()
        PLAY_ON_APP.find(t)?.let { m ->
            val query = cleanQuery(m.groupValues[1])
            val app = appOf(m.groupValues[2])
            return if (query.isNotEmpty()) ExtraCommand.PlayMusic(query, app, saidPhone) else null
        }
        APP_THEN_QUERY.find(t)?.let { m ->
            val query = cleanQuery(m.groupValues[2])
            val app = appOf(m.groupValues[1])
            return if (query.isNotEmpty()) ExtraCommand.PlayMusic(query, app, saidPhone) else null
        }
        PLAY_SONG.find(t)?.let { m ->
            val query = cleanQuery(m.groupValues[1])
            if (query.isNotEmpty()) return ExtraCommand.PlayMusic(query, null, saidPhone)
        }
        val action = when {
            PAUSE.containsMatchIn(t) -> ExtraCommand.Media.Action.PAUSE
            NEXT.containsMatchIn(t) -> ExtraCommand.Media.Action.NEXT
            PREVIOUS.containsMatchIn(t) -> ExtraCommand.Media.Action.PREVIOUS
            RESUME.containsMatchIn(t) -> ExtraCommand.Media.Action.PLAY
            else -> return null
        }
        return ExtraCommand.Media(action, saidPhone)
    }

    private fun appOf(word: String): String =
        if (word.startsWith("spot")) "spotify" else "youtube"

    private fun cleanQuery(s: String): String =
        s.replace(rx("\\b(telefone|per|iš|su|programoje|programėlėje)\\b"), " ")
            .replace(rx("\\s+"), " ")
            .trim()

    // ---------- Laiko aprašymas ----------

    /** „šiandien 18:30“, „rytoj 9:00“, „penktadienį 8:00“, „gruodžio 24 d. 10:00“. */
    fun describeWhen(at: LocalDateTime, now: LocalDateTime): String {
        val time = "%d:%02d".format(at.hour, at.minute)
        val days = ChronoUnit.DAYS.between(now.toLocalDate(), at.toLocalDate())
        return when {
            days == 0L -> "šiandien $time"
            days == 1L -> "rytoj $time"
            days == 2L -> "poryt $time"
            days in 3..6 -> "${WEEKDAY_ACC[at.dayOfWeek.value - 1]} $time"
            else -> "${MONTHS[at.monthValue - 1]} ${at.dayOfMonth} d. $time"
        }
    }

    /** Kaip Regex, bet „\\b“ veikia ir su lietuviškomis raidėmis. */
    private fun rx(pattern: String) = Regex(pattern.replace("\\b", BOUNDARY))

    private const val W = "[\\p{L}\\p{N}]"
    private const val BOUNDARY = "(?:(?<!$W)(?=$W)|(?<=$W)(?!$W))"

    private val MORNING = rx("^(labas rytas|labą rytą|rytinė santrauka|ką šiandien turiu|kas manęs šiandien laukia)$")
    private val REMIND = rx("\\b(primink\\S*|priminti|primintum|primintumėt)\\b")
    private val LIST_REMINDERS = rx(
        "\\b(kokie|kokius|kokių|kiek|ar turiu|ar yra|išvardink|pasakyk|perskaityk)\\b.*\\b(priminim\\S*|laikmač\\S*|laikmat\\S*)",
    )
    private val CANCEL_REMINDERS = rx(
        "\\b(?:atšauk|ištrink|panaikink|išjunk|sustabdyk)\\S*\\s+(?:mano\\s+)?(visus\\s+|visą\\s+)?(?:mano\\s+)?(priminim\\S*|laikmač\\S*|laikmat\\S*)",
    )
    private val WEEKDAY = rx("\\b(pirmadien\\S*|antradien\\S*|trečiadien\\S*|ketvirtadien\\S*|penktadien\\S*|šeštadien\\S*|sekmadien\\S*)")
    private val WEEKDAY_STEMS = listOf("pirmad", "antrad", "trečiad", "ketvirtad", "penktad", "šeštad", "sekmad")
    private val WEEKDAY_ACC = listOf(
        "pirmadienį", "antradienį", "trečiadienį", "ketvirtadienį", "penktadienį", "šeštadienį", "sekmadienį",
    )
    private val MONTHS = listOf(
        "sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio",
        "liepos", "rugpjūčio", "rugsėjo", "spalio", "lapkričio", "gruodžio",
    )
    private val ORDINALS = listOf(
        "pirm" to 1, "antr" to 2, "treči" to 3, "trečią" to 3, "ketvirt" to 4, "penkt" to 5, "šešt" to 6,
        "septint" to 7, "aštunt" to 8, "devint" to 9, "dešimt" to 10, "vienuolikt" to 11, "dvylikt" to 12,
    )
    private val NAVIGATE = rx(
        "^(?:nuvesk|nuvežk|vesk|navigacija|navigaciją|įjunk navigaciją|kaip nuvažiuoti|kaip nueiti|kaip nuvykti|" +
            "maršrutas|parodyk maršrutą|parodyk kelią)\\s+(?:mane\\s+)?(?:į|iki|link|pas)\\s+(.+)$",
    )
    private const val APPS = "(spotify\\S*|spotifaj\\S*|youtube\\S*|jutub\\S*|ju tub\\S*)"
    private val PLAY_ON_APP = rx(
        "^(?:paleisk|pagrok|grok|įjunk|uždėk|leisk)\\s+(.+?)\\s+(?:per\\s+|iš\\s+|su\\s+)?$APPS(?:\\s+telefone)?$",
    )
    private val APP_THEN_QUERY = rx(
        "^(?:paleisk\\s+|pagrok\\s+|įjunk\\s+)?(?:per\\s+|iš\\s+)?$APPS\\s+(?:paleisk\\s+|dainą\\s+|muziką\\s+)?(.+)$",
    )
    private val PLAY_SONG = rx("^(?:paleisk|pagrok|grok|įjunk|uždėk)\\s+(?:dainą|muziką|grupę|atlikėją|albumą)\\s+(.+)$")
    private val PAUSE = rx(
        "^(pauzė|pauze|padaryk pauzę|pristabdyk|sustabdyk muziką|sustabdyk dainą|pristabdyk muziką|pristabdyk dainą|" +
            "užtenka muzikos|išjunk muziką)\\b",
    )
    private val RESUME = rx("^(tęsk|tęsti|testi|toliau grok|grok toliau|paleisk muziką|įjunk muziką|tęsk muziką)\\b")
    private val NEXT = rx("^(kita daina|kitą dainą|sekanti daina|sekančią dainą|praleisk dainą|praleisk|kitas kūrinys|kitą kūrinį)\\b")
    private val PREVIOUS = rx("^(ankstesnė daina|ankstesnę dainą|ankstesnis kūrinys|grąžink dainą|atgal dainą|praeita daina|praeitą dainą)\\b")
    private val BATTERY = rx("\\b(baterij\\S*|įkrov\\S*|akumuliatori\\S*)")
    private val OTHER_DEVICE = rx("\\b(siurbl\\S*|kompiuter\\S*|televizori\\S*|tv|teliko|nešiojam\\S*)\\b")
    private val CALENDAR = rx("\\b(kalendori\\S*|susitikim\\S*|įvyki\\S*|renginiai|renginių|planai|planų|darbotvarkė\\S*)")
    private const val CLAUDE = "(?:claude|klod\\S*|klaud\\S*|clode)"
    private val CLAUDE_PLACE = rx("\\b(?:(?:per|su|į|iš)\\s+)?$CLAUDE(?:\\s+(?:programėlėje|programoje|aplikacijoje|appse))?\\b")
    // „ištirk Claude programėlėje X“, „ištirk per Claude X“, „ištirk X Claude programėlėje“, „paklausk Claude X“
    private val RESEARCH_VERB_FIRST = rx(
        "^(?:ištirk|tyrinėk|išnagrinėk|paieškok|ieškok|paklausk|klausk|atidaryk)\\s+(?=.*\\b$CLAUDE\\b)(.+)$",
    )
    private val RESEARCH_CLAUDE_FIRST = rx(
        "^(?:per\\s+|su\\s+)?$CLAUDE\\s+(?:programėlėje\\s+|programoje\\s+)?(?:ištirk|tyrinėk|išnagrinėk|paieškok|ieškok)\\s+(.+)$",
    )
    private val RECALL = rx("^(ką|kas)\\s+(apie mane\\s+)?(žinai|prisimeni|atsimeni)(\\s+apie mane)?$")
    private val REMEMBER = rx("^(?:prisimink|įsimink|atsimink|užsimink)(?:\\s+kad|\\s+jog)?\\s+(.+)$")
    private val FORGET = rx("^(?:pamiršk|užmiršk)(?:\\s+kad|\\s+jog)?\\s+(.+)$")
}
