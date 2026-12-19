package lt.jarvis.android.car

/**
 * OBDeleven (2-os ir 3-ios kartos, BLE) ryšio rėmeliai.
 *
 * Protokolas aprašytas atvirame projekte github.com/Sanderr1/OBDLevelControl (atkurtas iš OBDeleven Android
 * programėlės). Išorinis sluoksnis: atsitiktinis raktas (7 bitas = 1), kiekvienas baitas XOR su raktu, raktas po
 * kiekvieno baito pasukamas dešinėn per 1 bitą; CRC-16/XMODEM (jaunesnysis baitas pirmas); rėmelis 0F … 04, o
 * baitai 04, 05, 0F pažymimi 05. Vidinis sluoksnis – adapterio komandos (20 – protokolas, 21 – UDS užklausa,
 * 22 – CAN ID, 08 – adapterio karta).
 */
object ObdFrame {
    private fun ror(key: Int) = ((key ushr 1) or (key shl 7)) and 0xFF

    fun crc16(bytes: ByteArray): Int {
        var crc = 0
        for (b in bytes) {
            crc = crc xor ((b.toInt() and 0xFF) shl 8)
            repeat(8) { crc = if (crc and 0x8000 != 0) (crc shl 1) xor 0x1021 else crc shl 1 }
            crc = crc and 0xFFFF
        }
        return crc
    }

    /** Komanda -> baitai, siunčiami per BLE. [key] – tik testams (kitaip atsitiktinis). */
    fun encode(payload: ByteArray, key: Int = (0..127).random() or 0x80): ByteArray {
        val body = ArrayList<Byte>(payload.size + 3)
        var k = key and 0xFF
        body.add(k.toByte())
        for (b in payload) {
            body.add(((b.toInt() and 0xFF) xor k).toByte())
            k = ror(k)
        }
        val crc = crc16(body.toByteArray())
        body.add((crc and 0xFF).toByte())
        body.add((crc ushr 8).toByte())
        val wire = ArrayList<Byte>(body.size * 2 + 2)
        wire.add(0x0F)
        for (b in body) {
            val v = b.toInt() and 0xFF
            if (v == 0x04 || v == 0x05 || v == 0x0F) wire.add(0x05)
            wire.add(b)
        }
        wire.add(0x04)
        return wire.toByteArray()
    }

    /** Rėmelio turinys (be 0F/04 ir pažymėjimų) -> komandos atsakymas. CRC netikrinamas, kaip ir originale. */
    fun decode(frame: ByteArray): ByteArray {
        if (frame.size <= 2) return ByteArray(0)
        val body = frame.copyOf(frame.size - 2)
        val first = body[0].toInt() and 0xFF
        if (first and 0x80 == 0) return body
        var k = first
        val out = ByteArray(body.size - 1)
        for (i in 1 until body.size) {
            out[i - 1] = ((body[i].toInt() and 0xFF) xor k).toByte()
            k = ror(k)
        }
        return out
    }

    /** Surenka rėmelius iš BLE pranešimų (jie gali būti suskaidyti bet kur). */
    class Deframer {
        private val buf = ArrayList<Byte>()
        private var escaped = false

        fun feed(bytes: ByteArray): List<ByteArray> {
            val out = ArrayList<ByteArray>()
            for (b in bytes) {
                val v = b.toInt() and 0xFF
                when {
                    escaped -> { buf.add(b); escaped = false }
                    v == 0x05 -> escaped = true
                    v == 0x04 -> {
                        val payload = decode(buf.toByteArray())
                        buf.clear()
                        if (payload.isNotEmpty()) out.add(payload)
                    }
                    v == 0x0F -> buf.clear()
                    else -> buf.add(b)
                }
            }
            return out
        }
    }

    /** Adapterio atsakymas: [op] – komandos kodas, [err] – 0 sėkmė, [data] – duomenys (UDS atsakymas). */
    data class Reply(val op: Int, val err: Int, val data: ByteArray)

    /**
     * Išskaido atsakymus. „21 00“ be ilgio – tik patvirtinimas, kad užklausa išsiųsta į magistralę (tikras
     * atsakymas ateina atskirai), todėl praleidžiamas.
     */
    class Parser {
        private val rx = ArrayList<Byte>()

        fun feed(payload: ByteArray): List<Reply> {
            rx.addAll(payload.toList())
            val out = ArrayList<Reply>()
            while (rx.isNotEmpty()) {
                val op = rx[0].toInt() and 0xFF
                when (op) {
                    0x20 -> {
                        if (rx.size < 2) break
                        out.add(Reply(op, rx[1].toInt() and 0xFF, ByteArray(0))); drop(2)
                    }
                    0x08 -> {
                        if (rx.size < 3) break
                        out.add(Reply(op, rx[1].toInt() and 0xFF, byteArrayOf(rx[2]))); drop(3)
                    }
                    0x21 -> {
                        if (rx.size < 2) break
                        val err = rx[1].toInt() and 0xFF
                        if (err != 0) { out.add(Reply(op, err, ByteArray(0))); drop(2); continue }
                        // „21 00“ be ilgio ar su ilgiu, kuris netelpa į rėmelį, yra patvirtinimas
                        if (rx.size < 4) { drop(2); continue }
                        val len = (rx[2].toInt() and 0xFF) or ((rx[3].toInt() and 0xFF) shl 8)
                        if (rx.size < 4 + len) { drop(2); continue }
                        out.add(Reply(op, 0, rx.subList(4, 4 + len).toByteArray())); drop(4 + len)
                    }
                    0x22, 0x10, 0x11, 0x12, 0x15, 0x1C -> {
                        if (rx.size < 2) break
                        out.add(Reply(op, rx[1].toInt() and 0xFF, rx.subList(2, rx.size).toByteArray())); rx.clear()
                    }
                    else -> drop(1)
                }
            }
            rx.clear() // kiekvienas rėmelis pilnas, nebaigtos liekanos nelaukiame
            return out
        }

        private fun drop(n: Int) = repeat(n) { rx.removeAt(0) }
    }

    /** UDS užklausa adapteriui: 21 <ilgis LE> <užklausa>. */
    fun udsRequest(uds: ByteArray): ByteArray =
        byteArrayOf(0x21, (uds.size and 0xFF).toByte(), (uds.size ushr 8).toByte()) + uds

    /** CAN ID (mažasis galas pirmas): 0x7E8 -> E8 07 00 00. */
    fun canId(id: Int): ByteArray = byteArrayOf(id.toByte(), (id ushr 8).toByte(), (id ushr 16).toByte(), (id ushr 24).toByte())
}
