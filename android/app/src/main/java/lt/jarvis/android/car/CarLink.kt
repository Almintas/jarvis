package lt.jarvis.android.car

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.Build
import android.util.Log
import androidx.core.content.ContextCompat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Mašina, prie kurios telefonas prijungtas per Android Auto (pvz. Audi A6 su MMI).
 *
 * - Ar prijungta, žinome iš Android Auto (androidx.car.app CarConnection) – tam Jarvio nereikia atidaryti mašinos ekrane.
 * - Markę, modelį, metus, o jei mašina teikia – kurą, likusį atstumą ir ridą – perskaito Jarvio programėlė mašinos
 *   ekrane (CarHardwareManager), kai ji atidaryta. Senesnės mašinos kuro ir ridos per Android Auto dažnai neteikia.
 * - Atsijungus nuo mašinos užfiksuojama telefono vieta: „kur pastačiau mašiną?“.
 * Visa tai siunčiama kompiuterio Jarviui (POST /car/status).
 */
data class CarInfo(
    val make: String? = null,
    val model: String? = null,
    val year: Int? = null,
    val fuelPct: Float? = null,
    val rangeKm: Float? = null,
    val odometerKm: Float? = null,
    /** OBDeleven (OBD-II) reikšmės: fuel_pct, coolant_c, rpm, speed_kmh, voltage, ambient_c, odometer_km, dtc_count. */
    val obd: Map<String, Double> = emptyMap(),
    val obdAt: Long = 0L,
) {
    val title: String
        get() {
            val m = model.orEmpty()
            val mk = make.orEmpty().takeUnless { m.startsWith(it, ignoreCase = true) }.orEmpty()
            return listOf(mk, m).filter { it.isNotBlank() }.joinToString(" ").ifBlank { "Mašina" }
        }

    fun toJson(): JSONObject = JSONObject().apply {
        make?.let { put("make", it.take(60)) }
        model?.let { put("model", it.take(60)) }
        year?.takeIf { it in 1950..2100 }?.let { put("year", it) }
        fuelPct?.takeIf { it in 0f..100f }?.let { put("fuel_pct", it.toDouble()) }
        rangeKm?.takeIf { it in 0f..5000f }?.let { put("range_km", it.toDouble()) }
        odometerKm?.takeIf { it >= 0f }?.let { put("odometer_km", it.toDouble()) }
        // OBD duomenys papildo tai, ko Android Auto nepraneša (senesni nei 10 min. nesiunčiami)
        if (System.currentTimeMillis() - obdAt < 10 * 60_000L) {
            for ((k, v) in obd) if (!has(k)) put(k, Math.round(v * 10) / 10.0)
        }
    }
}

data class CarState(val connected: Boolean = false, val since: Long = 0L, val info: CarInfo = CarInfo())

object CarLink {
    private const val TAG = "JarvisCar"
    private val _state = MutableStateFlow(CarState())
    val state: StateFlow<CarState> = _state

    // Ką dar reikia nusiųsti kompiuteriui (pvz. vieta atsijungus, kai kompiuteris buvo nepasiekiamas)
    @Volatile private var dirty = false
    @Volatile private var parkedAt: JSONObject? = null
    private val worker = Executors.newSingleThreadExecutor()

    @Synchronized
    fun setConnected(context: Context, connected: Boolean) {
        val old = _state.value
        if (old.connected == connected) return
        _state.value = old.copy(connected = connected, since = System.currentTimeMillis())
        dirty = true
        Log.i(TAG, if (connected) "Prijungta prie mašinos (Android Auto)" else "Atjungta nuo mašinos")
        if (!connected) {
            // Kur liko mašina: telefono vieta atsijungimo momentu
            val app = context.applicationContext
            worker.execute { parkedAt = currentLocation(app)?.let(::locationJson) }
        } else {
            parkedAt = null
        }
    }

    fun updateInfo(change: (CarInfo) -> CarInfo) {
        while (true) {
            val old = _state.value
            val next = old.copy(info = change(old.info))
            if (next == old) return
            if (_state.compareAndSet(old, next)) {
                dirty = true
                return
            }
        }
    }

    /**
     * Ką siųsti kompiuteriui dabar: pasikeitus būsenai iškart, važiuojant – kas minutę, kitaip nieko.
     * @return JSON POST /car/status arba null.
     */
    fun pendingReport(context: Context, lastSentAt: Long, now: Long = System.currentTimeMillis()): JSONObject? {
        val st = _state.value
        val due = dirty || (st.connected && now - lastSentAt >= REPORT_EVERY_MS)
        if (!due) return null
        // Atsijungus palaukiame, kol bus vieta (iki ~25 s), kad jos nepamestume
        if (!st.connected && parkedAt == null && now - st.since < LOCATION_WAIT_MS && hasLocation(context)) return null
        val body = JSONObject().put("connected", st.connected)
        val info = st.info.toJson()
        if (info.length() > 0) body.put("info", info)
        val loc = if (st.connected) lastKnown(context)?.let(::locationJson) else parkedAt
        if (loc != null) body.put("location", loc)
        return body
    }

    fun sent() {
        dirty = false
    }

    fun hasLocation(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

    private fun locationJson(l: Location): JSONObject = JSONObject()
        .put("lat", l.latitude).put("lon", l.longitude)
        .apply { if (l.hasAccuracy()) put("accuracy_m", l.accuracy.toDouble()) }

    @SuppressLint("MissingPermission") // tikrinama hasLocation()
    private fun lastKnown(context: Context): Location? {
        if (!hasLocation(context)) return null
        val lm = context.getSystemService(LocationManager::class.java) ?: return null
        return runCatching {
            lm.getProviders(true).mapNotNull { lm.getLastKnownLocation(it) }.maxByOrNull { it.time }
        }.getOrNull()
    }

    /** Dabartinė vieta (iki 20 s), o jei nepavyksta – paskutinė žinoma, jei ji ne senesnė nei 10 min. */
    @SuppressLint("MissingPermission")
    private fun currentLocation(context: Context): Location? {
        if (!hasLocation(context)) return null
        val lm = context.getSystemService(LocationManager::class.java) ?: return null
        var found: Location? = null
        if (Build.VERSION.SDK_INT >= 30) {
            val provider = when {
                Build.VERSION.SDK_INT >= 31 && lm.isProviderEnabled(LocationManager.FUSED_PROVIDER) -> LocationManager.FUSED_PROVIDER
                lm.isProviderEnabled(LocationManager.GPS_PROVIDER) -> LocationManager.GPS_PROVIDER
                lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER) -> LocationManager.NETWORK_PROVIDER
                else -> null
            }
            if (provider != null) {
                val latch = CountDownLatch(1)
                runCatching {
                    lm.getCurrentLocation(provider, null, callbacks) { l ->
                        found = l
                        latch.countDown()
                    }
                    latch.await(20, TimeUnit.SECONDS)
                }.onFailure { Log.w(TAG, "location", it) }
            }
        }
        if (found != null) return found
        return lastKnown(context)?.takeIf { System.currentTimeMillis() - it.time < 10 * 60_000L }
    }

    // getCurrentLocation atsakymas ateina kitoje gijoje (worker tuo metu laukia latch'o)
    private val callbacks = Executors.newSingleThreadExecutor()

    const val REPORT_EVERY_MS = 60_000L
    private const val LOCATION_WAIT_MS = 25_000L
}
