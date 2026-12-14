package lt.jarvis.android

import org.json.JSONArray
import org.json.JSONObject

/** Užrašų ir sąrašų komanda balsu, kai kompiuteris nepasiekiamas. */
sealed class NotesCommand {
    data class AddNote(val text: String) : NotesCommand()
    data class AddItems(val list: String, val items: List<String>) : NotesCommand()
    data class RemoveItems(val list: String, val items: List<String>) : NotesCommand()
    data class Show(val list: String) : NotesCommand()
    object ReadNotes : NotesCommand()
}

/**
 * Pagrindinės užrašų frazės telefone (tos pačios kaip kompiuterio jarvis/notes.py, tik paprastesnės).
 * Kai kompiuteris įjungtas, viską supranta jis.
 */
object NotesCommands {
    const val DEFAULT_LIST = "pirkinių"
    private val FILLER = setOf("jarvis", "jarvi", "dzarvis", "hey", "prasau", "gal", "gali", "galetum", "nu", "ok", "o",
        "a", "tai", "pone")
    private val NOTE_VERBS = setOf("uzsirasyk", "uzrasyk", "pasizymek", "uzsizymek", "uzfiksuok")
    private val ADD = setOf("pridek", "idek", "irasyk", "uzrasyk", "uzsirasyk", "itrauk", "prirasyk", "rasyk", "ikelk")
    private val REMOVE = setOf("isbrauk", "istrink", "ismesk", "isimk", "pasalink", "nubrauk", "panaikink")
    private val BOUGHT = setOf("nupirkau", "nusipirkau", "nupirkom", "nupirkome")
    private val NOT_NAME = setOf("i", "is", "mano", "kas", "ka", "kokie", "musu", "sita", "si", "visa", "nauja", "kiek",
        "yra", "per", "ir", "perskaityk", "parodyk", "pasakyk", "sukurk") + ADD + REMOVE
    private val SKIP = setOf("i", "is", "mano", "musu", "sita", "si", "kad", "jog", "dar")
    private val ALIASES = mapOf("pirkimu" to "pirkiniu", "apsipirkimo" to "pirkiniu", "parduotuves" to "pirkiniu",
        "maisto" to "pirkiniu", "produktu" to "pirkiniu")

    /** Sąrašo raktas: „pirkinių“ ir „parduotuvės“ yra tas pats sąrašas. */
    fun key(name: String): String {
        val p = HomeCommands.plain(name.trim().split(Regex("\\s+")).firstOrNull().orEmpty()).ifEmpty { "pirkiniu" }
        return ALIASES[p] ?: p
    }

    private fun toks(text: String): List<Pair<String, String>> =
        text.replace(",", " ir ").replace(";", " ir ").split(Regex("\\s+"))
            .map { it.trim('.', '!', '?', ':', '„', '“', '"', '(', ')') }
            .map { it to HomeCommands.plain(it) }
            .filter { it.second.isNotEmpty() && it.second !in FILLER }
            .dropWhile { it.second == "ir" }

    fun split(toks: List<Pair<String, String>>): List<String> {
        val out = ArrayList<String>()
        val cur = ArrayList<String>()
        for ((orig, p) in toks) {
            if (p == "ir") {
                if (cur.isNotEmpty()) out.add(cur.joinToString(" "))
                cur.clear()
            } else if (p !in SKIP || cur.isNotEmpty()) {
                cur.add(orig)
            }
        }
        if (cur.isNotEmpty()) out.add(cur.joinToString(" "))
        return out.filter { it.isNotBlank() }
    }

    fun parse(text: String): NotesCommand? {
        val t = toks(text)
        if (t.isEmpty() || t.size > 25) return null
        val w = t.map { it.second }
        val at = w.indexOfFirst { it.startsWith("saras") }
        if (at >= 0) {
            val nameIdx = if (at > 0 && w[at - 1] !in NOT_NAME) at - 1 else -1
            val name = if (nameIdx >= 0) t[nameIdx].first.lowercase() else DEFAULT_LIST
            val rest = t.filterIndexed { i, _ -> i != at && i != nameIdx }
            val verb = rest.take(2).map { it.second }.firstOrNull { it in ADD || it in REMOVE }
            val body = rest.filter { it.second != verb && it.second !in setOf("i", "is", "mano", "musu", "sita", "si") }
            return when {
                verb == null -> if (nameIdx >= 0 || w.size <= 3) NotesCommand.Show(name) else null
                verb in REMOVE && split(body).isNotEmpty() -> NotesCommand.RemoveItems(name, split(body))
                verb in ADD && split(body).isNotEmpty() -> NotesCommand.AddItems(name, split(body))
                else -> NotesCommand.Show(name)
            }
        }
        if (w.size >= 2 && w[0] == "reikia" && w[1] == "nupirkti") {
            val items = split(t.drop(2))
            return if (items.isEmpty()) NotesCommand.Show(DEFAULT_LIST) else NotesCommand.AddItems(DEFAULT_LIST, items)
        }
        if (w == listOf("ka", "reikia", "nupirkti") || w == listOf("ka", "nupirkti")) return NotesCommand.Show(DEFAULT_LIST)
        if (w[0] in BOUGHT && w.size >= 2) return NotesCommand.RemoveItems(DEFAULT_LIST, split(t.drop(1)))
        if (w.size <= 4 && w.any { it.startsWith("uzras") } && w[0] in setOf("kokie", "perskaityk", "parodyk", "mano", "ka")) {
            return NotesCommand.ReadNotes
        }
        if (w[0] in NOTE_VERBS && w.size >= 2) {
            // Kableliai čia ne sąrašo skyrikliai: imamas originalus tekstas po veiksmažodžio
            val words = text.split(Regex("\\s+")).map { it.trim(',', '.', '!', '?', ':') }.filter { it.isNotEmpty() }
            val start = words.indexOfFirst { HomeCommands.plain(it) in NOTE_VERBS }
            val note = words.drop(start + 1).dropWhile { HomeCommands.plain(it) in setOf("kad", "jog", "man", "sau") }
            if (note.isNotEmpty()) return NotesCommand.AddNote(note.joinToString(" "))
        }
        return null
    }

    /** „pieną“ ~ „pienas“ ~ „pieno“. */
    fun same(a: String, b: String): Boolean {
        val x = HomeCommands.plain(a)
        val y = HomeCommands.plain(b)
        if (x == y) return true
        val n = minOf(x.length, y.length)
        if (n < 3) return false
        val common = x.zip(y).takeWhile { it.first == it.second }.size
        return common >= maxOf(3, maxOf(x.length, y.length) - 3, n - 2)
    }

    fun join(items: List<String>): String =
        if (items.size <= 1) items.joinToString("") else items.dropLast(1).joinToString(", ") + " ir " + items.last()
}

/** Vienas sąrašo dalykas telefone. */
data class NoteItem(val text: String, val done: Boolean)

data class NoteListView(val name: String, val items: List<NoteItem>)

data class NoteView(val id: Int, val text: String)

/**
 * Užrašai ir sąrašai telefone: kopija iš kompiuterio ir pakeitimai, kurie dar nenusiųsti.
 * Pakeitimas iškart pritaikomas kopijai (kad ekranas atsinaujintų), o kompiuteriui nusiunčiamas,
 * kai jis pasiekiamas. Taip sąrašas parduotuvėje veikia ir be ryšio.
 */
object PhoneNotes {

    @Synchronized
    fun lists(prefs: Prefs): List<NoteListView> {
        val arr = state(prefs).optJSONArray("lists") ?: JSONArray()
        return (0 until arr.length()).map { i ->
            val l = arr.getJSONObject(i)
            val items = l.optJSONArray("items") ?: JSONArray()
            NoteListView(l.optString("name"), (0 until items.length()).map { j ->
                val it = items.getJSONObject(j)
                NoteItem(it.optString("text"), it.optBoolean("done"))
            })
        }
    }

    @Synchronized
    fun notes(prefs: Prefs): List<NoteView> {
        val arr = state(prefs).optJSONArray("notes") ?: JSONArray()
        return (0 until arr.length()).map { arr.getJSONObject(it) }.map { NoteView(it.optInt("id"), it.optString("text")) }
    }

    @Synchronized
    fun pendingCount(prefs: Prefs): Int = runCatching { JSONArray(prefs.notesPending).length() }.getOrDefault(0)

    /** Užrašo pakeitimą: pritaiko kopijai ir įdeda į siuntimo eilę. */
    @Synchronized
    fun queue(prefs: Prefs, op: JSONObject) {
        val s = state(prefs)
        applyLocal(s, op)
        prefs.notesCache = s.toString()
        val pending = runCatching { JSONArray(prefs.notesPending) }.getOrDefault(JSONArray())
        if (pending.length() < 500) pending.put(op)
        prefs.notesPending = pending.toString()
    }

    /** Nusiunčia susikaupusius pakeitimus ir pasiima naujausią būseną. Klaida – bandysime vėliau. */
    fun sync(prefs: Prefs, api: JarvisApi) {
        val sent: Int
        val ops: JSONArray
        synchronized(this) {
            ops = runCatching { JSONArray(prefs.notesPending) }.getOrDefault(JSONArray())
            sent = ops.length()
        }
        val fresh = if (sent > 0) api.notesOps(ops) else api.notes()
        synchronized(this) {
            val pending = runCatching { JSONArray(prefs.notesPending) }.getOrDefault(JSONArray())
            val left = JSONArray()
            for (i in sent until pending.length()) left.put(pending.get(i))
            // Kol siuntėme, gal atsirado naujų pakeitimų: pritaikome juos naujai būsenai
            for (i in 0 until left.length()) applyLocal(fresh, left.getJSONObject(i))
            prefs.notesPending = left.toString()
            prefs.notesCache = fresh.toString()
        }
    }

    /** Komanda balsu be kompiuterio. @return atsakymas arba null, jei tai ne užrašų komanda. */
    fun handle(prefs: Prefs, text: String): String? {
        val later = " Kompiuteriui nusiųsiu, kai jis bus pasiekiamas."
        return when (val c = NotesCommands.parse(text) ?: return null) {
            is NotesCommand.AddNote -> {
                queue(prefs, JSONObject().put("op", "note_add").put("text", c.text))
                "Užsirašiau.$later"
            }
            is NotesCommand.AddItems -> {
                queue(prefs, JSONObject().put("op", "list_add").put("list", c.list).put("items", JSONArray(c.items)))
                "Įrašiau į ${c.list} sąrašą: ${NotesCommands.join(c.items)}."
            }
            is NotesCommand.RemoveItems -> {
                val list = lists(prefs).firstOrNull { NotesCommands.key(it.name) == NotesCommands.key(c.list) }
                val hits = c.items.mapNotNull { q -> list?.items?.firstOrNull { item -> sameItem(q, item.text) }?.text }
                if (hits.isEmpty()) return "${c.list.replaceFirstChar { it.uppercase() }} sąraše to neradau."
                queue(prefs, JSONObject().put("op", "list_remove").put("list", c.list).put("items", JSONArray(hits)))
                "Išbraukiau: ${NotesCommands.join(hits)}."
            }
            is NotesCommand.Show -> {
                val list = lists(prefs).firstOrNull { NotesCommands.key(it.name) == NotesCommands.key(c.list) }
                val open = list?.items?.filter { !it.done }?.map { it.text }.orEmpty()
                val name = c.list.replaceFirstChar { it.uppercase() }
                if (open.isEmpty()) "$name sąrašas tuščias." else "$name sąraše: ${NotesCommands.join(open)}."
            }
            NotesCommand.ReadNotes -> {
                val notes = notes(prefs).reversed().take(5).map { it.text.trimEnd('.') }
                if (notes.isEmpty()) "Užrašų nėra." else "Paskutiniai užrašai: ${notes.joinToString("; ")}."
            }
        }
    }

    private fun sameItem(query: String, item: String): Boolean {
        val q = query.split(Regex("\\s+")).filter { it.length > 1 }
        val words = item.split(Regex("\\s+"))
        return q.isNotEmpty() && q.all { a -> words.any { NotesCommands.same(a, it) } }
    }

    private fun state(prefs: Prefs): JSONObject = runCatching { JSONObject(prefs.notesCache) }.getOrDefault(JSONObject())

    private fun findList(s: JSONObject, name: String, create: Boolean): JSONObject? {
        val lists = s.optJSONArray("lists") ?: JSONArray().also { s.put("lists", it) }
        val key = NotesCommands.key(name)
        for (i in 0 until lists.length()) {
            val l = lists.getJSONObject(i)
            if (NotesCommands.key(l.optString("name")) == key) return l
        }
        if (!create) return null
        val display = if (key == "pirkiniu") NotesCommands.DEFAULT_LIST else name.trim().lowercase()
        return JSONObject().put("name", display).put("items", JSONArray()).also { lists.put(it) }
    }

    /** Ta pati logika kaip serverio Notes.apply, kad ekranas rodytų pakeitimą iš karto. */
    private fun applyLocal(s: JSONObject, op: JSONObject) {
        when (op.optString("op")) {
            "note_add" -> {
                val notes = s.optJSONArray("notes") ?: JSONArray().also { s.put("notes", it) }
                val text = op.optString("text").trim().replaceFirstChar { it.uppercase() }
                notes.put(JSONObject().put("id", 0).put("text", text))
            }
            "note_delete" -> {
                val notes = s.optJSONArray("notes") ?: return
                val keep = JSONArray()
                for (i in 0 until notes.length()) notes.getJSONObject(i).let { if (it.optInt("id") != op.optInt("id")) keep.put(it) }
                s.put("notes", keep)
            }
            "list_create" -> findList(s, op.optString("list"), true)
            "list_add" -> {
                val l = findList(s, op.optString("list"), true) ?: return
                val items = l.getJSONArray("items")
                val add = op.optJSONArray("items") ?: return
                for (i in 0 until add.length()) {
                    val text = add.getString(i).trim()
                    if (text.isEmpty()) continue
                    val same = (0 until items.length()).map { items.getJSONObject(it) }
                        .firstOrNull { HomeCommands.plain(it.optString("text")) == HomeCommands.plain(text) }
                    if (same != null) same.put("done", false) else items.put(JSONObject().put("text", text).put("done", false))
                }
            }
            "list_check" -> {
                val l = findList(s, op.optString("list"), false) ?: return
                val items = l.getJSONArray("items")
                (0 until items.length()).map { items.getJSONObject(it) }
                    .firstOrNull { it.optString("text") == op.optString("text") }
                    ?.put("done", op.optBoolean("done", true))
            }
            "list_remove", "list_clear_done" -> {
                val l = findList(s, op.optString("list"), false) ?: return
                val items = l.getJSONArray("items")
                val remove = op.optJSONArray("items")?.let { a -> (0 until a.length()).map { a.getString(it) }.toSet() }.orEmpty()
                val keep = JSONArray()
                for (i in 0 until items.length()) {
                    val it = items.getJSONObject(i)
                    val drop = if (op.optString("op") == "list_remove") it.optString("text") in remove else it.optBoolean("done")
                    if (!drop) keep.put(it)
                }
                l.put("items", keep)
            }
        }
    }
}
