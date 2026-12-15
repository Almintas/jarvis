package lt.jarvis.android

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class HomeCommandsTest {

    @Test
    fun vacuum() {
        fun v(text: String) = (HomeCommands.parse(text) as? HomeCommand.Vacuum)?.action
        assertEquals("start", v("Jarvis, įjunk siurblį"))
        assertEquals("start", v("išsiurbk namus"))
        assertEquals("start", v("Siurbikas, pradėk valyti"))
        assertEquals("stop", v("sustabdyk siurblį"))
        assertEquals("pause", v("pristabdyk siurblį"))
        assertEquals("dock", v("siurbly, grįžk į bazę"))
        assertEquals("dock", v("grąžink siurblį į bazę"))
        assertEquals("status", v("kiek siurblio baterijos"))
        assertEquals("status", v("ką veikia siurblys"))
    }

    @Test
    fun tv() {
        assertEquals(HomeCommand.Tv("on"), HomeCommands.parse("Jarvis, įjunk televizorių"))
        assertEquals(HomeCommand.Tv("off"), HomeCommands.parse("išjunk televizorių"))
        assertEquals(HomeCommand.Tv("volume_up"), HomeCommands.parse("televizorius garsiau"))
        assertEquals(HomeCommand.Tv("volume_up", amount = 5), HomeCommands.parse("pagarsink televizorių 5"))
        assertEquals(HomeCommand.Tv("set_volume", amount = 20), HomeCommands.parse("televizoriaus garsas 20"))
        assertEquals(HomeCommand.Tv("mute"), HomeCommands.parse("nutildyk televizorių"))
        assertEquals(HomeCommand.Tv("channel_down"), HomeCommands.parse("ankstesnis kanalas per televizorių"))
        assertEquals(HomeCommand.Tv("youtube", "Imagine Dragons"),
            HomeCommands.parse("paleisk YouTube televizoriuje Imagine Dragons"))
        assertEquals(HomeCommand.Tv("open_app", "netflix"), HomeCommands.parse("atidaryk Netflix televizoriuje"))
        assertEquals(HomeCommand.Tv("input", "HDMI 2"), HomeCommands.parse("perjunk televizorių į HDMI 2"))
    }

    @Test
    fun youtubeAccount() {
        val accounts = listOf("Almintas", "Ingrida")
        fun acc(text: String) = HomeCommands.parse(text, accounts = accounts)
        assertEquals(HomeCommand.Tv("youtube_account", "Ingridos"), acc("pasirink Ingridos paskyrą"))
        assertEquals(HomeCommand.Tv("youtube_account", "antrą"), acc("televizoriuje pasirink antrą paskyrą"))
        assertEquals(HomeCommand.Tv("youtube_account", "Almintą"), acc("Jarvis, pasirink Almintą"))
        assertEquals(HomeCommand.Tv("youtube_account", "2"), HomeCommands.parse("YouTube 2 paskyra"))
        // Be žinomų vardų – tik eilės numeris
        assertNull(HomeCommands.parse("pasirink Ingridą"))
        assertNull(acc("pasirink dainą"))
        assertEquals(HomeCommand.Tv("on"), acc("įjunk televizorių"))
        assertEquals(2, HomeCommands.accountIndex("Ingridos", accounts))
        assertEquals(1, HomeCommands.accountIndex("Almintui", accounts))
        assertEquals(3, HomeCommands.accountIndex("trečią", accounts))
        assertNull(HomeCommands.accountIndex("Petro", accounts))
    }

    @Test
    fun notHome() {
        assertNull(HomeCommands.parse("garsiau"))
        assertNull(HomeCommands.parse("paskambink mamai"))
        assertNull(HomeCommands.parse("paleisk YouTube Believer"))
    }

    @Test
    fun miioMatchesServer() {
        val token = "00112233445566778899aabbccddeeff"
        // Paketas, kurį sukūrė kompiuterio jarvis/vacuum.py (tas pats šifravimas)
        val fromPython = Miio.hex(
            "213100600000000000001234000003e8c32fc15ecb04f34f742bbbed0830bcfb55234c3c888e75634a8ae280e9fc469f" +
                "669bb71c1cb32248517bfd16ffcd766ddcbb0d717fb98ea8e0e876aba3fa93a93bbf1bbafec04c951228903df1f13138",
        )
        val miio = Miio("127.0.0.1", token)
        val (did, stamp, body) = miio.parse(fromPython)
        assertEquals(0x1234L, did)
        assertEquals(1000L, stamp)
        assertEquals("{\"id\":7,\"result\":{\"model\":\"xiaomi.vacuum.c102gl\"}}", String(body))
        assertArrayEquals(fromPython, miio.packet(body, did, stamp))
    }

    @Test(expected = HomeException::class)
    fun wrongToken() {
        val packet = Miio("127.0.0.1", "00112233445566778899aabbccddeeff").packet("{}".toByteArray(), 1, 2)
        Miio("127.0.0.1", "ffeeddccbbaa99887766554433221100").parse(packet)
    }
}
