package lt.jarvis.android

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin
import kotlin.math.sqrt

class StreamingVoiceTest {
    private val rate = 24000

    @Test
    fun liveFxMatchesWholeClipEffect() {
        val pcm = ShortArray(rate * 3) { (3000 * sin(2 * PI * 180 * it / rate)).toInt().toShort() }
        val whole = VoiceFx.apply(Pcm(pcm, rate)).samples
        val live = VoiceFx.Live(rate)
        val parts = ArrayList<ShortArray>()
        for (i in pcm.indices step 480) parts += live.feed(pcm.copyOfRange(i, minOf(pcm.size, i + 480)))
        parts += live.finish()
        val streamed = parts.flatMap { it.asList() }
        assertEquals(whole.size, streamed.size)
        var diff = 0.0
        var energy = 0.0
        for (i in whole.indices) {
            val d = (streamed[i] - whole[i]).toDouble()
            diff += d * d
            energy += whole[i].toDouble() * whole[i]
        }
        assertTrue(sqrt(diff / whole.size) < 0.02 * sqrt(energy / whole.size))
    }

    @Test
    fun l16KeepsHalfSamplesForNextChunk() {
        val l16 = GeminiVoice.L16()
        assertArrayEquals(shortArrayOf(0x0201), l16.feed(byteArrayOf(1, 2, 3)))
        assertArrayEquals(shortArrayOf(0x0403, -1), l16.feed(byteArrayOf(4, -1, -1)))
        assertEquals(0, l16.feed(ByteArray(0)).size)
    }
}
