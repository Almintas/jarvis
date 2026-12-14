package lt.jarvis.android

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress

/**
 * Ar telefonas namie: prisijungęs prie Wi-Fi, kuriame atsiliepia siurblys (miio „hello“, UDP 54321)
 * arba televizorius. Vietos (GPS) leidimo nereikia: Wi-Fi pavadinimo neskaitome.
 *
 * Kai įrenginiai trumpam neatsiliepia, o telefonas tame pačiame tinkle, kuriame anksčiau buvo namie
 * (tas pats maršrutizatorius ir potinklis), atsakymas „nežinoma“, o ne „išėjo“: siurblys be reikalo nepasileis.
 */
object HomePresence {
    private val HELLO = byteArrayOf(0x21, 0x31, 0x00, 0x20) + ByteArray(28) { 0xff.toByte() }

    /** true – namie, false – ne namie, null – nežinoma (nėra siurblio ar televizoriaus nustatymų). */
    fun check(context: Context, prefs: Prefs): Boolean? {
        val cfg = runCatching { JSONObject(prefs.homeDevices) }.getOrDefault(JSONObject())
        val vacuumIp = cfg.optJSONObject("vacuum")?.optString("ip").orEmpty()
        val tvIp = cfg.optJSONObject("tv")?.optString("ip").orEmpty()
        if (vacuumIp.isBlank() && tvIp.isBlank()) return null
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return null
        val wifi = wifiNetwork(cm) ?: return false
        val found = (vacuumIp.isNotBlank() && (miioHello(wifi, vacuumIp) || miioHello(wifi, vacuumIp))) ||
            (tvIp.isNotBlank() && listOf(3000, 3001, 8080).any { tcpOpen(wifi, tvIp, it) })
        val fingerprint = fingerprint(cm, wifi)
        if (found) {
            if (fingerprint.isNotBlank()) prefs.homeNetwork = fingerprint
            return true
        }
        return if (fingerprint.isNotBlank() && fingerprint == prefs.homeNetwork) null else false
    }

    @Suppress("DEPRECATION") // allNetworks: vienintelis būdas rasti Wi-Fi, kai įjungtas Tailscale VPN
    private fun wifiNetwork(cm: ConnectivityManager): Network? = cm.allNetworks.firstOrNull { n ->
        val caps = cm.getNetworkCapabilities(n) ?: return@firstOrNull false
        caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
    }

    /** Wi-Fi tinklo „pirštų atspaudas“ be vietos leidimo: maršrutizatoriaus adresas ir potinklis. */
    private fun fingerprint(cm: ConnectivityManager, wifi: Network): String {
        val lp = cm.getLinkProperties(wifi) ?: return ""
        val gateway = lp.routes.firstOrNull { it.isDefaultRoute }?.gateway?.hostAddress.orEmpty()
        val subnet = lp.linkAddresses.firstOrNull { it.address.address.size == 4 }
            ?.let { "${it.address.hostAddress?.substringBeforeLast('.')}/${it.prefixLength}" }.orEmpty()
        return if (gateway.isBlank() && subnet.isBlank()) "" else "$gateway|$subnet"
    }

    private fun miioHello(wifi: Network, ip: String): Boolean = try {
        DatagramSocket().use { s ->
            wifi.bindSocket(s)
            s.soTimeout = 1500
            s.send(DatagramPacket(HELLO, HELLO.size, InetAddress.getByName(ip), 54321))
            val buf = ByteArray(64)
            val reply = DatagramPacket(buf, buf.size)
            s.receive(reply)
            reply.length >= 32 && buf[0] == 0x21.toByte() && buf[1] == 0x31.toByte()
        }
    } catch (e: Exception) {
        false
    }

    private fun tcpOpen(wifi: Network, ip: String, port: Int): Boolean = try {
        wifi.socketFactory.createSocket().use { it.connect(InetSocketAddress(ip, port), 800); true }
    } catch (e: Exception) {
        false
    }
}
