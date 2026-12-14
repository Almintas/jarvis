package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

class VoiceFxTest {
    private fun tone(rate: Int = 24000, amp: Int = 32000) =
        Pcm(ShortArray(rate / 2) { (amp * sin(2 * PI * 200 * it / rate)).toInt().toShort() }, rate)

    @Test
    fun addsEchoTailAndNeverClips() {
        val x = tone()
        val y = VoiceFx.apply(x)
        assertEquals(x.samples.size + (24000 * VoiceFx.TAIL_S).toInt(), y.samples.size)
        assertTrue(y.samples.drop(x.samples.size).any { it.toInt() != 0 })
        assertTrue(y.samples.all { abs(it.toInt()) <= (32767 * 0.9).toInt() })
    }

    @Test
    fun silenceStaysSilent() {
        assertTrue(VoiceFx.apply(Pcm(ShortArray(2400), 24000)).samples.all { it.toInt() == 0 })
    }

    @Test
    fun wavRoundTrip() {
        val x = tone(rate = 22050, amp = 1000)
        val back = VoiceFx.readWav(VoiceFx.writeWav(x))
        assertNotNull(back)
        assertEquals(22050, back!!.rate)
        assertTrue(x.samples.contentEquals(back.samples))
    }

    @Test
    fun streamedWavWithZeroDataSize() {
        val wav = VoiceFx.writeWav(Pcm(shortArrayOf(1, 2, 3), 16000))
        for (i in 40 until 44) wav[i] = 0
        assertTrue(shortArrayOf(1, 2, 3).contentEquals(VoiceFx.readWav(wav)!!.samples))
    }

    @Test
    fun rejectsOtherFormats() {
        assertNull(VoiceFx.readWav("not a wav file at all".toByteArray()))
        val stereo = VoiceFx.writeWav(Pcm(shortArrayOf(1, 2), 16000))
        stereo[22] = 2
        assertNull(VoiceFx.readWav(stereo))
    }
}
