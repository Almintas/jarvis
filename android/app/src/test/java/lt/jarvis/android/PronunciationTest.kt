package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Test

class PronunciationTest {
    @Test
    fun respellsEnglishNames() {
        assertEquals("Paleidžiu Reid.", Pronunciation.apply("Paleidžiu Raid."))
        assertEquals("Atidarau Jutūb'e ir Spotifai.", Pronunciation.apply("Atidarau YouTube'e ir Spotify."))
        assertEquals("vaifai veikia", Pronunciation.apply("Wi-Fi veikia"))
    }

    @Test
    fun keepsOtherWords() {
        assertEquals("Raidės ir raidynas", Pronunciation.apply("Raidės ir raidynas"))
        assertEquals("Googlas", Pronunciation.apply("Googlas"))
    }
}
