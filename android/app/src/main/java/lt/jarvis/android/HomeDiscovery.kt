package lt.jarvis.android

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.SocketTimeoutException

/**
 * Siurblio ir LG televizoriaus paieška namų Wi-Fi tinkle be kompiuterio:
 *  - televizorius atsiliepia į SSDP paiešką (webOS „second screen“ paslauga);
 *  - Xiaomi / Roborock siurblys atsiliepia į miio „hello“ (UDP 54321). Senesni siurbliai kartu atsiunčia
 *    ir savo raktą (tokeną), naujesni – ne: tada jį reikia įvesti (tas pats, kas JARVIS_VACUUM_TOKEN .env).
 */
object HomeDiscovery {
    data class Vacuum(val ip: String, val token: String?)
    data class Found(val tvs: List<String>, val vacuums: List<Vacuum>, val onWifi: Boolean)

    private val HELLO = byteArrayOf(0x21, 0x31, 0x00, 0x20) + ByteArray(28) { 0xff.toByte() }
    private const val SSDP_ST = "urn:lge-com:service:webos-second-screen:1"

    fun scan(context: Context): Found {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val wifi = cm?.let { wifiNetwork(it) } ?: return Found(emptyList(), emptyList(), onWifi = false)
        val broadcast = cm.getLinkProperties(wifi)?.linkAddresses
            ?.firstOrNull { it.address is Inet4Address }
            ?.let { broadcastOf(it.address.address, it.prefixLength) } ?: InetAddress.getByName("255.255.255.255")
        val tvs = runCatching { ssdp(wifi) }.getOrDefault(emptyList())
        val vacuums = runCatching { miio(wifi, broadcast) }.getOrDefault(emptyList())
        return Found(tvs, vacuums, onWifi = true)
    }

    @Suppress("DEPRECATION") // allNetworks: vienintelis būdas rasti Wi-Fi, kai įjungtas Tailscale VPN
    fun wifiNetwork(cm: ConnectivityManager): Network? = cm.allNetworks.firstOrNull { n ->
        val caps = cm.getNetworkCapabilities(n) ?: return@firstOrNull false
        caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
    }

    private fun ssdp(wifi: Network): List<String> {
        val msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n" +
            "ST: $SSDP_ST\r\n\r\n").toByteArray()
        val found = linkedSetOf<String>()
        DatagramSocket().use { s ->
            wifi.bindSocket(s)
            s.soTimeout = 700
            val target = InetAddress.getByName("239.255.255.250")
            val until = System.currentTimeMillis() + 3_000
            repeat(2) { s.send(DatagramPacket(msg, msg.size, target, 1900)) }
            val buf = ByteArray(2048)
            while (System.currentTimeMillis() < until) {
                val p = DatagramPacket(buf, buf.size)
                try {
                    s.receive(p)
                } catch (_: SocketTimeoutException) {
                    continue
                }
                if (isLgTv(String(buf, 0, p.length))) p.address.hostAddress?.let { found += it }
            }
        }
        return found.toList()
    }

    private fun miio(wifi: Network, broadcast: InetAddress): List<Vacuum> {
        val found = linkedMapOf<String, Vacuum>()
        DatagramSocket().use { s ->
            wifi.bindSocket(s)
            s.broadcast = true
            s.soTimeout = 700
            val until = System.currentTimeMillis() + 2_500
            repeat(2) { s.send(DatagramPacket(HELLO, HELLO.size, broadcast, 54321)) }
            val buf = ByteArray(256)
            while (System.currentTimeMillis() < until) {
                val p = DatagramPacket(buf, buf.size)
                try {
                    s.receive(p)
                } catch (_: SocketTimeoutException) {
                    continue
                }
                val token = helloToken(buf.copyOf(p.length)) ?: continue
                val ip = p.address.hostAddress ?: continue
                found[ip] = Vacuum(ip, token.ifEmpty { null })
            }
        }
        return found.values.toList()
    }

    /** SSDP atsakymas iš LG webOS televizoriaus? */
    fun isLgTv(response: String): Boolean {
        val r = response.lowercase()
        return SSDP_ST.lowercase() in r || ("webos" in r && "lge" in r)
    }

    /**
     * miio „hello“ atsakymas -> tokenas (32 hex simboliai), "" jei įrenginys jo neatskleidžia, null – ne miio atsakymas.
     */
    fun helloToken(reply: ByteArray): String? {
        if (reply.size < 32 || reply[0] != 0x21.toByte() || reply[1] != 0x31.toByte()) return null
        val token = reply.copyOfRange(16, 32)
        if (token.all { it == 0.toByte() } || token.all { it == 0xff.toByte() }) return ""
        return token.joinToString("") { "%02x".format(it) }
    }

    fun broadcastOf(address: ByteArray, prefix: Int): InetAddress {
        val ip = address.fold(0L) { acc, b -> (acc shl 8) or (b.toLong() and 0xff) }
        val mask = if (prefix <= 0) 0L else (0xffffffffL shl (32 - prefix)) and 0xffffffffL
        val bc = (ip and mask) or (mask.inv() and 0xffffffffL)
        return InetAddress.getByAddress(ByteArray(4) { ((bc shr (24 - it * 8)) and 0xff).toByte() })
    }
}
