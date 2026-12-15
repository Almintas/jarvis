package lt.jarvis.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HomeDiscoveryTest {
    private fun hello(token: ByteArray) = byteArrayOf(0x21, 0x31, 0x00, 0x20) + ByteArray(12) { 1 } + token

    @Test
    fun helloToken() {
        assertEquals("", HomeDiscovery.helloToken(hello(ByteArray(16) { 0xff.toByte() })))
        assertEquals("", HomeDiscovery.helloToken(hello(ByteArray(16))))
        assertEquals("000102030405060708090a0b0c0d0e0f", HomeDiscovery.helloToken(hello(ByteArray(16) { it.toByte() })))
        assertNull(HomeDiscovery.helloToken(ByteArray(10)))
        assertNull(HomeDiscovery.helloToken(ByteArray(32)))
    }

    @Test
    fun lgTv() {
        assertTrue(HomeDiscovery.isLgTv("HTTP/1.1 200 OK\r\nST: urn:lge-com:service:webos-second-screen:1\r\n"))
        assertTrue(HomeDiscovery.isLgTv("HTTP/1.1 200 OK\r\nSERVER: WebOS/4.1.0 UPnP/1.0\r\nLOCATION: http://x/lge\r\n"))
        assertFalse(HomeDiscovery.isLgTv("HTTP/1.1 200 OK\r\nSERVER: Linux UPnP/1.0 Sonos\r\n"))
    }

    @Test
    fun broadcast() {
        assertEquals("192.168.1.255", HomeDiscovery.broadcastOf(byteArrayOf(192.toByte(), 168.toByte(), 1, 37), 24).hostAddress)
        assertEquals("10.0.15.255", HomeDiscovery.broadcastOf(byteArrayOf(10, 0, 12, 5), 22).hostAddress)
    }
}
