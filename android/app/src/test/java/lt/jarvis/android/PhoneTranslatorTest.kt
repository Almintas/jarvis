package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PhoneTranslatorTest {

    @Test
    fun translationRequests() {
        assertEquals(TranslateRequest("labas rytas?", "en"), PhoneTranslator.parse("Kaip angliškai labas rytas?"))
        assertEquals(TranslateRequest("ačiū labai", "de"), PhoneTranslator.parse("Jarvis, kaip bus vokiškai ačiū labai"))
        assertEquals(TranslateRequest("aš vėluosiu", "en"), PhoneTranslator.parse("Išversk į anglų kalbą: aš vėluosiu"))
        assertEquals(TranslateRequest("labanakt", "it"), PhoneTranslator.parse("Kaip bus labanakt itališkai?"))
        assertEquals(TranslateRequest("labas rytas", "fr"), PhoneTranslator.parse("išversk labas rytas į prancūzų kalbą"))
    }

    @Test
    fun notTranslation() {
        assertNull(PhoneTranslator.parse("kaip sekasi"))
        assertNull(PhoneTranslator.parse("pasakyk anekdotą"))
        assertNull(PhoneTranslator.parse("išversk, kas ekrane"))
        assertNull(PhoneTranslator.parse("paleisk muziką"))
    }

    @Test
    fun goodbyes() {
        assertTrue(Conversation.isGoodbye("Ačiū!"))
        assertTrue(Conversation.isGoodbye("gerai, ačiū"))
        assertFalse(Conversation.isGoodbye("ačiū, o rytoj?"))
    }

    @Test
    fun stopAfterInterrupt() {
        assertTrue(Conversation.isGoodbye("Užteks."))
        assertTrue(Conversation.isGoodbye("Jarvis, gana"))
        assertFalse(Conversation.isGoodbye("užteks lietaus, o rytoj?"))
    }
}
