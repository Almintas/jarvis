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
        val out = Thinking.withFiller(pool, { said += it }, afterMs = 50, stillAfterMs = 150, pick = { "Minutėlę." }, pickStill = { Thinking.STILL }, maxStill = 1) {
            Thread.sleep(400)
            "atsakymas"
        }
        assertEquals("atsakymas", out)
        assertEquals(listOf("Minutėlę.", Thinking.STILL), said)
    }

    @Test
    fun saysWhatComputerIsDoing() {
        val said = mutableListOf<String>()
        val search = Thinking.Doing(1, "Ieškau internete.", listOf("Ieškau internete.", "Tikrinu internete."),
            again = listOf("Tikrinu dar vieną šaltinį."))
        val states = listOf(Thinking.Doing(0, ""), search)
        var calls = 0
        val out = Thinking.withFiller(pool, { said += it }, afterMs = 30, stillAfterMs = 10_000, pick = { "Galvoju." },
            activity = { states[minOf(calls++, 1)] }) {
            Thread.sleep(Thinking.GAP_MS + Thinking.POLL_MS + 400)
            "ok"
        }
        assertEquals("ok", out)
        assertEquals("Galvoju.", said[0])
        assertTrue(said.toString(), said.size == 2 && said[1] in search.say)
    }

    @Test
    fun avoidsRepeatingRecentPhrases() {
        val options = listOf("a", "b", "c")
        val picked = (1..3).map { Thinking.pickFrom(options) }
        assertEquals(3, picked.toSet().size)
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
