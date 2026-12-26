package lt.jarvis.android

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MessageNotificationsTest {
    private fun read(app: String, category: String? = null, style: Boolean = false, reply: Boolean = false) =
        MessageNotifications.isConversation(app, category, style, reply)

    @Test
    fun socialNewsIsNotReadAsMessage() {
        assertFalse(read("com.instagram.android")) // „BC Zalgiris Kaunas and 3 others: 4 photos“
        assertFalse(read("com.instagram.android", "social"))
        assertFalse(read("com.facebook.katana", "social"))
    }

    @Test
    fun realMessagesAreStillRead() {
        assertTrue(read("com.instagram.android", "msg"))
        assertTrue(read("com.instagram.android", style = true))
        assertTrue(read("com.instagram.android", reply = true))
        assertTrue(read("com.facebook.orca"))
        assertTrue(read("com.google.android.gm", "email"))
    }
}
