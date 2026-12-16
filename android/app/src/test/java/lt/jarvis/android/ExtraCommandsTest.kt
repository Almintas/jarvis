package lt.jarvis.android

import lt.jarvis.android.ExtraCommand.Calendar.Range
import lt.jarvis.android.ExtraCommand.Media.Action
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDateTime

class ExtraCommandsTest {

    // 2026-12-16 yra trečiadienis
    private val now = LocalDateTime.of(2026, 12, 16, 10, 15)

    private fun parse(text: String) = ExtraCommands.parse(text, now)

    private fun remind(text: String) = parse(text) as? ExtraCommand.RemindAt

    @Test
    fun remindersAtClockTime() {
        assertEquals(
            ExtraCommand.RemindAt(LocalDateTime.of(2026, 12, 16, 18, 30), "paskambinti mamai"),
            remind("Jarvis, primink 18:30 paskambinti mamai"),
        )
        assertEquals(
            ExtraCommand.RemindAt(LocalDateTime.of(2026, 12, 17, 9, 0), "nupirkti pieno"),
            remind("primink rytoj nupirkti pieno"),
        )
        assertEquals(
            ExtraCommand.RemindAt(LocalDateTime.of(2026, 12, 17, 8, 0), "nupirkti pieno"),
            remind("primink rytoj 8 ryto nupirkti pieno"),
        )
        assertEquals(
            ExtraCommand.RemindAt(LocalDateTime.of(2026, 12, 16, 19, 0), "išnešti šiukšles"),
            remind("primink vakare išnešti šiukšles"),
        )
        assertEquals(
            ExtraCommand.RemindAt(LocalDateTime.of(2026, 12, 16, 20, 0), "pažiūrėti filmą"),
            remind("primink 8 vakaro pažiūrėti filmą"),
        )
        assertEquals(
            ExtraCommand.RemindAt(LocalDateTime.of(2026, 12, 18, 9, 0), "sumokėti už butą"),
            remind("primink penktadienį sumokėti už butą"),
        )
        assertEquals(
            ExtraCommand.RemindAt(LocalDateTime.of(2026, 12, 18, 7, 30), "išvežti vaikus"),
            remind("priminti poryt 7:30 išvežti vaikus"),
        )
        // 9:00 jau praėjo: „primink 9“ šiandien – tai vakaro 9
        assertEquals(LocalDateTime.of(2026, 12, 16, 21, 0), remind("primink 9 valandą paskambinti")?.at)
        assertEquals("paskambinti tėčiui", remind("primink man kad 15:00 paskambinti tėčiui")?.text)
        assertEquals(LocalDateTime.of(2026, 12, 16, 15, 0), remind("primink trečią dienos paskambinti")?.at)
    }

    @Test
    fun relativeTimersAreNotClockReminders() {
        assertNull(remind("primink po 20 minučių išjungti orkaitę"))
        assertNull(remind("primink nupirkti 2 pienus"))
    }

    @Test
    fun listAndCancel() {
        assertEquals(ExtraCommand.ListReminders, parse("kokie mano priminimai"))
        assertEquals(ExtraCommand.ListReminders, parse("ar turiu laikmačių"))
        assertEquals(ExtraCommand.CancelReminders(all = false, timersOnly = true), parse("atšauk laikmatį"))
        assertEquals(ExtraCommand.CancelReminders(all = true, timersOnly = false), parse("atšauk visus priminimus"))
        assertEquals(ExtraCommand.CancelReminders(all = false, timersOnly = false), parse("ištrink priminimą"))
    }

    @Test
    fun music() {
        assertEquals(ExtraCommand.Media(Action.PAUSE, false), parse("pauzė"))
        assertEquals(ExtraCommand.Media(Action.NEXT, false), parse("Jarvis, kita daina"))
        assertEquals(ExtraCommand.Media(Action.PREVIOUS, false), parse("ankstesnė daina"))
        assertEquals(ExtraCommand.Media(Action.PLAY, false), parse("tęsk muziką"))
        assertEquals(ExtraCommand.PlayMusic("believer", "spotify", false), parse("paleisk Believer per Spotify"))
        assertEquals(ExtraCommand.PlayMusic("imagine dragons", "spotify", true), parse("paleisk telefone Spotify Imagine Dragons"))
        assertEquals(ExtraCommand.PlayMusic("lofi", "youtube", false), parse("YouTube lofi"))
        assertEquals(ExtraCommand.PlayMusic("queen", null, false), parse("paleisk dainą Queen"))
        assertNull(parse("pristabdyk siurblį"))
        assertNull(parse("paleisk Spotify"))
    }

    @Test
    fun batteryNavigationCalendar() {
        assertEquals(ExtraCommand.Battery(false), parse("kiek baterijos"))
        assertEquals(ExtraCommand.Battery(true), parse("kiek telefono baterijos"))
        assertNull(parse("kiek siurblio baterijos"))
        assertEquals(ExtraCommand.Navigate("akropolį"), parse("nuvesk mane į Akropolį"))
        assertEquals(ExtraCommand.Navigate("kauno"), parse("kaip nuvažiuoti iki Kauno"))
        assertEquals(ExtraCommand.Calendar(Range.TODAY, false), parse("kas šiandien kalendoriuje"))
        assertEquals(ExtraCommand.Calendar(Range.TOMORROW, false), parse("kokie susitikimai rytoj"))
        assertEquals(ExtraCommand.Calendar(Range.WEEK, false), parse("kokie planai šią savaitę"))
        assertEquals(ExtraCommand.Calendar(Range.NEXT, false), parse("kada kitas susitikimas"))
    }

    @Test
    fun morningAndMemory() {
        assertEquals(ExtraCommand.Morning, parse("Labas rytas!"))
        assertEquals(ExtraCommand.Remember("Mėgstu imagine dragons"), parse("prisimink, kad mėgstu Imagine Dragons"))
        assertEquals(ExtraCommand.Forget("imagine dragons"), parse("pamiršk Imagine Dragons"))
        assertEquals(ExtraCommand.Recall, parse("ką apie mane žinai"))
    }

    @Test
    fun researchInClaude() {
        assertEquals(
            ExtraCommand.Research("Kokį elektromobilį pirkti"),
            parse("Jarvis, ištirk Claude programėlėje, kokį elektromobilį pirkti"),
        )
        assertEquals(ExtraCommand.Research("Geriausi viešbučiai palangoje"), parse("ištirk per Claude geriausi viešbučiai Palangoje"))
        assertEquals(ExtraCommand.Research("Kaip veikia šilumos siurblys"), parse("paklausk Claude kaip veikia šilumos siurblys"))
        assertEquals(ExtraCommand.Research("Kelionė į japoniją su vaikais"), parse("Claude ištirk kelionė į Japoniją su vaikais"))
        assertNull(parse("atidaryk Claude"))
        assertNull(parse("ištirk kas yra kvarkas"))
    }

    @Test
    fun otherCommandsUntouched() {
        assertNull(parse("paskambink mamai"))
        assertNull(parse("koks oras rytoj"))
        assertNull(parse("įjunk žibintuvėlį"))
        assertNull(parse("pažadink septintą"))
        assertNull(parse("kiek valandų"))
    }

    @Test
    fun describeWhen() {
        assertEquals("šiandien 18:30", ExtraCommands.describeWhen(LocalDateTime.of(2026, 12, 16, 18, 30), now))
        assertEquals("rytoj 9:00", ExtraCommands.describeWhen(LocalDateTime.of(2026, 12, 17, 9, 0), now))
        assertEquals("šeštadienį 10:00", ExtraCommands.describeWhen(LocalDateTime.of(2026, 12, 19, 10, 0), now))
        assertEquals("sausio 5 d. 8:00", ExtraCommands.describeWhen(LocalDateTime.of(2027, 1, 5, 8, 0), now))
    }
}
