package lt.jarvis.android.car

/** Standartiniai OBD-II (01 režimo) parametrai, kuriuos Jarvis skaito iš variklio bloko. */
object ObdPids {
    /** PID ir JSON laukas: kuras, aušinimo skystis, apsukos, greitis, įtampa, oro temperatūra, rida, klaidos. */
    val PIDS = listOf(0x01, 0x2F, 0x05, 0x0C, 0x0D, 0x42, 0x46, 0xA6)

    /** „41 <pid> <duomenys>“ -> (laukas, reikšmė). Neigiamas atsakymas (7F) ar nežinomas PID – null. */
    fun decode(r: ByteArray): Pair<String, Double>? {
        if (r.size < 3 || (r[0].toInt() and 0xFF) != 0x41) return null
        val a = r[2].toInt() and 0xFF
        val b = if (r.size > 3) r[3].toInt() and 0xFF else 0
        return when (r[1].toInt() and 0xFF) {
            0x01 -> "dtc_count" to (a and 0x7F).toDouble()
            0x2F -> "fuel_pct" to a * 100.0 / 255.0
            0x05 -> "coolant_c" to (a - 40).toDouble()
            0x0C -> if (r.size > 3) "rpm" to (a * 256 + b) / 4.0 else null
            0x0D -> "speed_kmh" to a.toDouble()
            0x42 -> if (r.size > 3) "voltage" to (a * 256 + b) / 1000.0 else null
            0x46 -> "ambient_c" to (a - 40).toDouble()
            0xA6 -> if (r.size >= 6) {
                val raw = (a.toLong() shl 24) or (b.toLong() shl 16) or ((r[4].toLong() and 0xFF) shl 8) or (r[5].toLong() and 0xFF)
                "odometer_km" to raw / 10.0
            } else null
            else -> null
        }
    }
}
