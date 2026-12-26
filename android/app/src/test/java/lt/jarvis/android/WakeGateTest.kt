package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WakeGateTest {
    private fun quiet(gate: WakeGate, n: Int = 30) = repeat(n) { gate.feed(0.0f, 120.0, 0.5f) }

    @Test
    fun singleSpikeDoesNotWake() {
        val gate = WakeGate()
        quiet(gate)
        assertFalse(gate.feed(0.9f, 2000.0, 0.5f))
        assertFalse(gate.feed(0.2f, 2000.0, 0.5f))
        assertFalse(gate.feed(0.9f, 2000.0, 0.5f))
    }

    @Test
    fun spokenHeyJarvisWakes() {
        val gate = WakeGate()
        quiet(gate)
        gate.feed(0.05f, 1500.0, 0.5f)
        assertFalse(gate.feed(0.7f, 1800.0, 0.5f))
        assertTrue(gate.feed(0.95f, 900.0, 0.5f))
    }

    @Test
    fun quietNoiseIsRejectedAndLoggedOnce() {
        val gate = WakeGate()
        quiet(gate)
        assertFalse(gate.feed(0.8f, 150.0, 0.5f))
        assertFalse(gate.feed(0.8f, 150.0, 0.5f))
        assertNotNull(gate.rejected)
        assertFalse(gate.feed(0.8f, 150.0, 0.5f))
        assertEquals(null, gate.rejected)
    }

    @Test
    fun loudRoomRaisesTheBar() {
        val gate = WakeGate()
        repeat(200) { gate.feed(0.0f, 1000.0, 0.5f) } // televizorius fone
        gate.feed(0.8f, 1100.0, 0.5f)
        assertFalse(gate.feed(0.8f, 1100.0, 0.5f))
        gate.reset()
        gate.feed(0.8f, 3000.0, 0.5f)
        assertTrue(gate.feed(0.8f, 3000.0, 0.5f))
    }

    @Test
    fun talkingInTheRoomDoesNotRaiseNoiseToSpeechLevel() {
        val gate = WakeGate()
        // 5 s: pusė laiko kalba (1200), tarp žodžių tylu (150) – triukšmas lieka tylos lygio
        repeat(64) { gate.feed(0.0f, if (it % 2 == 0) 1200.0 else 150.0, 0.5f) }
        assertTrue(gate.noise < 300.0)
        gate.feed(0.7f, 700.0, 0.5f)
        assertTrue(gate.feed(0.8f, 700.0, 0.5f)) // įprastas balsas, ne riksmas
    }

    /** Vienas „Hey Jarvis“ bandymas įprastu balsu, kurio tikimybė [peak]. */
    private fun say(gate: WakeGate, peak: Float, rms: Double = 1500.0, same: Boolean = true): Boolean {
        var woke = false
        for (score in listOf(0.1f, peak, peak, 0.1f, 0.0f)) woke = gate.feed(score, rms, 0.35f, repeatMatch = same) || woke
        return woke
    }

    @Test
    fun repeatedWeakHeyJarvisWakes() {
        val gate = WakeGate()
        quiet(gate)
        assertFalse(say(gate, 0.23f))
        quiet(gate)
        assertTrue(say(gate, 0.31f))
        assertTrue(gate.wokeOnRepeat)
    }

    @Test
    fun weakHeyJarvisLongAfterTheFirstDoesNotWake() {
        val gate = WakeGate()
        quiet(gate)
        assertFalse(say(gate, 0.23f))
        quiet(gate, WakeGate.REPEAT_CHUNKS)
        assertFalse(say(gate, 0.31f))
    }

    @Test
    fun quietNoiseDoesNotLowerTheBar() {
        val gate = WakeGate()
        quiet(gate)
        assertFalse(say(gate, 0.23f, rms = 130.0))
        assertFalse(say(gate, 0.31f))
    }

    /** Iš tikro žurnalo: pokalbyje 0,21 ir po 7 s kitas žodis 0,24 pažadino Jarvį. */
    @Test
    fun twoDifferentWordsInConversationDoNotWake() {
        val gate = WakeGate()
        quiet(gate)
        assertFalse(say(gate, 0.21f, same = false))
        quiet(gate, 80)
        assertFalse(say(gate, 0.24f, same = false))
    }

    @Test
    fun wakeLogKeepsNewestFirstAndLimitsSize() {
        var log = ""
        repeat(5) { log = WakeLog.append(log, "e$it", max = 3) }
        assertEquals("e4\ne3\ne2", log)
    }
}
