package lt.jarvis.android

import android.speech.SpeechRecognizer
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PhoneRecognizerTest {
    @Test
    fun droppedServiceIsRetried() {
        assertTrue(PhoneRecognizer.isTransient(11)) // „Kalbos atpažinimo klaida (11)“ telefono ekrane
        assertTrue(PhoneRecognizer.isTransient(SpeechRecognizer.ERROR_RECOGNIZER_BUSY))
    }

    @Test
    fun lastingProblemsAreNotRetried() {
        assertFalse(PhoneRecognizer.isTransient(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS))
        assertFalse(PhoneRecognizer.isTransient(SpeechRecognizer.ERROR_NETWORK))
        assertFalse(PhoneRecognizer.isTransient(SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED))
    }
}
