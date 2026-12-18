package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.Executors

class ThinkingTest {
    private val pool = Executors.newCachedThreadPool()

    @Test
    fun fastAnswerHasNoFiller() {
        val said = mutableListOf<String>()
        assertEquals("ok", Thinking.withFiller(pool, { said += it }, afterMs = 500) { "ok" })
        assertTrue(said.isEmpty())
    }

    @Test
    fun slowAnswerSaysFillerThenStill() {
        val said = mutableListOf<String>()
        val out = Thinking.withFiller(pool, { said += it }, afterMs = 50, stillAfterMs = 150, pick = { "Minutėlę." }, pickStill = { Thinking.STILL }) {
            Thread.sleep(400)
            "atsakymas"
        }
        assertEquals("atsakymas", out)
        assertEquals(listOf("Minutėlę.", Thinking.STILL), said)
    }

    @Test(expected = IllegalStateException::class)
    fun errorIsRethrown() {
        Thinking.withFiller(pool, {}, afterMs = 10, stillAfterMs = 20) { Thread.sleep(50); throw IllegalStateException("x") }
    }

    @Test
    fun splitsOnlyLongReplies() {
        assertEquals("Gerai." to "", Thinking.splitFirstSentence("Gerai."))
        val long = "Rytoj Vilniuje bus apie penkis laipsnius šilumos. Po pietų gali palyti, tad pasiimkite skėtį."
        assertEquals(
            "Rytoj Vilniuje bus apie penkis laipsnius šilumos." to "Po pietų gali palyti, tad pasiimkite skėtį.",
            Thinking.splitFirstSentence(long),
        )
    }
}
