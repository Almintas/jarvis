package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ReplyCacheTest {
    @get:Rule
    val tmp = TemporaryFolder()

    @Test
    fun cachedUntilComputerVoiceChanges() {
        val cache = ReplyCache(tmp.newFolder("tts"))
        val calls = mutableListOf<String>()
        fun server(voice: String, audio: String): (String) -> Speech = { calls.add(it); Speech(audio.toByteArray(), voice) }

        assertEquals("old", String(cache.get("Paleidžiu Raid.", server("leonas|fx=False", "old"))))
        assertEquals("old", String(cache.get("Paleidžiu Raid.", server("leonas|fx=False", "unused"))))
        assertEquals(1, calls.size)

        // kitas atsakymas jau atėjo nauju balsu – senas „Paleidžiu Raid.“ išmetamas
        assertEquals("new", String(cache.get("Uždarau Raid.", server("leonas|fx=True", "new"))))
        assertEquals("fx", String(cache.get("Paleidžiu Raid.", server("leonas|fx=True", "fx"))))
        assertEquals(3, calls.size)
    }

    @Test
    fun oldServerWithoutVoiceHeaderStillCaches() {
        val cache = ReplyCache(tmp.newFolder("tts"))
        var calls = 0
        val fetch: (String) -> Speech = { calls++; Speech("a".toByteArray(), null) }
        cache.get("Labas.", fetch)
        cache.get("Labas.", fetch)
        assertEquals(1, calls)
    }

    @Test
    fun peekPlaysComputerVoiceWithoutComputer() {
        val cache = ReplyCache(tmp.newFolder("tts"))
        assertEquals(null, cache.peek("Minutėlę."))
        cache.get("Minutėlę.") { Speech("pc".toByteArray(), "gemini") }
        assertEquals("pc", String(cache.peek("Minutėlę.")!!))
        assertEquals(null, cache.peek("Minutėlę.", "en"))
    }
}
