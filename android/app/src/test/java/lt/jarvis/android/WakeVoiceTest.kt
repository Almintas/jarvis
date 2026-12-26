package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Random

class WakeVoiceTest {
    private val random = Random(7)
    private fun noise(size: Double = 40.0) = FloatArray(96) { (random.nextGaussian() * size).toFloat() }

    /** Dirbtinis garsas: 10 požymių iš eilės, gretimi panašūs (kaip tikroje kalboje). */
    private fun sound(): List<FloatArray> {
        val base = noise()
        return List(10) { val n = noise(10.0); FloatArray(96) { base[it] + n[it] } }
    }

    /** „Vardas“; kiekvienas ištarimas truputį kitoks. */
    private val name = sound()
    private fun spoken() = name.map { e -> val n = noise(10.0); FloatArray(96) { e[it] + n[it] } }

    private fun enroll(e: WakeEnrollment, say: List<FloatArray>) {
        say.forEach { e.feed(it, 1500.0) }
        repeat(WakeEnrollment.END_SILENCE) { e.feed(noise(), 50.0) }
    }

    private fun ready() = WakeEnrollment().also { e -> repeat(WakeEnrollment.QUIET_CHUNKS) { e.feed(noise(), 50.0) } }

    private fun finish(e: WakeEnrollment, sentence: () -> FloatArray = { noise() }) {
        repeat(WakeEnrollment.WINDOW_AUDIO) { e.feed(noise(), 50.0) }
        repeat(WakeEnrollment.SENTENCE_LOUD) { e.feed(sentence(), 1500.0) }
        repeat(WakeEnrollment.END_SILENCE) { e.feed(noise(), 50.0) }
    }

    private fun enrolled(): WakeVoice {
        val e = ready()
        repeat(WakeEnrollment.SAMPLES) { enroll(e, spoken()) }
        finish(e)
        return checkNotNull(e.result) { "${e.step} ${e.problem}" }
    }

    private fun hears(voice: WakeVoice, sound: List<FloatArray>, score: Float): Boolean {
        voice.reset()
        repeat(12) { voice.feed(noise(), 0f) }
        // Modelio tikimybė pakyla vardui pasibaigus. Paskutinis požymis kartojamas, kad sutaptų du gabalai iš eilės
        val before = sound.any { voice.feed(it, 0f) }
        return before || voice.feed(sound.last(), score) || voice.feed(noise(), score)
    }

    @Test
    fun ownNameWakesEvenWhenTheModelIsUnsure() = assertTrue(hears(enrolled(), spoken(), 0.2f))

    @Test
    fun similarSoundIsIgnoredWhenTheModelHearsNothing() = assertFalse(hears(enrolled(), spoken(), 0.02f))

    @Test
    fun otherSpeechDoesNotWake() = assertFalse(hears(enrolled(), sound(), 0.3f))

    @Test
    fun survivesSaving() {
        val voice = enrolled()
        val loaded = checkNotNull(WakeVoice.decode(voice.encode()))
        assertEquals(voice.threshold, loaded.threshold, 0f)
        assertTrue(hears(loaded, spoken(), 0.2f))
        assertNull(WakeVoice.decode(""))
        assertNull(WakeVoice.decode("sugadinta"))
    }

    @Test
    fun differentWordIsRejectedDuringEnrollment() {
        val e = ready()
        enroll(e, spoken())
        enroll(e, List(10) { noise() })
        assertEquals(1, e.collected)
        assertTrue(e.problem.isNotEmpty())
        enroll(e, spoken())
        assertEquals(2, e.collected)
        assertEquals("", e.problem)
    }

    @Test
    fun tooShortOrTooLongIsRejected() {
        val e = ready()
        enroll(e, List(2) { noise() })
        assertEquals(0, e.collected)
        enroll(e, List(40) { noise() })
        assertEquals(0, e.collected)
    }

    @Test
    fun startsOverWhenTheSentenceSoundsLikeTheName() {
        val e = ready()
        repeat(WakeEnrollment.SAMPLES) { enroll(e, spoken()) }
        assertEquals(WakeEnrollment.Step.SENTENCE, e.step)
        var i = 0
        finish(e) { name[i++ % 10] }
        assertNull(e.result)
        assertEquals(0, e.collected)
        assertNotNull(e.problem)
    }

    @Test
    fun gateAcceptsOwnVoiceBelowThresholdButNotInSilence() {
        val gate = WakeGate()
        repeat(30) { gate.feed(0f, 120.0, 0.35f) }
        assertFalse(gate.feed(0.12f, 130.0, 0.35f, voiceMatch = true))
        assertTrue(gate.feed(0.12f, 1500.0, 0.35f, voiceMatch = true))
    }

    /** Vienas silpnai išgirstas bandymas; [WakeRepeat] turi atpažinti, ar kitas skamba taip pat. */
    private fun attempt(repeat: WakeRepeat, sound: List<FloatArray>): Boolean {
        var same = false
        sound.forEach { repeat.feed(it, 0f) }
        for (score in listOf(0.2f, 0.24f, 0.1f)) same = repeat.feed(sound.last(), score) || same
        repeat(12) { repeat.feed(noise(), 0f) }
        return same
    }

    @Test
    fun repeatedNameIsRecognisedButAnotherWordIsNot() {
        val repeat = WakeRepeat()
        assertFalse(attempt(repeat, spoken()))
        assertTrue(attempt(repeat, spoken()))
        assertFalse(attempt(repeat, sound()))
    }
}
