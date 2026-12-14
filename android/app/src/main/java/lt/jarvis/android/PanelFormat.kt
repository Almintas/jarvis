package lt.jarvis.android

import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId

/** Kaip skydelis gavo duomenis. */
enum class PanelMode {
    /** Per kompiuterį (namie arba iš bet kur per Tailscale): veikia viskas. */
    LAPTOP,

    /** Kompiuteris nepasiekiamas, bet telefonas namų Wi-Fi: siurblys ir televizorius valdomi tiesiogiai. */
    LOCAL,

    /** Nei kompiuterio, nei namų tinklo: rodoma paskutinė žinoma būsena. */
    AWAY,
}

/** Valdymo skydelio tekstai (be Android, kad būtų galima patikrinti testais). */
object PanelFormat {
    private val MONTHS = listOf("saus.", "vas.", "kov.", "bal.", "geg.", "birž.", "liep.", "rugpj.", "rugs.", "spal.",
        "lapkr.", "gruod.")

    fun modeText(mode: PanelMode, cacheAgeMin: Long?): String = when (mode) {
        PanelMode.LAPTOP -> "Prisijungta per kompiuterį. Veikia viskas."
        PanelMode.LOCAL -> "Kompiuteris išjungtas. Siurblys ir televizorius valdomi tiesiai per namų Wi-Fi" +
            (cacheAgeMin?.let { ", kita – paskutinė žinoma būsena (${age(it)})." } ?: ".")
        PanelMode.AWAY -> "Kompiuteris nepasiekiamas, o tu ne namie. " +
            (cacheAgeMin?.let { "Rodoma paskutinė žinoma būsena (${age(it)})." } ?: "Duomenų dar nėra.")
    }

    fun age(minutes: Long): String = when {
        minutes < 1 -> "ką tik"
        minutes < 60 -> "prieš $minutes min."
        minutes < 48 * 60 -> "prieš ${minutes / 60} val."
        else -> "prieš ${minutes / (24 * 60)} d."
    }

    /** Priminimo laikas: „14:30“ (šiandien), „rytoj 9:00“, „gruod. 20 d. 9:00“. */
    fun due(iso: String, today: LocalDate = LocalDate.now(), zone: ZoneId = ZoneId.systemDefault()): String {
        val t = runCatching { OffsetDateTime.parse(iso).atZoneSameInstant(zone) }.getOrNull() ?: return iso
        val time = "%d:%02d".format(t.hour, t.minute)
        val date = t.toLocalDate()
        return when (date) {
            today -> time
            today.plusDays(1) -> "rytoj $time"
            today.plusDays(2) -> "poryt $time"
            else -> "${MONTHS[date.monthValue - 1]} ${date.dayOfMonth} d. $time"
        }
    }

    /** Laisva vieta diske: „C: 120 GB laisva iš 512 GB“. Baitai. */
    fun disk(drive: String, free: Long, total: Long): String = "$drive: ${gb(free)} laisva iš ${gb(total)}"

    fun gb(bytes: Long): String {
        val g = bytes / 1_000_000_000.0
        return if (g >= 10) "%.0f GB".format(g) else "%.1f GB".format(g).replace('.', ',')
    }

    /** Kompiuterio apkrova vienoje eilutėje; trūkstamos reikšmės praleidžiamos. */
    fun load(cpu: Double?, ram: Double?, cpuTemp: Double?, gpuTemp: Double?): String = listOfNotNull(
        cpu?.let { "CPU ${it.toInt()}%" },
        ram?.let { "RAM ${it.toInt()}%" },
        cpuTemp?.let { "CPU ${it.toInt()}°C" },
        gpuTemp?.let { "GPU ${it.toInt()}°C" },
    ).joinToString(" · ").ifEmpty { "Matavimų nėra" }
}
