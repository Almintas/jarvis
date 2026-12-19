package lt.jarvis.android.car

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test

class ObdFrameTest {
    private fun hex(s: String) = s.split(" ").filter { it.isNotBlank() }.map { it.toInt(16).toByte() }.toByteArray()

    @Test
    fun crcIsXmodem() {
        assertEquals(0x31C3, ObdFrame.crc16("123456789".toByteArray()))
    }

    @Test
    fun encodeThenDeframeGivesCommandBack() {
        for (key in listOf(0x80, 0xC3, 0xFF, 0x85, 0x8F)) {
            val cmd = hex("21 02 00 10 03")
            val wire = ObdFrame.encode(cmd, key)
            assertEquals(0x0F, wire.first().toInt() and 0xFF)
            assertEquals(0x04, wire.last().toInt() and 0xFF)
            // Pranešimai suskaidyti po 3 baitus: rėmelis vis tiek surenkamas
            val d = ObdFrame.Deframer()
            val got = wire.toList().chunked(3).flatMap { d.feed(it.toByteArray()) }
            assertEquals(1, got.size)
            assertArrayEquals(cmd, got[0])
        }
    }

    @Test
    fun specialBytesAreEscaped() {
        // Raktas 0x84 XOR 0x80 = 0x04: toks baitas turi būti pažymėtas 05
        val wire = ObdFrame.encode(hex("80"), 0x84)
        val body = wire.copyOfRange(1, wire.size - 1)
        var i = 0
        while (i < body.size) {
            val v = body[i].toInt() and 0xFF
            if (v == 0x05) i += 2 else { check(v != 0x04 && v != 0x0F); i++ }
        }
        assertArrayEquals(hex("80"), ObdFrame.Deframer().feed(wire)[0])
    }

    @Test
    fun parserSkipsAckAndReadsUdsAnswer() {
        val p = ObdFrame.Parser()
        assertEquals(0, p.feed(hex("21 00")).size)
        val r = p.feed(hex("21 00 03 00 41 2F 80"))
        assertEquals(1, r.size)
        assertArrayEquals(hex("41 2F 80"), r[0].data)
        // Patvirtinimas ir atsakymas viename rėmelyje
        val both = p.feed(hex("21 00 21 00 02 00 50 03"))
        assertEquals(1, both.size)
        assertArrayEquals(hex("50 03"), both[0].data)
        // Klaida be ilgio
        assertEquals(0xFE, p.feed(hex("21 FE"))[0].err)
        assertEquals(3, p.feed(hex("08 00 03"))[0].data[0].toInt())
    }

    @Test
    fun canIdIsLittleEndian() {
        assertArrayEquals(hex("E8 07 00 00"), ObdFrame.canId(0x7E8))
        assertArrayEquals(hex("21 02 00 01 2F"), ObdFrame.udsRequest(hex("01 2F")))
    }

    @Test
    fun pidDecoding() {
        val v = ObdPids.decode(hex("41 2F 80"))!!
        assertEquals("fuel_pct", v.first)
        assertEquals(50.2, v.second, 0.1)
        assertEquals(90.0, ObdPids.decode(hex("41 05 82"))!!.second, 0.01)
        assertEquals(12.6, ObdPids.decode(hex("41 42 31 38"))!!.second, 0.01)
        assertEquals(182340.0, ObdPids.decode(hex("41 A6 00 1B D2 A8"))!!.second, 0.01)
        assertEquals(null, ObdPids.decode(hex("7F 01 12")))
    }
}
