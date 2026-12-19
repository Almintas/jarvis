package lt.jarvis.android.car

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.content.ContextCompat
import java.io.Closeable
import java.io.IOException
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * OBDeleven adapteris (2-os kartos ar Pro 3, BLE) be OBDeleven programėlės: Jarvis pats jungiasi per Bluetooth ir
 * skaito standartinius OBD-II duomenis iš variklio bloko (kuras, temperatūros, įtampa, rida, klaidų skaičius).
 * Tik skaitymas: nieko nekoduojama ir nekeičiama. Kol jungiasi OBDeleven programėlė, Jarvis prisijungti negali.
 */
@SuppressLint("MissingPermission") // tikrinama hasPermission()
class ObdEleven private constructor(private val gatt: BluetoothGatt, private val ch: BluetoothGattCharacteristic) : Closeable {
    private val deframer = ObdFrame.Deframer()
    private val parser = ObdFrame.Parser()
    private val replies = LinkedBlockingQueue<ObdFrame.Reply>()
    private val written = LinkedBlockingQueue<Boolean>()

    private fun onNotify(value: ByteArray) {
        synchronized(parser) {
            for (frame in deframer.feed(value)) replies.addAll(parser.feed(frame))
        }
    }

    /** Siunčia komandą ir laukia to paties kodo atsakymo. */
    fun command(cmd: ByteArray, timeoutMs: Long = 5_000): ObdFrame.Reply {
        replies.clear()
        val wire = ObdFrame.encode(cmd)
        val type = if (ch.properties and BluetoothGattCharacteristic.PROPERTY_WRITE != 0)
            BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT else BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
        for (chunk in wire.toList().chunked(20)) {
            written.clear()
            val bytes = chunk.toByteArray()
            val ok = if (Build.VERSION.SDK_INT >= 33) {
                gatt.writeCharacteristic(ch, bytes, type) == BluetoothGatt.GATT_SUCCESS
            } else {
                @Suppress("DEPRECATION")
                ch.writeType = type
                @Suppress("DEPRECATION")
                ch.value = bytes
                @Suppress("DEPRECATION")
                gatt.writeCharacteristic(ch)
            }
            if (!ok) throw IOException("Nepavyko rašyti į OBDeleven")
            if (written.poll(2, TimeUnit.SECONDS) != true) throw IOException("OBDeleven nepatvirtino rašymo")
        }
        val op = cmd[0].toInt() and 0xFF
        val deadline = System.currentTimeMillis() + timeoutMs
        while (true) {
            val left = deadline - System.currentTimeMillis()
            if (left <= 0) throw IOException("OBDeleven neatsakė")
            val r = replies.poll(left, TimeUnit.MILLISECONDS) ?: continue
            if (r.op != op) continue
            // 7F xx 78: blokas dar skaičiuoja, atsakymas bus vėliau
            if (r.data.size >= 3 && (r.data[0].toInt() and 0xFF) == 0x7F && (r.data[2].toInt() and 0xFF) == 0x78) continue
            return r
        }
    }

    /** UDS/OBD užklausa į pasirinktą bloką. null – blokas neatsakė ar atsakė klaida. */
    fun request(uds: ByteArray): ByteArray? {
        val r = runCatching { command(ObdFrame.udsRequest(uds), 3_000) }.getOrNull() ?: return null
        return r.data.takeIf { r.err == 0 && it.isNotEmpty() }
    }

    /**
     * Visi OBD-II duomenys iš variklio bloko (CAN 0x7E0 -> 0x7E8). Grąžina tik tai, ką mašina palaiko.
     */
    fun readEngine(): Map<String, Double> {
        val gen = command(byteArrayOf(0x08))
        Log.i(TAG, "OBDeleven karta: ${gen.data.firstOrNull()?.toInt()}")
        check(command(byteArrayOf(0x20, 0x02)).err == 0) { "Adapteris nepriėmė ISO-TP" }
        command(byteArrayOf(0x22, 0x00) + ObdFrame.canId(0x7E8))
        command(byteArrayOf(0x22, 0x01) + ObdFrame.canId(0x7E0))
        val out = LinkedHashMap<String, Double>()
        for (pid in ObdPids.PIDS) {
            val r = request(byteArrayOf(0x01, pid.toByte())) ?: continue
            ObdPids.decode(r)?.let { (k, v) -> out[k] = v }
            Thread.sleep(15)
        }
        return out
    }

    override fun close() {
        runCatching { command(byteArrayOf(0x20, 0x00), 1_000) }
        runCatching { gatt.disconnect() }
        runCatching { gatt.close() }
    }

    companion object {
        private const val TAG = "JarvisObd"
        private val SVC = UUID.fromString("0000ffe0-0000-1000-8000-00805f9b34fb")
        private val CHR = UUID.fromString("0000ffe1-0000-1000-8000-00805f9b34fb")
        private val CCCD = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        fun permissions(): Array<String> = if (Build.VERSION.SDK_INT >= 31)
            arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
        else arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)

        fun hasPermission(context: Context) = permissions().all {
            ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED
        }

        /**
         * Ieško OBDeleven (BLE paslauga FFE0) iki [seconds] s. Pirmenybė įrenginiams su „OBD“ pavadinime.
         * @return adresas ir pavadinimas arba null.
         */
        fun scan(context: Context, seconds: Long = 12): Pair<String, String>? {
            if (!hasPermission(context)) throw IOException("Neleista naudoti Bluetooth")
            val bt = context.getSystemService(BluetoothManager::class.java)?.adapter
                ?: throw IOException("Telefone nėra Bluetooth")
            if (!bt.isEnabled) throw IOException("Įjunkite Bluetooth")
            val scanner = bt.bluetoothLeScanner ?: throw IOException("Bluetooth LE nepasiekiamas")
            val found = LinkedHashMap<String, String>()
            val hit = CountDownLatch(1)
            val cb = object : ScanCallback() {
                override fun onScanResult(callbackType: Int, result: ScanResult) {
                    val name = result.scanRecord?.deviceName ?: result.device.name ?: ""
                    val uuids = result.scanRecord?.serviceUuids.orEmpty().map { it.uuid }
                    val looksObd = name.contains("obd", ignoreCase = true)
                    if (looksObd || SVC in uuids) {
                        found[result.device.address] = name.ifBlank { "OBD adapteris" }
                        if (looksObd) hit.countDown()
                    }
                }
            }
            scanner.startScan(null, ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), cb)
            hit.await(seconds, TimeUnit.SECONDS)
            runCatching { scanner.stopScan(cb) }
            val best = found.entries.firstOrNull { it.value.contains("obd", ignoreCase = true) } ?: found.entries.firstOrNull()
            return best?.let { it.key to it.value }
        }

        /** Prisijungia prie adapterio [address]. Uždaryti po naudojimo (close). */
        fun connect(context: Context, address: String, timeoutMs: Long = 15_000): ObdEleven {
            if (!hasPermission(context)) throw IOException("Neleista naudoti Bluetooth")
            val bt = context.getSystemService(BluetoothManager::class.java)?.adapter
                ?: throw IOException("Telefone nėra Bluetooth")
            if (!bt.isEnabled) throw IOException("Bluetooth išjungtas")
            val device: BluetoothDevice = bt.getRemoteDevice(address)
            val ready = CountDownLatch(1)
            var failure: String? = null
            var link: ObdEleven? = null
            var gattRef: BluetoothGatt? = null
            val cb = object : BluetoothGattCallback() {
                override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
                    if (newState == BluetoothProfile.STATE_CONNECTED) {
                        gatt.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH)
                        gatt.discoverServices()
                    } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                        failure = failure ?: "OBDeleven atsijungė (gal jis užimtas OBDeleven programėlės?)"
                        ready.countDown()
                    }
                }

                override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
                    val ch = gatt.getService(SVC)?.getCharacteristic(CHR)
                    if (ch == null) {
                        failure = "Tai ne OBDeleven (nėra FFE0/FFE1)"; ready.countDown(); return
                    }
                    link = ObdEleven(gatt, ch)
                    gatt.setCharacteristicNotification(ch, true)
                    val d = ch.getDescriptor(CCCD)
                    if (d == null) { ready.countDown(); return }
                    if (Build.VERSION.SDK_INT >= 33) {
                        gatt.writeDescriptor(d, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
                    } else {
                        @Suppress("DEPRECATION")
                        d.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                        @Suppress("DEPRECATION")
                        gatt.writeDescriptor(d)
                    }
                }

                override fun onDescriptorWrite(gatt: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
                    ready.countDown()
                }

                override fun onCharacteristicWrite(gatt: BluetoothGatt, c: BluetoothGattCharacteristic, status: Int) {
                    link?.written?.offer(status == BluetoothGatt.GATT_SUCCESS)
                }

                override fun onCharacteristicChanged(gatt: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray) {
                    link?.onNotify(value)
                }

                @Deprecated("Android 12 ir senesni")
                @Suppress("DEPRECATION")
                override fun onCharacteristicChanged(gatt: BluetoothGatt, c: BluetoothGattCharacteristic) {
                    if (Build.VERSION.SDK_INT < 33) link?.onNotify(c.value ?: return)
                }
            }
            gattRef = device.connectGatt(context, false, cb, BluetoothDevice.TRANSPORT_LE)
            if (!ready.await(timeoutMs, TimeUnit.MILLISECONDS) || failure != null || link == null) {
                runCatching { gattRef?.disconnect() }
                runCatching { gattRef?.close() }
                throw IOException(failure ?: "Nepavyko prisijungti prie OBDeleven (ar mašina užvesta, adapteris įkištas?)")
            }
            return link!!
        }

        /** Vienas skaitymas: prisijungia, perskaito variklio duomenis ir atsijungia. */
        fun readOnce(context: Context, address: String): Map<String, Double> =
            connect(context, address).use { it.readEngine() }
    }
}
