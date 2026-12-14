package lt.jarvis.android

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.LocalDateTime
import kotlin.math.abs
import kotlin.math.roundToInt

/** Laikmačiai, kuriuos skaičiuoja fono paslauga (ji ir pasako, kai laikas baigiasi). */
fun interface TimerScheduler {
    fun schedule(seconds: Long, label: String)
}

/**
 * Telefono įrankiai, kuriems nereikia jokio rakto: laikas, data, orai (Open-Meteo, nemokama),
 * laikmačiai ir priminimai. Paprastas komandas atpažįsta pats, sudėtingesnes kviečia Gemini.
 */
class PhoneTools(private val prefs: Prefs, private val timers: TimerScheduler) {

    /** Atsakymas be AI, jei komanda paprasta. Kitaip null. */
    fun quickAnswer(text: String, now: LocalDateTime = LocalDateTime.now()): String? {
        val t = text.lowercase()
        if (("kiek" in t && "valand" in t && " po " !in " $t ") || "koks laikas" in t || "kiek laiko" in t) {
            return "Dabar %d:%02d.".format(now.hour, now.minute)
        }
        if ("kokia" in t && ("diena" in t || "data" in t || "šiandien" in t)) {
            return "Šiandien ${WEEKDAYS[now.dayOfWeek.value - 1]}, ${MONTHS[now.monthValue - 1]} ${now.dayOfMonth} diena."
        }
        parseTimer(t)?.let { (seconds, label) -> return setTimer(seconds, label) }
        // Su AI raktu orus atsako AI (supranta ir „orai Kaune“), be jo – nustatymuose nurodytas miestas
        if (!prefs.hasGeminiKey && !prefs.hasClaudeKey && WEATHER.containsMatchIn(t)) {
            val day = when {
                "poryt" in t -> "day_after"
                "rytoj" in t -> "tomorrow"
                else -> "now"
            }
            return weather("", day)
        }
        return null
    }

    fun setTimer(seconds: Long, label: String): String {
        if (seconds <= 0) return "Nesupratau, po kiek laiko priminti."
        timers.schedule(seconds, label)
        val minutes = (seconds + 30) / 60
        val span = when {
            seconds < 60 -> "$seconds ${plural(seconds, "sekundės", "sekundžių", "sekundžių")}"
            minutes % 60 == 0L -> "${minutes / 60} ${plural(minutes / 60, "valandos", "valandų", "valandų")}"
            else -> "$minutes ${plural(minutes, "minutės", "minučių", "minučių")}"
        }
        return if (label.isBlank()) "Gerai, laikmatis po $span." else "Gerai, priminsiu po $span."
    }

    /** Orai iš Open-Meteo. @param day now, today, tomorrow, day_after. */
    fun weather(city: String, day: String): String {
        val name = city.trim().ifEmpty { prefs.city }
        return try {
            val place = getJson(
                "https://geocoding-api.open-meteo.com/v1/search?count=1&language=lt&format=json&name=" +
                    URLEncoder.encode(name, "UTF-8"),
            ).optJSONArray("results")?.optJSONObject(0) ?: return "Neradau vietovės „$name“."
            val data = getJson(
                "https://api.open-meteo.com/v1/forecast?latitude=${place.getDouble("latitude")}" +
                    "&longitude=${place.getDouble("longitude")}" +
                    "&current=temperature_2m,weather_code&daily=weather_code,temperature_2m_max," +
                    "temperature_2m_min,precipitation_probability_max&timezone=auto&forecast_days=3",
            )
            val idx = when (day) { "tomorrow" -> 1; "day_after" -> 2; else -> 0 }
            val daily = data.getJSONObject("daily")
            val lo = daily.getJSONArray("temperature_2m_min").getDouble(idx)
            val hi = daily.getJSONArray("temperature_2m_max").getDouble(idx)
            val code = daily.getJSONArray("weather_code").optInt(idx, -1)
            val rain = daily.optJSONArray("precipitation_probability_max")?.optInt(idx, 0) ?: 0
            val rainPart = if (rain > 0) ", kritulių tikimybė $rain ${plural(rain.toLong(), "procentas", "procentai", "procentų")}" else ""
            val span = if (lo.roundToInt() == hi.roundToInt()) degrees(hi) else "nuo ${temp(lo)} iki ${degrees(hi)}"
            val where = place.optString("name", name)
            when (idx) {
                0 -> {
                    val cur = data.optJSONObject("current")
                    val now = cur?.let {
                        val desc = WMO[it.optInt("weather_code", -1)]?.let { d -> ", $d" }.orEmpty()
                        "$where dabar ${degrees(it.getDouble("temperature_2m"))}$desc. "
                    }.orEmpty()
                    "${now}Šiandien $span$rainPart."
                }
                else -> {
                    val desc = WMO[code]?.let { ", $it" }.orEmpty()
                    "${if (idx == 1) "Rytoj" else "Poryt"} $where $span$desc$rainPart."
                }
            }
        } catch (e: IOException) {
            "Nepavyko gauti orų. Ar telefone yra internetas?"
        } catch (e: org.json.JSONException) {
            "Orų prognozė nepilna, pabandykite vėliau."
        }
    }

    private fun getJson(url: String): JSONObject {
        val conn = URL(url).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 8_000
            conn.readTimeout = 10_000
            if (conn.responseCode !in 200..299) throw IOException("HTTP ${conn.responseCode}")
            return JSONObject(conn.inputStream.use { String(it.readBytes()) })
        } finally {
            conn.disconnect()
        }
    }

    companion object {
        val WEEKDAYS = listOf(
            "pirmadienis", "antradienis", "trečiadienis", "ketvirtadienis", "penktadienis", "šeštadienis", "sekmadienis",
        )
        private val MONTHS = listOf(
            "sausio", "vasario", "kovo", "balandžio", "gegužės", "birželio",
            "liepos", "rugpjūčio", "rugsėjo", "spalio", "lapkričio", "gruodžio",
        )
        private val WEATHER = Regex("\\b(oras|orai|orų|orus|temperatūr|lis\\b|lyja|sninga)")
        private val WMO = mapOf(
            0 to "giedra", 1 to "daugiausia giedra", 2 to "nedidelis debesuotumas", 3 to "debesuota",
            45 to "rūkas", 48 to "rūkas", 51 to "silpna dulksna", 53 to "dulksna", 55 to "stipri dulksna",
            56 to "lijundra", 57 to "lijundra", 61 to "silpnas lietus", 63 to "lietus", 65 to "smarkus lietus",
            66 to "lijundra", 67 to "lijundra", 71 to "silpnas sniegas", 73 to "sninga", 75 to "smarkus sniegas",
            77 to "sniego kruopos", 80 to "trumpas lietus", 81 to "lietaus prausmai", 82 to "smarkūs lietaus prausmai",
            85 to "trumpas sniegas", 86 to "smarkus sniegas", 95 to "perkūnija", 96 to "perkūnija su kruša",
            99 to "perkūnija su kruša",
        )
        private val NUMBER_WORDS = listOf(
            "vienuolik" to 11, "dvylik" to 12, "trylik" to 13, "keturiolik" to 14, "penkiolik" to 15,
            "šešiolik" to 16, "septyniolik" to 17, "aštuoniolik" to 18, "devyniolik" to 19,
            "dvidešimt" to 20, "trisdešimt" to 30, "keturiasdešimt" to 40, "penkiasdešimt" to 50,
            "vien" to 1, "dviej" to 2, "dvi" to 2, "du" to 2, "trij" to 3, "tris" to 3, "tri" to 3,
            "keturi" to 4, "keturių" to 4, "penki" to 5, "penkių" to 5, "šeši" to 6, "šešių" to 6,
            "septyni" to 7, "septynių" to 7, "aštuoni" to 8, "aštuonių" to 8, "devyni" to 9, "devynių" to 9,
            "dešimt" to 10,
        )
        private val TIMER = Regex(
            "(?:po|laikmat\\S*|nustatyk\\S*|priminti|primink)\\D{0,25}?(\\d+|[a-zšžčėęįųū]+)\\s*" +
                "(sek\\S*|min\\S*|val\\S*)",
        )

        /** „Priminti po 20 minučių išjungti orkaitę“ -> (1200 s, „išjungti orkaitę“). */
        fun parseTimer(text: String): Pair<Long, String>? {
            val t = text.lowercase()
            if ("pusvaland" in t && ("po" in t || "laikmat" in t)) {
                return 1800L to labelAfter(t, t.indexOf("pusvaland").let { t.indexOf(' ', it).takeIf { i -> i > 0 } ?: t.length })
            }
            val m = TIMER.find(t) ?: return null
            val raw = m.groupValues[1]
            val n = raw.toLongOrNull() ?: NUMBER_WORDS.firstOrNull { raw.startsWith(it.first) }?.second?.toLong()
                ?: if (raw.startsWith("minut") || raw.startsWith("valand")) 1L else return null
            val unit = m.groupValues[2]
            val seconds = when {
                unit.startsWith("sek") -> n
                unit.startsWith("val") -> n * 3600
                else -> n * 60
            }
            val isReminder = "primin" in t || "primink" in t
            return seconds to if (isReminder) labelAfter(t, m.range.last + 1) else ""
        }

        private fun labelAfter(t: String, from: Int) =
            t.substring(from.coerceAtMost(t.length)).trim().trimStart(',', '.', ' ')
                .replace(Regex("^(primink\\S*|priminti)\\s+(man\\s+)?"), "")
                .trim().trimEnd('.', '!')

        fun plural(n: Long, one: String, few: String, many: String): String {
            val a = abs(n)
            return when {
                a % 10 == 1L && a % 100 != 11L -> one
                a % 10 in 2..9 && a % 100 !in 12..19 -> few
                else -> many
            }
        }

        fun degrees(t: Double): String {
            val n = t.roundToInt()
            val sign = if (n < 0) "minus " else ""
            return "$sign${abs(n)} ${plural(n.toLong(), "laipsnis", "laipsniai", "laipsnių")}"
        }

        fun temp(t: Double): String {
            val n = t.roundToInt()
            return if (n < 0) "minus ${abs(n)}" else n.toString()
        }
    }
}
