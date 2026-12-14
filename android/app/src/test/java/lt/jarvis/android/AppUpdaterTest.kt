package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdaterTest {
    @Test
    fun versionFile() {
        assertEquals(57, AppUpdater.parseVersion("""{"versionCode": 57, "sha": "abc"}"""))
        assertNull(AppUpdater.parseVersion("""{"sha": "abc"}"""))
        assertNull(AppUpdater.parseVersion("<html>Not Found</html>"))
    }

    @Test
    fun onlyNewerVersionsInstall() {
        assertTrue(AppUpdater.isNewer(58, 57))
        assertFalse(AppUpdater.isNewer(57, 57))
        assertFalse(AppUpdater.isNewer(40, 57))
    }
}
