package lt.jarvis.android

/**
 * Tarimo žodynas telefone (tas pats, kaip kompiuterio jarvis/voice/pronunciation.py): angliški pavadinimai,
 * kuriuos lietuviškas balsas skaito raidėmis, prieš įgarsinimą pakeičiami užrašu, kurį jis taria teisingai
 * („Raid“ -> „Reid“, „YouTube'e“ -> „Jutūb'e“). Galioja tik lietuviškam balsui.
 */
object Pronunciation {
    val DEFAULTS: Map<String, String> = linkedMapOf(
        "Raid" to "Reid",
        "YouTube" to "Jutūb",
        "Spotify" to "Spotifai",
        "Netflix" to "Netfliks",
        "Chrome" to "Kroum",
        "Google" to "Gūgl",
        "Windows" to "Vindous",
        "Discord" to "Diskord",
        "Steam" to "Stym",
        "WhatsApp" to "Vatsap",
        "iPhone" to "Aifon",
        "WiFi" to "vaifai",
        "Wi-Fi" to "vaifai",
        "OK" to "okei",
    )

    private val map = DEFAULTS.mapKeys { it.key.lowercase() }

    // Ilgesni pirmi („Wi-Fi“ prieš „Wi“); keičiamas tik pats žodis, todėl galūnės lieka
    private val pattern = Regex(
        "(?<![\\p{L}\\p{N}_])(" +
            map.keys.sortedByDescending { it.length }.joinToString("|") { Regex.escape(it) } +
            ")(?![\\p{L}\\p{N}_])",
        RegexOption.IGNORE_CASE,
    )

    fun apply(text: String): String = pattern.replace(text) { map[it.groupValues[1].lowercase()] ?: it.value }
}
