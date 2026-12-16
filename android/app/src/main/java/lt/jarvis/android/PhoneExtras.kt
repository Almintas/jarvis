package lt.jarvis.android

import android.Manifest
import android.app.SearchManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.net.Uri
import android.provider.CalendarContract
import android.provider.MediaStore
import android.util.Log
import android.view.KeyEvent
import androidx.core.content.ContextCompat
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeParseException

/** Telefono veiksmai, kuriuos AI (Gemini ar Claude) gali kviesti kaip įrankius. */
fun interface PhoneActions {
    /** @return rezultatas tekstu arba null, jei tokio įrankio nėra. */
    fun run(name: String, args: JSONObject): String?

    companion object {
        val NONE = PhoneActions { _, _ -> null }
    }
}

/**
 * Papildomi telefono sugebėjimai: priminimai konkrečiu laiku, muzika, baterija, navigacija, kalendorius,
 * rytinė santrauka ir atmintis. Veikia be Accessibility leidimo. Kai kompiuteris įjungtas, dauguma jų
 * lieka kompiuteriui (jis turi savo priminimus, kalendorių, muziką), nebent pasakyta „telefone“.
 */
class PhoneExtras(
    private val context: Context,
    private val prefs: Prefs,
    private val control: PhoneControl,
) : PhoneActions {

    private val tools = PhoneTools(prefs) { seconds, label -> timer(seconds, label) }

    /** Komanda be AI. @return null – ne šios klasės komanda (ar ją turi atlikti kompiuteris). */
    fun handle(text: String, laptopOnline: Boolean): PhoneControl.Result? {
        val cmd = ExtraCommands.parse(text) ?: return null
        val forPhone = when (cmd) {
            is ExtraCommand.Navigate -> true
            is ExtraCommand.Research -> true
            is ExtraCommand.Media -> cmd.saidPhone
            is ExtraCommand.PlayMusic -> cmd.saidPhone
            is ExtraCommand.Battery -> cmd.saidPhone
            is ExtraCommand.Calendar -> cmd.saidPhone
            // Kompiuteris turi savo priminimus, atmintį ir rytinę santrauką
            else -> false
        }
        if (laptopOnline && !forPhone) return null
        return try {
            when (cmd) {
                is ExtraCommand.Navigate -> navigate(cmd.destination)
                is ExtraCommand.Research -> research(cmd.query)
                is ExtraCommand.Media -> media(cmd.action)
                is ExtraCommand.PlayMusic -> playMusic(cmd.query, cmd.app)
                is ExtraCommand.Battery -> PhoneControl.Result(battery())
                is ExtraCommand.Calendar -> PhoneControl.Result(calendar(cmd.range))
                is ExtraCommand.RemindAt -> PhoneControl.Result(remindAt(cmd.at, cmd.text))
                ExtraCommand.ListReminders -> PhoneControl.Result(Reminders.describe(Reminders.upcoming(context)))
                is ExtraCommand.CancelReminders -> PhoneControl.Result(cancel(cmd.all, cmd.timersOnly))
                ExtraCommand.Morning -> PhoneControl.Result(morning())
                is ExtraCommand.Remember -> PhoneControl.Result(PhoneMemory.remember(prefs, cmd.fact))
                is ExtraCommand.Forget -> PhoneControl.Result(PhoneMemory.forget(prefs, cmd.fact))
                ExtraCommand.Recall -> PhoneControl.Result(PhoneMemory.summary(prefs))
            }
        } catch (e: SecurityException) {
            Log.e(TAG, "leidimas", e)
            PhoneControl.Result("Neturiu leidimo tam. Atidarykite Jarvis nustatymus, skiltį „Telefono valdymas“.")
        }
    }

    // ---------- Laikmačiai ir priminimai ----------

    /** Laikmatis „po 5 minučių“ (ir iš Gemini ar Claude įrankio set_timer). */
    fun timer(seconds: Long, label: String) {
        Reminders.add(context, System.currentTimeMillis() + seconds * 1000, label, timer = label.isBlank())
    }

    private fun remindAt(at: LocalDateTime, text: String): String {
        val now = LocalDateTime.now()
        if (!at.isAfter(now)) return "Tas laikas jau praėjo."
        val millis = at.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
        Reminders.add(context, millis, text, timer = false)
        val what = if (text.isBlank()) "" else ": ${text.trimEnd('.')}"
        val exact = if (Reminders.canBeExact(context)) "" else
            " Kad priminimas būtų tikslus, nustatymuose leiskite „Signalai ir priminimai“."
        return "Gerai, priminsiu ${ExtraCommands.describeWhen(at, now)}$what.$exact"
    }

    private fun cancel(all: Boolean, timersOnly: Boolean): String {
        val gone = Reminders.cancel(context, all, timersOnly)
        return when {
            gone.isEmpty() -> if (timersOnly) "Laikmačių nėra." else "Priminimų nėra."
            gone.size == 1 && gone[0].timer -> "Laikmatis atšauktas."
            gone.size == 1 -> "Atšaukiau priminimą: ${gone[0].text.trimEnd('.')}."
            else -> "Atšaukiau ${gone.size} ${PhoneTools.plural(gone.size.toLong(), "priminimą", "priminimus", "priminimų")}."
        }
    }

    // ---------- Muzika ----------

    private fun media(action: ExtraCommand.Media.Action): PhoneControl.Result {
        val code = when (action) {
            ExtraCommand.Media.Action.PLAY -> KeyEvent.KEYCODE_MEDIA_PLAY
            ExtraCommand.Media.Action.PAUSE -> KeyEvent.KEYCODE_MEDIA_PAUSE
            ExtraCommand.Media.Action.NEXT -> KeyEvent.KEYCODE_MEDIA_NEXT
            ExtraCommand.Media.Action.PREVIOUS -> KeyEvent.KEYCODE_MEDIA_PREVIOUS
        }
        // Pauzė iškart (kad atsakymas būtų girdimas), kiti mygtukai – po atsakymo, kad muzika neužgožtų balso
        if (action == ExtraCommand.Media.Action.PAUSE) {
            mediaKey(code)
            return PhoneControl.Result("Pauzė.")
        }
        val reply = when (action) {
            ExtraCommand.Media.Action.NEXT -> "Kita daina."
            ExtraCommand.Media.Action.PREVIOUS -> "Ankstesnė daina."
            else -> "Tęsiu."
        }
        return PhoneControl.Result(reply) { mediaKey(code) }
    }

    /** Medijos mygtukas, kaip ausinių: veikia su Spotify, YouTube Music ir kt. Leidimo nereikia. */
    private fun mediaKey(code: Int) {
        val am = context.getSystemService(AudioManager::class.java)
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
    }

    private fun playMusic(query: String, app: String?): PhoneControl.Result {
        val order = when (app) {
            "spotify" -> listOf(SPOTIFY)
            "youtube" -> listOf(YOUTUBE, YT_MUSIC)
            else -> listOf(SPOTIFY, YT_MUSIC, YOUTUBE)
        }
        for (pkg in order) {
            if (!installed(pkg)) continue
            val intent = if (pkg == YOUTUBE) {
                Intent(Intent.ACTION_SEARCH).setPackage(pkg).putExtra(SearchManager.QUERY, query)
            } else {
                // Spotify ir YouTube Music šį prašymą supranta ir dainą paleidžia patys
                Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH).setPackage(pkg)
                    .putExtra(SearchManager.QUERY, query)
                    .putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*")
            }
            if (intent.resolveActivity(context.packageManager) == null) continue
            val label = LABELS.getValue(pkg)
            val reply = if (pkg == YOUTUBE) "Ieškau YouTube: $query." else "Paleidžiu $query per $label."
            return PhoneControl.Result(reply) { control.launch(intent, label) }
        }
        if (app == "spotify") {
            return PhoneControl.Result("Telefone neradau Spotify.")
        }
        val web = Intent(Intent.ACTION_VIEW, Uri.parse("https://www.youtube.com/results?search_query=" + Uri.encode(query)))
        return PhoneControl.Result("Atidarau YouTube paiešką: $query.") { control.launch(web, "YouTube") }
    }

    private fun installed(pkg: String) = context.packageManager.getLaunchIntentForPackage(pkg) != null

    // ---------- Baterija, navigacija ----------

    private fun battery(): String {
        val (level, charging) = PhoneFinder.battery(context) ?: return "Nepavyko sužinoti baterijos."
        val pct = "$level ${PhoneTools.plural(level.toLong(), "procentas", "procentai", "procentų")}"
        return "Telefono baterija $pct${if (charging) ", kraunasi" else ""}."
    }

    private fun navigate(destination: String): PhoneControl.Result {
        val maps = Intent(Intent.ACTION_VIEW, Uri.parse("google.navigation:q=" + Uri.encode(destination)))
            .setPackage(MAPS)
        val intent = if (maps.resolveActivity(context.packageManager) != null) maps
        else Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(destination)))
        if (intent.resolveActivity(context.packageManager) == null) return PhoneControl.Result("Telefone neradau žemėlapių programos.")
        return PhoneControl.Result("Įjungiu navigaciją: $destination.") { control.launch(intent, "navigacija") }
    }

    // ---------- Tyrimas Claude programėlėje ----------

    /**
     * Ilgas tyrimas Claude programėlėje (jūsų Claude prenumerata): Jarvis atidaro ją su įrašytu klausimu,
     * atsakymą skaitote ten. Jei programėlės nėra – claude.ai naršyklėje. Klausimas dar nukopijuojamas,
     * kad, jei programėlė jo neįrašytų, užtektų įklijuoti.
     */
    private fun research(query: String): PhoneControl.Result {
        runCatching {
            val cm = context.getSystemService(android.content.ClipboardManager::class.java)
            cm.setPrimaryClip(android.content.ClipData.newPlainText("Jarvis", query))
        }
        val share = Intent(Intent.ACTION_SEND).setType("text/plain").setPackage(CLAUDE)
            .putExtra(Intent.EXTRA_TEXT, query)
        if (installed(CLAUDE) && share.resolveActivity(context.packageManager) != null) {
            return PhoneControl.Result("Atidarau Claude su klausimu. Atsakymą rasite programėlėje.") {
                control.launch(share, "Claude")
            }
        }
        val web = Intent(Intent.ACTION_VIEW, Uri.parse("https://claude.ai/new?q=" + Uri.encode(query)))
        return PhoneControl.Result("Atidarau Claude naršyklėje su klausimu.") { control.launch(web, "Claude") }
    }

    // ---------- Kalendorius ----------

    private data class Event(val title: String, val begin: LocalDateTime, val allDay: Boolean)

    private fun calendar(range: ExtraCommand.Calendar.Range): String {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != PackageManager.PERMISSION_GRANTED) {
            return "Neturiu leidimo matyti kalendoriaus. Jarvis nustatymuose, skiltyje „Telefono valdymas“, paspauskite „Leisti“."
        }
        val now = LocalDateTime.now()
        val today = now.toLocalDate()
        return when (range) {
            ExtraCommand.Calendar.Range.TODAY -> day(today, "Šiandien")
            ExtraCommand.Calendar.Range.TOMORROW -> day(today.plusDays(1), "Rytoj")
            ExtraCommand.Calendar.Range.WEEK -> {
                val events = events(today, today.plusDays(7)).filter { it.allDay || it.begin.isAfter(now) }
                if (events.isEmpty()) "Šią savaitę kalendoriuje nieko nėra."
                else "Šią savaitę: " + events.take(8).joinToString("; ") { e ->
                    val whenText = if (e.allDay) ExtraCommands.describeWhen(e.begin, now).substringBeforeLast(' ')
                    else ExtraCommands.describeWhen(e.begin, now)
                    "$whenText ${e.title}"
                } + "."
            }
            ExtraCommand.Calendar.Range.NEXT -> {
                val next = events(today, today.plusDays(30)).firstOrNull { !it.allDay && it.begin.isAfter(now) }
                    ?: return "Artimiausią mėnesį susitikimų nėra."
                "Kitas: ${ExtraCommands.describeWhen(next.begin, now)} ${next.title}."
            }
        }
    }

    private fun day(date: LocalDate, label: String): String {
        val events = events(date, date.plusDays(1))
        if (events.isEmpty()) return "$label kalendoriuje nieko nėra."
        return "$label kalendoriuje: " + events.take(6).joinToString("; ") { e ->
            if (e.allDay) "visą dieną ${e.title}" else "%d:%02d %s".format(e.begin.hour, e.begin.minute, e.title)
        } + "."
    }

    /** Telefono kalendorių (Google, Samsung) įvykiai nuo [from] iki [to] (neįskaitant). */
    private fun events(from: LocalDate, to: LocalDate): List<Event> {
        val zone = ZoneId.systemDefault()
        val start = from.atStartOfDay(zone).toInstant().toEpochMilli()
        val end = to.atStartOfDay(zone).toInstant().toEpochMilli()
        val out = ArrayList<Event>()
        CalendarContract.Instances.query(
            context.contentResolver,
            arrayOf(
                CalendarContract.Instances.TITLE,
                CalendarContract.Instances.BEGIN,
                CalendarContract.Instances.ALL_DAY,
                CalendarContract.Instances.VISIBLE,
            ),
            start, end,
        )?.use { c ->
            while (c.moveToNext()) {
                if (c.getInt(3) == 0) continue
                val title = c.getString(0)?.trim().orEmpty().ifEmpty { "be pavadinimo" }
                val allDay = c.getInt(2) == 1
                // Visos dienos įvykiai saugomi UTC vidurnaktį
                val begin = LocalDateTime.ofInstant(Instant.ofEpochMilli(c.getLong(1)), if (allDay) ZoneOffset.UTC else zone)
                if (allDay && (begin.toLocalDate().isBefore(from) || !begin.toLocalDate().isBefore(to))) continue
                out.add(Event(title, begin, allDay))
            }
        }
        return out.sortedWith(compareBy({ it.begin.toLocalDate() }, { !it.allDay }, { it.begin }))
    }

    // ---------- Rytinė santrauka ----------

    private fun morning(): String {
        val now = LocalDateTime.now()
        val parts = ArrayList<String>()
        parts.add("Labas rytas. Šiandien ${PhoneTools.WEEKDAYS[now.dayOfWeek.value - 1]}, " +
            "${MONTHS[now.monthValue - 1]} ${now.dayOfMonth} diena.")
        parts.add(tools.weather("", "now"))
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) == PackageManager.PERMISSION_GRANTED) {
            runCatching { day(now.toLocalDate(), "Šiandien") }.getOrNull()?.let(parts::add)
        }
        val endOfDay = now.toLocalDate().plusDays(1).atStartOfDay(ZoneId.systemDefault()).toInstant().toEpochMilli()
        val todays = Reminders.upcoming(context).filter { it.at < endOfDay && !it.timer }
        if (todays.isNotEmpty()) parts.add("Priminimai: " + Reminders.describe(todays, now))
        return parts.joinToString(" ")
    }

    // ---------- AI įrankiai ----------

    override fun run(name: String, args: JSONObject): String? = try {
        when (name) {
            "set_reminder" -> {
                val at = try {
                    LocalDateTime.parse(args.optString("datetime").trim().take(16))
                } catch (e: DateTimeParseException) {
                    null
                }
                if (at == null) "Netinkamas laikas: reikia YYYY-MM-DDTHH:MM." else remindAt(at, args.optString("text"))
            }
            "list_reminders" -> Reminders.describe(Reminders.upcoming(context))
            "cancel_reminders" -> cancel(args.optBoolean("all"), false)
            "calendar" -> calendar(
                when (args.optString("range")) {
                    "tomorrow" -> ExtraCommand.Calendar.Range.TOMORROW
                    "week" -> ExtraCommand.Calendar.Range.WEEK
                    "next" -> ExtraCommand.Calendar.Range.NEXT
                    else -> ExtraCommand.Calendar.Range.TODAY
                },
            )
            "phone_battery" -> battery()
            "media_control" -> runNow(
                media(
                    when (args.optString("action")) {
                        "pause" -> ExtraCommand.Media.Action.PAUSE
                        "next" -> ExtraCommand.Media.Action.NEXT
                        "previous" -> ExtraCommand.Media.Action.PREVIOUS
                        else -> ExtraCommand.Media.Action.PLAY
                    },
                ),
            )
            "play_music" -> runNow(
                playMusic(args.optString("query"), args.optString("app").takeIf { it == "spotify" || it == "youtube" }),
            )
            "navigate" -> runNow(navigate(args.optString("destination")))
            "set_alarm" -> {
                val h = args.optInt("hour", -1)
                val m = args.optInt("minute", 0)
                if (h !in 0..23 || m !in 0..59) "Netinkamas laikas." else runNow(control.alarm(h, m))
            }
            "open_app" -> control.openApp(args.optString("name"), true)?.let(::runNow) ?: "Programos neradau."
            "add_note" -> PhoneNotes.handle(prefs, "užsirašyk ${args.optString("text")}") ?: "Nepavyko užsirašyti."
            "add_to_list" -> {
                val list = args.optString("list").ifBlank { NotesCommands.DEFAULT_LIST }
                val items = args.optJSONArray("items") ?: JSONArray()
                val names = (0 until items.length()).map { items.optString(it) }.filter { it.isNotBlank() }
                if (names.isEmpty()) "Nepasakyta, ką įrašyti."
                else {
                    PhoneNotes.queue(prefs, JSONObject().put("op", "list_add").put("list", list).put("items", JSONArray(names)))
                    "Įrašiau į $list sąrašą: ${NotesCommands.join(names)}."
                }
            }
            "read_list" -> {
                val list = args.optString("list").ifBlank { NotesCommands.DEFAULT_LIST }
                val found = PhoneNotes.lists(prefs).firstOrNull { NotesCommands.key(it.name) == NotesCommands.key(list) }
                val open = found?.items?.filter { !it.done }?.map { it.text }.orEmpty()
                if (open.isEmpty()) "Sąrašas „$list“ tuščias." else "Sąraše „$list“: ${NotesCommands.join(open)}."
            }
            "read_notes" -> PhoneNotes.notes(prefs).reversed().take(5).joinToString("; ") { it.text }.ifEmpty { "Užrašų nėra." }
            "research_in_claude" -> runNow(research(args.optString("query")))
            "remember" -> PhoneMemory.remember(prefs, args.optString("fact"))
            "forget" -> PhoneMemory.forget(prefs, args.optString("fact"))
            else -> null
        }
    } catch (e: SecurityException) {
        "Neturiu leidimo: vartotojas turi jį duoti Jarvis nustatymuose."
    } catch (e: Exception) {
        Log.e(TAG, "tool $name", e)
        "Nepavyko: ${e.message ?: "klaida"}."
    }

    /** AI įrankiui veiksmas atliekamas iškart (atsakymą AI pasakys pats). */
    private fun runNow(r: PhoneControl.Result): String {
        r.afterSpeech?.invoke()
        return r.reply.ifBlank { "Atlikta." }
    }

    companion object {
        private const val TAG = "JarvisExtras"
        const val SPOTIFY = "com.spotify.music"
        const val YOUTUBE = "com.google.android.youtube"
        const val YT_MUSIC = "com.google.android.apps.youtube.music"
        const val MAPS = "com.google.android.apps.maps"
        const val CLAUDE = "com.anthropic.claude"
        private val LABELS = mapOf(SPOTIFY to "Spotify", YOUTUBE to "YouTube", YT_MUSIC to "YouTube Music")
        private val MONTHS = listOf(
            "sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio",
            "liepos", "rugpjūčio", "rugsėjo", "spalio", "lapkričio", "gruodžio",
        )
    }
}
