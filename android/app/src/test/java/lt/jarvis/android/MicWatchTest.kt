package lt.jarvis.android

import lt.jarvis.android.MicWatch.Event
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MicWatchTest {
    private val watch = MicWatch(lostAfter = 3, retryMs = 1000)

    private fun lose() = repeat(3) { watch.feed(zeros = true, silenced = false, nowMs = 0) }

    @Test
    fun shortDropoutIsIgnored() {
        assertEquals(Event.NONE, watch.feed(zeros = true, silenced = false, nowMs = 0))
        assertEquals(Event.NONE, watch.feed(zeros = true, silenced = false, nowMs = 0))
        assertEquals(Event.NONE, watch.feed(zeros = false, silenced = false, nowMs = 0))
        assertEquals(Event.NONE, watch.feed(zeros = true, silenced = false, nowMs = 0))
        assertFalse(watch.lost)
    }

    @Test
    fun reportedOnceThenRetriedEveryInterval() {
        assertEquals(Event.NONE, watch.feed(true, false, 0))
        assertEquals(Event.NONE, watch.feed(true, false, 0))
        assertEquals(Event.LOST, watch.feed(true, false, 0))
        assertEquals(Event.NONE, watch.feed(true, false, 999))
        assertEquals(Event.RETRY, watch.feed(true, false, 1000))
        assertEquals(Event.NONE, watch.feed(true, false, 1500))
        assertEquals(Event.RETRY, watch.feed(true, false, 2000)) // ne vieną kartą: kol garsas negrįžta
    }

    @Test
    fun backOnlyWhenRealSoundReturns() {
        lose()
        assertEquals(Event.NONE, watch.feed(zeros = false, silenced = true, nowMs = 1))
        assertTrue(watch.lost)
        assertEquals(Event.BACK, watch.feed(zeros = false, silenced = false, nowMs = 2))
        assertEquals(Event.NONE, watch.feed(zeros = false, silenced = false, nowMs = 3))
    }

    @Test
    fun androidSilencedFlagAloneIsEnough() {
        repeat(2) { assertEquals(Event.NONE, watch.feed(zeros = false, silenced = true, nowMs = 0)) }
        assertEquals(Event.LOST, watch.feed(zeros = false, silenced = true, nowMs = 0))
    }
}
