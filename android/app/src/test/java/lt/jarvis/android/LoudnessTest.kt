package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin
import kotlin.math.sqrt

class LoudnessTest {
    private fun tone(amp: Double, n: Int = 24000, rate: Int = 24000) =
        ShortArray(n) { (amp * sin(2 * PI * 200 * it / rate)).toInt().toShort() }

    private fun rms(x: ShortArray): Double {
        val loud = x.map { it / 32768.0 }.filter { abs(it) > 0.01 }
        return sqrt(loud.sumOf { it * it } / loud.size)
    }

    @Test
    fun loudAndQuietClipsEndUpEqual() {
        val loud = Loudness.level(Pcm(tone(20000.0), 24000))
        val quiet = Loudness.level(Pcm(tone(3000.0), 24000))
        assertEquals(Loudness.TARGET_RMS.toDouble(), rms(loud.samples), 0.01)
        assertEquals(Loudness.TARGET_RMS.toDouble(), rms(quiet.samples), 0.01)
    }

    @Test
    fun thinkingIsHalfAsLoud() {
        val reply = rms(Loudness.level(Pcm(tone(8000.0), 24000)).samples)
        val thinking = rms(Loudness.level(Pcm(tone(8000.0), 24000), Loudness.gain(true)).samples)
        assertEquals(reply / 2, thinking, reply * 0.05)
    }

    @Test
    fun shoutedSyllableIsTamed() {
        // „GAL-voju“: pirmi 150 ms 2,5 karto garsiau už likusią frazę
        val x = tone(4000.0)
        for (i in 0 until 3600) x[i] = (x[i] * 2.5).toInt().toShort()
        val y = Loudness.level(Pcm(x, 24000)).samples
        val head = rms(y.copyOfRange(600, 3000))
        val body = rms(y.copyOfRange(8000, 20000))
        assertTrue("pradžia $head, frazė $body", head < body * 1.6)
    }

    @Test
    fun silenceIsUntouched() {
        val x = ShortArray(4800)
        assertTrue(Loudness.level(Pcm(x, 24000)).samples.all { it.toInt() == 0 })
    }
}
