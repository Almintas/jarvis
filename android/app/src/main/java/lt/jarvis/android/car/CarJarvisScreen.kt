package lt.jarvis.android.car

import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.hardware.CarHardwareManager
import androidx.car.app.hardware.common.CarValue
import androidx.car.app.hardware.common.OnCarDataAvailableListener
import androidx.car.app.hardware.info.EnergyLevel
import androidx.car.app.hardware.info.Mileage
import androidx.car.app.hardware.info.Model
import androidx.car.app.model.Action
import androidx.car.app.model.CarColor
import androidx.car.app.model.Pane
import androidx.car.app.model.PaneTemplate
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import androidx.core.content.ContextCompat
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch
import lt.jarvis.android.JarvisService
import lt.jarvis.android.JarvisStatus
import lt.jarvis.android.Phase

/**
 * Jarvio ekranas mašinoje: būsena (klausausi, galvoju, kalbu), ką išgirdo ir ką atsakė, mašinos duomenys
 * ir didelis mygtukas „Kalbėti“. Balsas eina pro mašinos kolonėles (Android Auto), o „Jarvis“ girdimas kaip
 * ir visada – telefono mikrofonu.
 */
class CarJarvisScreen(carContext: CarContext) : Screen(carContext) {
    private val executor = ContextCompat.getMainExecutor(carContext)
    private var hardware: CarHardwareManager? = null

    private val modelListener = OnCarDataAvailableListener<Model> { m ->
        CarLink.updateInfo {
            it.copy(
                make = m.manufacturer.ok() ?: it.make,
                model = m.name.ok() ?: it.model,
                year = m.year.ok()?.takeIf { y -> y > 0 } ?: it.year,
            )
        }
    }
    private val energyListener = OnCarDataAvailableListener<EnergyLevel> { e ->
        CarLink.updateInfo {
            it.copy(
                fuelPct = e.fuelPercent.ok() ?: it.fuelPct,
                rangeKm = e.rangeRemainingMeters.ok()?.let { m -> m / 1000f } ?: it.rangeKm,
            )
        }
    }
    private val mileageListener = OnCarDataAvailableListener<Mileage> { m ->
        CarLink.updateInfo { it.copy(odometerKm = m.odometerMeters.ok()?.let { v -> v / 1000f } ?: it.odometerKm) }
    }

    init {
        lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onCreate(owner: LifecycleOwner) = readCar()

            override fun onDestroy(owner: LifecycleOwner) {
                val info = hardware?.carInfo ?: return
                runCatching { info.removeEnergyLevelListener(energyListener) }
                runCatching { info.removeMileageListener(mileageListener) }
            }
        })
        // Ekranas atnaujinamas tik pasikeitus tam, kas jame rodoma (ne kiekvienam garso lygio svyravimui)
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                JarvisStatus.state
                    .combine(CarLink.state) { s, c -> listOf(s.phase, s.heard, s.reply, s.error, s.laptop, c.info) }
                    .distinctUntilChanged()
                    .collect { invalidate() }
            }
        }
    }

    /** Mašinos duomenys: modelis visada, kuras ir rida – jei mašina juos teikia ir leista juos skaityti. */
    private fun readCar() {
        val hw = runCatching { carContext.getCarService(CarHardwareManager::class.java) }.getOrNull() ?: return
        hardware = hw
        val info = hw.carInfo
        runCatching { info.fetchModel(executor, modelListener) }
        val perms = listOf(PERM_FUEL, PERM_MILEAGE)
        val missing = perms.filter {
            ContextCompat.checkSelfPermission(carContext, it) != android.content.pm.PackageManager.PERMISSION_GRANTED
        }
        if (missing.isEmpty()) {
            listenEnergy()
        } else {
            // Leidimą Android parodo telefone; atsisakius kuro ir ridos tiesiog nerodome
            runCatching { carContext.requestPermissions(missing) { granted, _ -> if (granted.isNotEmpty()) listenEnergy() } }
        }
    }

    private fun listenEnergy() {
        val info = hardware?.carInfo ?: return
        runCatching { info.addEnergyLevelListener(executor, energyListener) }
        runCatching { info.addMileageListener(executor, mileageListener) }
    }

    override fun onGetTemplate(): Template {
        val s = JarvisStatus.state.value
        val car = CarLink.state.value.info
        val pane = Pane.Builder()
        val statusText = when {
            s.phase == Phase.OFF -> "Išjungtas. Spauskite „Kalbėti“ arba įjunkite Jarvį telefone."
            s.laptop -> "${s.phase.label} · kompiuteris pasiekiamas"
            else -> "${s.phase.label} · veikiu telefone (sakykite „Hey Jarvis“)"
        }
        pane.addRow(Row.Builder().setTitle("Jarvis").addText(statusText).build())
        if (s.error.isNotBlank()) pane.addRow(Row.Builder().setTitle("Klaida").addText(s.error.take(200)).build())
        if (s.heard.isNotBlank()) pane.addRow(Row.Builder().setTitle("Girdėjau").addText(s.heard.take(200)).build())
        if (s.reply.isNotBlank()) pane.addRow(Row.Builder().setTitle("Atsakymas").addText(s.reply.take(300)).build())
        pane.addRow(Row.Builder().setTitle(car.title + (car.year?.let { " ($it)" } ?: "")).addText(carLine(car)).build())
        pane.addAction(
            Action.Builder()
                .setTitle("Kalbėti")
                .setBackgroundColor(CarColor.BLUE)
                .setFlags(Action.FLAG_PRIMARY)
                .setOnClickListener { talk() }
                .build(),
        )
        return PaneTemplate.Builder(pane.build())
            .setTitle("Jarvis")
            .setHeaderAction(Action.APP_ICON)
            .build()
    }

    private fun carLine(c: CarInfo): String {
        val parts = buildList {
            (c.fuelPct?.toDouble() ?: c.obd["fuel_pct"])?.let { add("kuras ${it.toInt()} %") }
            c.rangeKm?.let { add("liks ~${it.toInt()} km") }
            (c.odometerKm?.toDouble() ?: c.obd["odometer_km"])?.let { add("rida ${"%,d".format(it.toLong()).replace(',', ' ')} km") }
            c.obd["coolant_c"]?.let { add("variklis ${it.toInt()} °C") }
            c.obd["voltage"]?.let { add("akum. ${"%.1f".format(it)} V") }
            c.obd["dtc_count"]?.takeIf { it > 0 }?.let { add("klaidų ${it.toInt()}") }
        }
        return if (parts.isEmpty()) "Prijungta. Kuro ir ridos mašina nepraneša." else parts.joinToString(" · ")
    }

    /** „Kalbėti“: Jarvis iškart klausosi komandos (kaip pranešimo mygtukas telefone). */
    private fun talk() {
        try {
            JarvisService.start(carContext, JarvisService.ACTION_LISTEN_NOW)
        } catch (e: Exception) {
            // Android neleidžia įjungti mikrofono iš fono, kai Jarvis telefone išjungtas
            CarToast.makeText(carContext, "Įjunkite Jarvį telefone", CarToast.LENGTH_LONG).show()
        }
    }

    private fun <T : Any> CarValue<T>.ok(): T? = if (status == CarValue.STATUS_SUCCESS) value else null

    companion object {
        const val PERM_FUEL = "com.google.android.gms.permission.CAR_FUEL"
        const val PERM_MILEAGE = "com.google.android.gms.permission.CAR_MILEAGE"
    }
}
