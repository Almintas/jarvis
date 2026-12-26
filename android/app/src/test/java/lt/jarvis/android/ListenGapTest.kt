package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ListenGapTest {
    private val now = 1_800_000_000_000L

    @Test
    fun reportsOnlyRealInterruptions() {
        assertFalse(ListenGap.isGap(0L, now)) // išjungė pats žmogus arba pirmas paleidimas
        assertFalse(ListenGap.isGap(now - 60_000L, now)) // greitas perjungimas
        assertTrue(ListenGap.isGap(now - 6 * 3_600_000L, now))
    }

    @Test
    fun retriesSlowDownButNeverStop() {
        assertEquals(listOf(1_000L, 2_000L, 4_000L), (0..2).map { JarvisService.retryDelay(it) })
        assertEquals(60_000L, JarvisService.retryDelay(6))
        assertEquals(60_000L, JarvisService.retryDelay(5_000))
    }
}
