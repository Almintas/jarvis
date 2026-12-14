package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId

class PanelFormatTest {
    private val zone = ZoneId.of("Europe/Vilnius")
    private val today = LocalDate.of(2026, 12, 14)

    @Test
    fun reminderTimes() {
        assertEquals("14:30", PanelFormat.due("2026-12-14T14:30:00+02:00", today, zone))
        assertEquals("rytoj 9:05", PanelFormat.due("2026-12-15T09:05:00+02:00", today, zone))
        assertEquals("poryt 18:00", PanelFormat.due("2026-12-16T18:00:00+02:00", today, zone))
        assertEquals("gruod. 24 d. 20:00", PanelFormat.due("2026-12-24T20:00:00+02:00", today, zone))
        // Kitos laiko juostos laikas rodomas telefono laiku
        assertEquals("14:30", PanelFormat.due("2026-12-14T12:30:00Z", today, zone))
        assertEquals("ne data", PanelFormat.due("ne data", today, zone))
    }

    @Test
    fun pcLines() {
        assertEquals("CPU 12% · RAM 48% · CPU 61°C", PanelFormat.load(12.4, 48.0, 61.2, null))
        assertEquals("Matavimų nėra", PanelFormat.load(null, null, null, null))
        assertEquals("C: 120 GB laisva iš 512 GB", PanelFormat.disk("C", 120_000_000_000, 512_000_000_000))
        assertEquals("3,5 GB", PanelFormat.gb(3_500_000_000))
    }

    @Test
    fun modeTexts() {
        assertTrue(PanelFormat.modeText(PanelMode.LAPTOP, null).contains("per kompiuterį"))
        assertTrue(PanelFormat.modeText(PanelMode.LOCAL, 5).contains("prieš 5 min."))
        assertTrue(PanelFormat.modeText(PanelMode.AWAY, null).contains("Duomenų dar nėra"))
        assertEquals("prieš 3 val.", PanelFormat.age(200))
    }
}
