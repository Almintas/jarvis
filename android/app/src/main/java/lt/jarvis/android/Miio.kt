package lt.jarvis.android

import org.json.JSONObject
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.SocketTimeoutException
import java.nio.ByteBuffer
import java.security.MessageDigest
import javax.crypto.Cipher
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec

/** Klaida, kurią galima pasakyti vartotojui. */
class HomeException(message: String) : IOException(message)

/**
 * Xiaomi miio protokolas (UDP 54321) – tas pats kaip kompiuterio jarvis/vacuum.py:
 * AES-128-CBC, raktas = md5(token), IV = md5(raktas + token).
 */
class Miio(
    private val ip: String,
    tokenHex: String,
    private val transport: ((ByteArray) -> ByteArray)? = null,
) {
    private val token: ByteArray = try {
        hex(tokenHex.trim()).also { require(it.size == 16) }
    } catch (e: IllegalArgumentException) {
        throw HomeException("Neteisingas siurblio tokenas.")
    }
    private val keyBytes = md5(token)
    private val ivBytes = md5(keyBytes + token)
    private var id = (1..9000).random()
    private var did = 0L
    private var stamp = 0L
    private var stampAt = 0L

    fun encrypt(data: ByteArray): ByteArray = cipher(Cipher.ENCRYPT_MODE).doFinal(data)
    fun decrypt(data: ByteArray): ByteArray = cipher(Cipher.DECRYPT_MODE).doFinal(data)

    private fun cipher(mode: Int) = Cipher.getInstance("AES/CBC/PKCS5Padding").apply {
        init(mode, SecretKeySpec(keyBytes, "AES"), IvParameterSpec(ivBytes))
    }

    fun packet(payload: ByteArray, did: Long, stamp: Long): ByteArray {
        val body = encrypt(payload)
        val header = ByteBuffer.allocate(16)
            .putShort(0x2131).putShort((32 + body.size).toShort()).putInt(0)
            .putInt(did.toInt()).putInt(stamp.toInt()).array()
        return header + md5(header + token + body) + body
    }

    /** Atsakymas -> (did, stamp, iššifruotas turinys). */
    fun parse(data: ByteArray): Triple<Long, Long, ByteArray> {
        if (data.size < 32) throw HomeException("Siurblys atsakė per trumpai.")
        val buf = ByteBuffer.wrap(data)
        if (buf.short.toInt() and 0xffff != 0x2131) throw HomeException("Tai ne siurblio atsakymas.")
        val length = buf.short.toInt() and 0xffff
        buf.int
        val d = buf.int.toLong() and 0xffffffffL
        val s = buf.int.toLong() and 0xffffffffL
        val body = data.copyOfRange(32, minOf(length, data.size))
        if (body.isEmpty()) return Triple(d, s, ByteArray(0))
        if (!md5(data.copyOfRange(0, 16) + token + body).contentEquals(data.copyOfRange(16, 32))) {
            throw HomeException("Neteisingas siurblio tokenas.")
        }
        return Triple(d, s, decrypt(body))
    }

    private fun exchange(packet: ByteArray): ByteArray {
        transport?.let { return it(packet) }
        DatagramSocket().use { socket ->
            socket.soTimeout = 5_000
            socket.send(DatagramPacket(packet, packet.size, InetAddress.getByName(ip), 54321))
            val buf = ByteArray(4096)
            val reply = DatagramPacket(buf, buf.size)
            socket.receive(reply)
            return buf.copyOf(reply.length)
        }
    }

    @Synchronized
    fun send(method: String, params: Any = org.json.JSONArray()): Any? {
        try {
            if (did == 0L || System.currentTimeMillis() - stampAt > 60_000) {
                val (d, s, _) = parse(exchange(hex("21310020" + "ff".repeat(28))))
                did = d; stamp = s; stampAt = System.currentTimeMillis()
            }
            id += 1
            val msg = JSONObject().put("id", id).put("method", method).put("params", params)
            val now = stamp + (System.currentTimeMillis() - stampAt) / 1000 + 1
            val (_, _, body) = parse(exchange(packet(msg.toString().toByteArray(), did, now)))
            val reply = JSONObject(String(body).trimEnd('\u0000'))
            reply.optJSONObject("error")?.let { throw HomeException("Siurblys grąžino klaidą: ${it.optString("message")}.") }
            return reply.opt("result")
        } catch (e: SocketTimeoutException) {
            did = 0
            throw HomeException("Siurblys neatsako. Ar telefonas namų Wi-Fi tinkle?")
        } catch (e: HomeException) {
            did = 0
            throw e
        } catch (e: IOException) {
            did = 0
            throw HomeException("Nepavyko susisiekti su siurbliu.")
        }
    }

    companion object {
        fun md5(b: ByteArray): ByteArray = MessageDigest.getInstance("MD5").digest(b)
        fun hex(s: String): ByteArray {
            require(s.length % 2 == 0 && s.all { it.isDigit() || it.lowercaseChar() in 'a'..'f' })
            return ByteArray(s.length / 2) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
        }
    }
}
