package lt.jarvis.android

/**
 * Telefono komandų atpažinimas be Android: „paskambink mamai“, „parašyk Jonui žinutę, kad vėluosiu“,
 * „įjunk žibintuvėlį“, „kiek baterijos“ ir kontakto paieška pagal linksniuotą vardą („mamai“ -> „Mama“).
 * Vykdo PhoneActions. Ta pati logika kaip serverio jarvis/phone.py.
 */
data class PhoneContact(val name: String, val number: String)

sealed class ContactMatch {
    data class Found(val contact: PhoneContact) : ContactMatch()
    data class Ambiguous(val names: List<String>) : ContactMatch()
    object None : ContactMatch()
}

sealed class PhoneCommand {
    data class Call(val contactWords: List<String>) : PhoneCommand()
    data class CallNumber(val number: String) : PhoneCommand()
    data class Sms(val contactWords: List<String>, val message: String) : PhoneCommand()
    data class Torch(val on: Boolean?) : PhoneCommand()
    object Battery : PhoneCommand()
}

class PhoneWord(val original: String, val plain: String)

object PhoneCommands {
    private val FILLER = setOf("jarvis", "jarvi", "dzarvis", "hey", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a")
    private val CALL_VERBS = setOf(
        "paskambink", "skambink", "paskambinkite", "skambinkite", "surink", "paskambinti", "skambinti", "perskambink",
    )
    private val SMS_VERBS = setOf("parasyk", "nusiusk", "siusk", "issiusk", "parasykite", "nusiuskite")
    private val SMS_WORDS = setOf("zinute", "zinutes", "zinuciu", "sms", "smsa", "smska", "zinutele")
    private val TORCH_WORDS = listOf("zibintuvel", "fakel", "blykst", "zibintuv")
    private val TORCH_ON = setOf("ijunk", "uzdek", "ijungti")
    private val TORCH_OFF = setOf("isjunk", "uzgesink", "isjungti")
    private val BATTERY_WORDS = listOf("baterij", "akumuliator")
    private val PHONE_WORDS = setOf("telefono", "telefone", "telefonas", "telefonui")
    val YES = setOf("taip", "siusk", "issiusk", "gerai", "jo", "patvirtinu", "aha", "taigi")
    val NO = setOf("ne", "atsauk", "nesiusk", "nereikia", "nebereikia", "stop")
    private val SKIP_BEFORE_CONTACT = setOf("i", "per", "man", "mano", "telefonu", "telefona", "dabar")
    private val SPLIT = setOf("kad", "jog")
    // Galūnės nuo ilgiausios: „Jonui“ -> jon, „Pauliui“ -> paul, „Eglei“ -> egl, „mamytei“ -> mamyt
    private val ENDINGS = listOf(
        "iui", "ius", "iai", "ei", "ui", "ai", "as", "is", "ys", "us", "ui", "ia", "e", "a", "i", "u", "y", "o",
    )

    fun plain(word: String): String {
        val n = java.text.Normalizer.normalize(word.lowercase(), java.text.Normalizer.Form.NFD)
        return n.filter { it.isLetterOrDigit() && Character.getType(it) != Character.NON_SPACING_MARK.toInt() }
    }

    fun words(text: String): List<PhoneWord> {
        val all = text.split(Regex("\\s+"))
            .map { PhoneWord(it.trim(',', '.', '!', '?', ':', ';', '„', '“', '"', '\''), plain(it)) }
            .filter { it.plain.isNotEmpty() }
        return all.dropWhile { it.plain in FILLER }
    }

    /** Komandos atpažinimas (be Android): naudojamas ir testams. */
    fun parse(text: String): PhoneCommand? {
        val words = words(text)
        if (words.isEmpty()) return null
        val first = words.first().plain
        val plains = words.map { it.plain }

        if (first in CALL_VERBS && words.size >= 2) {
            val rest = words.drop(1).filter { it.plain !in SKIP_BEFORE_CONTACT }
            val digits = text.filter { it.isDigit() || it == '+' }
            if (digits.count { it.isDigit() } >= 3) return PhoneCommand.CallNumber(digits)
            if (rest.isEmpty()) return null
            return PhoneCommand.Call(rest.take(3).map { it.plain })
        }
        if (first in SMS_VERBS && plains.any { it in SMS_WORDS }) {
            val rest = words.drop(1).filter { it.plain !in SMS_WORDS && it.plain !in SKIP_BEFORE_CONTACT }
            // „parašyk mamai žinutę, kad vėluosiu“ / „parašyk žinutę mamai: vėluosiu“
            val colon = text.indexOf(':')
            val split = rest.indexOfFirst { it.plain in SPLIT }
            val (who, what) = when {
                split >= 0 -> rest.take(split) to rest.drop(split + 1).joinToString(" ") { it.original }
                colon >= 0 -> {
                    val after = text.substring(colon + 1).trim()
                    val afterWords = words(after).size
                    rest.dropLast(afterWords) to after
                }
                else -> rest.take(1) to rest.drop(1).joinToString(" ") { it.original }
            }
            val message = what.trim().trimEnd('.', '!').replaceFirstChar { it.uppercase() }
            return PhoneCommand.Sms(who.take(3).map { it.plain }, message)
        }
        if (plains.any { w -> TORCH_WORDS.any { w.startsWith(it) } }) {
            return when {
                first in TORCH_ON -> PhoneCommand.Torch(true)
                first in TORCH_OFF -> PhoneCommand.Torch(false)
                words.size == 1 -> PhoneCommand.Torch(null)
                else -> null
            }
        }
        if (plains.any { w -> BATTERY_WORDS.any { w.startsWith(it) } } && words.size <= 5 &&
            ("kiek" in plains || plains.any { it in PHONE_WORDS })
        ) {
            return PhoneCommand.Battery
        }
        return null
    }

    fun stem(word: String): String {
        var w = plain(word)
        for (e in ENDINGS) {
            if (w.endsWith(e) && w.length - e.length >= 2) {
                w = w.dropLast(e.length)
                break
            }
        }
        // Priebalsių kaita linksniuojant: tėtis -> tėčiui, Gedgaudas -> Gedgaudžiui
        if (w.endsWith("dz")) w = w.dropLast(2) + "d"
        if (w.endsWith("c")) w = w.dropLast(1) + "t"
        return w
    }

    /** „Linai“ – Lina, ne Linas; „Linui“ – Linas. Naudininko galūnė rodo giminę. */
    private fun genderPenalty(spoken: String, name: String): Double {
        val feminine = spoken.endsWith("ai") || spoken.endsWith("ei")
        val masculine = spoken.endsWith("ui")
        val nameMasculine = name.endsWith("s")
        return if ((feminine && nameMasculine) || (masculine && !nameMasculine)) 0.06 else 0.0
    }

    private fun similarity(a: String, b: String): Double {
        if (a == b) return 1.0
        val (short, long) = if (a.length <= b.length) a to b else b to a
        if (short.length >= 3 && long.startsWith(short)) return 0.9
        val d = levenshtein(a, b)
        return 1.0 - d.toDouble() / maxOf(a.length, b.length)
    }

    private fun levenshtein(a: String, b: String): Int {
        var prev = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            val cur = IntArray(b.length + 1)
            cur[0] = i
            for (j in 1..b.length) {
                cur[j] = minOf(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + if (a[i - 1] == b[j - 1]) 0 else 1)
            }
            prev = cur
        }
        return prev[b.length]
    }

    /** Kontakto paieška pagal ištartus žodžius (naudinininkas „mamai“, „Jonui Petraičiui“). */
    fun bestContact(spoken: List<String>, contacts: List<PhoneContact>): ContactMatch {
        val plains = spoken.map { plain(it) }.filter { it.isNotEmpty() }
        val stems = plains.map { stem(it) }
        if (stems.isEmpty() || contacts.isEmpty()) return ContactMatch.None
        val scored = contacts.map { c ->
            val names = c.name.split(Regex("\\s+")).map { plain(it) }.filter { it.isNotEmpty() }
            var best = 0.0
            for (n in stems.size downTo 1) {
                val s = (0 until n).map { i ->
                    names.maxOfOrNull { name -> similarity(stems[i], stem(name)) - genderPenalty(plains[i], name) } ?: 0.0
                }.average()
                // Pirmenybė, kai sutampa daugiau žodžių
                best = maxOf(best, s - (stems.size - n) * 0.05)
            }
            c to best
        }.filter { it.second >= 0.75 }.sortedByDescending { it.second }
        if (scored.isEmpty()) return ContactMatch.None
        val top = scored.first()
        val close = scored.filter { top.second - it.second < 0.05 }.distinctBy { it.first.number }
        if (close.size > 1) return ContactMatch.Ambiguous(close.take(3).map { it.first.name })
        return ContactMatch.Found(top.first)
    }

    /** „+37061234567“ -> skaitmenys po vieną, kad balsas nesakytų milijardų. */
    fun spellNumber(number: String) = number.filter { it.isDigit() }.toList().joinToString(" ")
}
