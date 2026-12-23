package lt.jarvis.android

import lt.jarvis.android.PhoneCommand.Volume.Change
import lt.jarvis.android.PhoneCommands.Answer
import lt.jarvis.android.PhoneCommands.Contact
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PhoneCommandsTest {

    @Test
    fun call() {
        assertEquals(PhoneCommand.Call("mamai", null), PhoneCommands.parse("Jarvis, paskambink mamai."))
        assertEquals(PhoneCommand.Call("jonui petraičiui", null), PhoneCommands.parse("Skambink Jonui Petraičiui"))
        assertEquals(PhoneCommand.Call("861234567", "861234567"), PhoneCommands.parse("paskambink numeriu 861234567"))
        assertEquals("+37061234567", (PhoneCommands.parse("surink +370 612 34567") as PhoneCommand.Call).number)
        assertNull(PhoneCommands.parse("kas man skambino"))
    }

    @Test
    fun sms() {
        val sms = PhoneCommands.parse("Parašyk mamai, kad vėluosiu") as PhoneCommand.Sms
        assertEquals(listOf("mamai", "kad", "vėluosiu"), sms.words)
        assertEquals(false, sms.explicit)
        val explicit = PhoneCommands.parse("nusiųsk žinutę Jonui: būsiu po dešimt minučių") as PhoneCommand.Sms
        assertEquals(true, explicit.explicit)
        assertEquals("jonui", explicit.words.first())
        assertEquals("Būsiu po dešimt minučių", PhoneCommands.messageAfter(explicit.words, 1))
        assertEquals("Vėluosiu", PhoneCommands.messageAfter(sms.words, 1))
    }

    @Test
    fun contacts() {
        val contacts = listOf(
            Contact("Mama"), Contact("Tėtis"), Contact("Jonas Petraitis"), Contact("Jonas Kazlauskas"),
            Contact("Kęstutis"), Contact("Agnė"), Contact("Marija"), Contact("Andrius ❤️"), Contact("Močiutė"),
        )
        fun who(vararg w: String) = PhoneCommands.matchContact(w.toList(), contacts)?.contact?.name
        assertEquals("Mama", who("mamai", "kad", "vėluosiu"))
        assertEquals("Tėtis", who("tėčiui"))
        assertEquals("Kęstutis", who("kęstučiui"))
        assertEquals("Agnė", who("agnei"))
        assertEquals("Marija", who("marijai"))
        assertEquals("Andrius ❤️", who("andriui"))
        assertEquals("Močiutė", who("močiutei"))
        assertEquals("Jonas Kazlauskas", who("jonui", "kazlauskui"))
        assertEquals(2, PhoneCommands.matchContact(listOf("jonui", "petraičiui", "labas"), contacts)?.wordsUsed)
        assertNull(who("eilėraštį", "apie", "katę"))
    }

    @Test
    fun misheardMessageCommands() {
        val contacts = listOf(Contact("Ingrida Kazlauskienė"), Contact("Mama"), Contact("Jonas"))
        fun who(text: String): String? {
            val cmd = PhoneCommands.parse(text) as PhoneCommand.Sms
            assertEquals(true, cmd.explicit)
            return PhoneCommands.matchContactLoosely(cmd.words, contacts)?.contact?.name
        }
        for (heard in listOf("Jarvis, prašyk žiniutę Ingridai.", "Jarvis, parašyk žinu ten gridai.",
            "Jarvis, parašyk žinutę Angridai.", "Prašyk žinui ten gridai kad vėluosiu")) {
            assertEquals(heard, "Ingrida Kazlauskienė", who(heard))
        }
        assertNull(who("parašyk žinutę eilėraščiui"))
        assertEquals(false, (PhoneCommands.parse("parašyk žinių santrauką") as PhoneCommand.Sms).explicit)
        // Du vienodai panašūs vardai – nespėliojama
        assertNull(PhoneCommands.matchContactLoosely(listOf("tengridai"), listOf(Contact("Ingrida A"), Contact("Ingrida B"))))
    }

    @Test
    fun flashlightAlarmVolume() {
        assertEquals(PhoneCommand.Flashlight(true), PhoneCommands.parse("įjunk žibintuvėlį"))
        assertEquals(PhoneCommand.Flashlight(false), PhoneCommands.parse("Išjunk žibintuvėlį."))
        assertEquals(PhoneCommand.Flashlight(null), PhoneCommands.parse("žibintuvėlis"))
        assertEquals(PhoneCommand.Alarm(7, 30), PhoneCommands.parse("nustatyk žadintuvą 7:30"))
        assertEquals(PhoneCommand.Alarm(6, 0), PhoneCommands.parse("pažadink mane 6 valandą"))
        assertEquals(PhoneCommand.Alarm(7, 0), PhoneCommands.parse("pažadink mane septintą"))
        assertEquals(PhoneCommand.Alarm(7, 30), PhoneCommands.parse("pažadink pusę aštuonių"))
        assertEquals(PhoneCommand.Alarm(8, 15), PhoneCommands.parse("žadintuvas aštuntą penkiolika"))
        assertEquals(PhoneCommand.Alarm(20, 0), PhoneCommands.parse("žadintuvą 8 vakaro"))
        assertEquals(PhoneCommand.Volume(Change.UP, 0, false), PhoneCommands.parse("garsiau"))
        assertEquals(PhoneCommand.Volume(Change.DOWN, 0, true), PhoneCommands.parse("tyliau telefone"))
        assertEquals(PhoneCommand.Volume(Change.SET, 40, false), PhoneCommands.parse("garsą 40 procentų"))
        assertEquals(PhoneCommand.Volume(Change.MUTE, 0, true), PhoneCommands.parse("nutildyk telefoną"))
    }

    @Test
    fun appsMessagesReply() {
        assertEquals(PhoneCommand.OpenApp("spotify", true), PhoneCommands.parse("Atidaryk telefone Spotify"))
        assertEquals(PhoneCommand.OpenApp("raid", false), PhoneCommands.parse("paleisk Raid"))
        // „įjunk Go3“ – televizoriuje (HomeCommands), „įjunk Go3 telefone“ – telefono programėlė
        assertNull(PhoneCommands.parse("įjunk Go3"))
        assertEquals(PhoneCommand.OpenApp("go3", true), PhoneCommands.parse("įjunk Go3 telefone"))
        assertEquals(PhoneCommand.OpenApp("go 3", true), PhoneCommands.parse("atidaryk go 3 telefone"))
        assertEquals(PhoneCommand.ReadMessages, PhoneCommands.parse("perskaityk žinutes"))
        assertEquals(PhoneCommand.ReadMessages, PhoneCommands.parse("Ar gavau naujų žinučių?"))
        assertEquals(PhoneCommand.ReadMessages, PhoneCommands.parse("kas man parašė"))
        assertEquals(PhoneCommand.Reply("būsiu po valandos", true), PhoneCommands.parse("atsakyk jam, kad būsiu po valandos"))
        assertNull(PhoneCommands.parse("koks oras rytoj"))
        assertNull(PhoneCommands.parse("kiek valandų"))
    }

    @Test
    fun confirmation() {
        assertEquals(Answer.YES, PhoneCommands.answer("Taip."))
        assertEquals(Answer.YES, PhoneCommands.answer("skambink"))
        assertEquals(Answer.NO, PhoneCommands.answer("ne"))
        assertEquals(Answer.NO, PhoneCommands.answer("Neskambink"))
        assertEquals(Answer.OTHER, PhoneCommands.answer("koks oras"))
    }
}
