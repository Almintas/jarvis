package lt.jarvis.android

import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.RadioGroup
import android.widget.SeekBar
import android.widget.Switch
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/** Nustatymai: serveris, slaptažodis, pažadinimo žodis, balsas, baterija. */
class SettingsActivity : AppCompatActivity() {
    private lateinit var prefs: Prefs
    private lateinit var serverUrl: EditText
    private lateinit var token: EditText
    private lateinit var cloudUrl: EditText
    private lateinit var anthropicKey: EditText
    private lateinit var geminiKey: EditText
    private lateinit var geminiVoice: EditText
    private lateinit var city: EditText
    private lateinit var claudeResult: TextView
    private lateinit var thresholdLabel: TextView
    private lateinit var saveResult: TextView
    private lateinit var battery: Button
    private lateinit var phoneStatus: TextView

    private val phonePermissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        showPhoneStatus()
    }

    // Vieta: atsijungus nuo mašinos (Android Auto) Jarvis įsimena, kur ji pastatyta
    private val locationPermission = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        showPhoneStatus()
        // Veikianti paslauga perjungiama su vietos leidimu (kitaip vietą gautų tik po kito įjungimo)
        if (lt.jarvis.android.car.CarLink.hasLocation(this) && JarvisStatus.state.value.phase != Phase.OFF) {
            runCatching { JarvisService.start(this) }
        }
    }

    // OBDeleven mašinoje: Bluetooth leidimai, tada paieška ir bandomasis skaitymas
    private val obdPermission = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if (lt.jarvis.android.car.ObdEleven.hasPermission(this)) findObd()
        else findViewById<TextView>(R.id.obdStatus).text = "Be Bluetooth leidimo OBDeleven nerasiu."
    }

    private fun showObd() {
        findViewById<TextView>(R.id.obdStatus).text = if (prefs.obdAddress.isBlank())
            "OBDeleven nepridėtas. Mašinoje užveskite variklį, uždarykite OBDeleven programėlę ir spauskite mygtuką."
        else "OBDeleven: ${prefs.obdName.ifBlank { prefs.obdAddress }}. Važiuojant duomenys skaitomi kas minutę."
    }

    private fun findObd() {
        val status = findViewById<TextView>(R.id.obdStatus)
        status.text = "Ieškau OBDeleven (iki 12 s)…"
        lifecycleScope.launch {
            val text = withContext(Dispatchers.IO) {
                try {
                    val found = lt.jarvis.android.car.ObdEleven.scan(this@SettingsActivity)
                        ?: return@withContext "Neradau. Ar adapteris įkištas, mašina užvesta, o OBDeleven programėlė uždaryta?"
                    prefs.obdAddress = found.first
                    prefs.obdName = found.second
                    val values = lt.jarvis.android.car.ObdEleven.readOnce(this@SettingsActivity, found.first)
                    if (values.isEmpty()) "Radau ${found.second}, bet variklio blokas neatsakė. Ar užvestas variklis?"
                    else "Radau ${found.second}. Perskaičiau: " + values.entries.joinToString(", ") { (k, v) ->
                        "${OBD_LABELS[k] ?: k} ${if (v % 1.0 == 0.0) v.toLong().toString() else "%.1f".format(v)}"
                    }
                } catch (e: Exception) {
                    "Nepavyko: ${e.message}"
                }
            }
            status.text = text
        }
    }

    private val micPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) recordWakeVoice()
        else findViewById<TextView>(R.id.wakeVoiceStatus).text = "Be mikrofono leidimo pavyzdžių neįrašysiu."
    }
    private var enrolling: Job? = null

    private fun showWakeVoice() {
        val has = prefs.wakeVoice.isNotBlank()
        findViewById<TextView>(R.id.wakeVoiceStatus).text =
            if (has) "✓ Tavo „Hey Jarvis“ pavyzdžiai įrašyti. Jei Jarvis dažnai pabunda be reikalo, ištrink juos arba įrašyk iš naujo."
            else "Jei „Hey Jarvis“ tenka kartoti, įrašyk, kaip jį tari tu: 4 kartus vardą ir vieną sakinį. " +
                "Garsas niekur nesiunčiamas ir neišsaugomas."
        findViewById<Button>(R.id.wakeVoiceRecord).text =
            if (enrolling != null) "Nutraukti" else if (has) "Įrašyti iš naujo" else "Įrašyti mano „Hey Jarvis“"
        findViewById<View>(R.id.wakeVoiceDelete).visibility = if (has && enrolling == null) View.VISIBLE else View.GONE
    }

    private fun recordWakeVoice() {
        if (enrolling != null) return
        val status = findViewById<TextView>(R.id.wakeVoiceStatus)
        val wasListening = JarvisStatus.state.value.phase != Phase.OFF
        val job = lifecycleScope.launch(start = CoroutineStart.LAZY) {
            var message: String? = null
            try {
                // Mikrofoną tuo metu naudoja tik įrašymas: klausymas sustabdomas ir po to vėl įjungiamas
                if (wasListening) {
                    JarvisService.stop(this@SettingsActivity)
                    withTimeoutOrNull(4_000) { JarvisStatus.state.first { it.phase == Phase.OFF } }
                }
                val voice = withContext(Dispatchers.IO) {
                    WakeEnroller.record(this@SettingsActivity, { !isActive }) { text -> runOnUiThread { status.text = text } }
                }
                if (voice != null) {
                    prefs.wakeVoice = voice.encode()
                    WakeLog.add(this@SettingsActivity, "Įrašyti „Hey Jarvis“ pavyzdžiai (riba %.2f)".format(voice.threshold))
                } else {
                    message = "Neįrašyta: baigėsi laikas. Pabandyk dar kartą."
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                message = "Nepavyko: ${e.message}"
            } finally {
                enrolling = null
                showWakeVoice()
                message?.let { status.text = it }
                if (wasListening) runCatching { JarvisService.start(this@SettingsActivity) }
            }
        }
        enrolling = job
        showWakeVoice()
        status.text = "Ruošiuosi…"
        job.start()
    }

    private fun showWakeLog() {
        findViewById<TextView>(R.id.wakeLog).text = WakeLog.read(this).ifBlank { "Dar nė vieno." }
    }

    @SuppressLint("UseSwitchCompatOrMaterialCode")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        prefs = Prefs(this)

        serverUrl = findViewById(R.id.serverUrl)
        token = findViewById(R.id.token)
        cloudUrl = findViewById(R.id.cloudUrl)
        anthropicKey = findViewById(R.id.anthropicKey)
        geminiKey = findViewById(R.id.geminiKey)
        geminiVoice = findViewById(R.id.geminiVoice)
        city = findViewById(R.id.city)
        claudeResult = findViewById(R.id.claudeResult)
        thresholdLabel = findViewById(R.id.thresholdLabel)
        saveResult = findViewById(R.id.saveResult)
        battery = findViewById(R.id.battery)
        val threshold = findViewById<SeekBar>(R.id.threshold)
        val speak = findViewById<Switch>(R.id.speak)
        val wakeMode = findViewById<RadioGroup>(R.id.wakeMode)
        val heyOptions = findViewById<View>(R.id.heyOptions)

        serverUrl.setText(prefs.serverUrl)
        token.setText(prefs.token)
        cloudUrl.setText(prefs.cloudUrl)
        anthropicKey.setText(prefs.anthropicKey)
        geminiKey.setText(prefs.geminiKey)
        geminiVoice.setText(prefs.geminiVoice)
        city.setText(prefs.city)
        speak.isChecked = prefs.speakReplies
        speak.setOnCheckedChangeListener { _, on -> prefs.speakReplies = on }
        val followUp = findViewById<Switch>(R.id.followUp)
        followUp.isChecked = prefs.followUp
        followUp.setOnCheckedChangeListener { _, on -> prefs.followUp = on }
        val bargeIn = findViewById<Switch>(R.id.bargeIn)
        bargeIn.isChecked = prefs.bargeIn
        bargeIn.setOnCheckedChangeListener { _, on -> prefs.bargeIn = on }

        wakeMode.check(if (prefs.wakeMode == Prefs.WAKE_HEY) R.id.wakeHey else R.id.wakeName)
        heyOptions.visibility = if (prefs.wakeMode == Prefs.WAKE_HEY) View.VISIBLE else View.GONE
        wakeMode.setOnCheckedChangeListener { _, id ->
            val mode = if (id == R.id.wakeHey) Prefs.WAKE_HEY else Prefs.WAKE_NAME
            if (mode == prefs.wakeMode) return@setOnCheckedChangeListener
            prefs.wakeMode = mode
            heyOptions.visibility = if (mode == Prefs.WAKE_HEY) View.VISIBLE else View.GONE
            JarvisService.reload(this)
        }

        // Slankiklis 0..60 → slenkstis 0,30..0,90
        threshold.progress = ((prefs.threshold - 0.3f) * 100).toInt().coerceIn(0, 60)
        showThreshold()
        threshold.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(s: SeekBar?, p: Int, fromUser: Boolean) {
                prefs.threshold = 0.3f + p / 100f
                showThreshold()
            }
            override fun onStartTrackingTouch(s: SeekBar?) {}
            override fun onStopTrackingTouch(s: SeekBar?) {}
        })

        findViewById<Button>(R.id.clearWakeLog).setOnClickListener {
            WakeLog.clear(this)
            showWakeLog()
        }
        showWakeVoice()
        findViewById<Button>(R.id.wakeVoiceRecord).setOnClickListener {
            val running = enrolling
            if (running != null) running.cancel() else micPermission.launch(android.Manifest.permission.RECORD_AUDIO)
        }
        findViewById<Button>(R.id.wakeVoiceDelete).setOnClickListener {
            prefs.wakeVoice = ""
            showWakeVoice()
            JarvisService.reload(this)
        }
        findViewById<Button>(R.id.back).setOnClickListener { finish() }
        findViewById<Button>(R.id.save).setOnClickListener { saveAndTest() }
        findViewById<Button>(R.id.testClaude).setOnClickListener { saveAndTestClaude() }
        findViewById<Button>(R.id.testGemini).setOnClickListener { saveAndTestGemini() }
        battery.setOnClickListener { askBatteryExemption() }

        phoneStatus = findViewById(R.id.phoneStatus)
        findViewById<Button>(R.id.phonePermissions).setOnClickListener {
            phonePermissions.launch(PhoneControl.PERMISSIONS)
        }
        findViewById<Button>(R.id.locationPermission).setOnClickListener {
            locationPermission.launch(
                arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION),
            )
        }
        showObd()
        findViewById<Button>(R.id.obdFind).setOnClickListener {
            if (lt.jarvis.android.car.ObdEleven.hasPermission(this)) findObd()
            else obdPermission.launch(lt.jarvis.android.car.ObdEleven.permissions())
        }
        findViewById<Button>(R.id.notificationAccess).setOnClickListener {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        }
        findViewById<Button>(R.id.exactAlarms).setOnClickListener {
            // Android 12+: „Signalai ir priminimai“ – kad priminimai suskambėtų minutės tikslumu
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.S) {
                runCatching {
                    startActivity(
                        Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, android.net.Uri.parse("package:$packageName")),
                    )
                }
            }
        }
        findViewById<Button>(R.id.overlayAccess).setOnClickListener {
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
        }
        val announce = findViewById<Switch>(R.id.announce)
        announce.isChecked = prefs.announceMessages
        announce.setOnCheckedChangeListener { _, on -> prefs.announceMessages = on }
        val alerts = findViewById<Switch>(R.id.phoneAlerts)
        alerts.isChecked = prefs.phoneAlerts
        alerts.setOnCheckedChangeListener { _, on -> prefs.phoneAlerts = on }
        val presence = findViewById<Switch>(R.id.reportPresence)
        presence.isChecked = prefs.reportPresence
        presence.setOnCheckedChangeListener { _, on -> prefs.reportPresence = on }

        val score = findViewById<ProgressBar>(R.id.score)
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                JarvisStatus.state.collect { score.progress = (it.score * 100).toInt() }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        val pm = getSystemService(PowerManager::class.java)
        battery.visibility = if (pm.isIgnoringBatteryOptimizations(packageName)) View.GONE else View.VISIBLE
        showPhoneStatus()
        showWakeLog()
    }

    private fun showPhoneStatus() {
        fun mark(ok: Boolean) = if (ok) "✓" else "✗"
        fun has(p: String) = ContextCompat.checkSelfPermission(this, p) == PackageManager.PERMISSION_GRANTED
        val calls = has(android.Manifest.permission.READ_CONTACTS) && has(android.Manifest.permission.CALL_PHONE)
        val calendar = has(android.Manifest.permission.READ_CALENDAR)
        val exact = Reminders.canBeExact(this)
        val messages = MessageNotifications.isEnabled(this)
        val overlay = Settings.canDrawOverlays(this)
        phoneStatus.text = buildString {
            append("${mark(calls)} skambučiai, kontaktai, SMS (per Žinutes)\n")
            append("${mark(messages)} žinučių skaitymas\n")
            append("${mark(calendar)} kalendorius\n")
            append("${mark(lt.jarvis.android.car.CarLink.hasLocation(this@SettingsActivity))} mašinos vieta (Android Auto)\n")
            append("${mark(exact)} tikslūs priminimai ir laikmačiai\n")
            append("${mark(overlay)} programų, muzikos, navigacijos ir žadintuvo atidarymas")
            if (!messages || !overlay) {
                append(
                    "\n\nJei Android rašo „Ribojamas nustatymas“: Nustatymai → Programos → Jarvis → ⋮ (viršuje dešinėje) → " +
                        "„Leisti ribojamus nustatymus“, tada paspauskite mygtuką dar kartą.",
                )
            }
        }
    }

    override fun onPause() {
        enrolling?.cancel() // išėjus iš ekrano įrašymas nutraukiamas ir klausymas grįžta
        // Adresas ir slaptažodis išsaugomi ir be mygtuko, jei atrodo tvarkingi
        val url = serverUrl.text.toString().trim()
        val tok = token.text.toString().trim()
        if (url.startsWith("http") && tok.length >= 24) {
            prefs.serverUrl = url
            prefs.token = tok
        }
        val cloud = cloudUrl.text.toString().trim()
        if (cloud.isEmpty() || cloud.startsWith("https://")) prefs.cloudUrl = cloud
        val key = anthropicKey.text.toString().trim()
        if (key.isEmpty() || key.startsWith("sk-ant-")) prefs.anthropicKey = key
        prefs.geminiKey = geminiKey.text.toString()
        prefs.geminiVoice = geminiVoice.text.toString()
        prefs.city = city.text.toString()
        super.onPause()
    }

    private fun showThreshold() {
        thresholdLabel.text = "Jautrumas: slenkstis %.2f (mažesnis – lengviau pažadinti, bet daugiau klaidų)"
            .format(prefs.threshold)
    }

    private fun saveAndTest() {
        prefs.serverUrl = serverUrl.text.toString()
        prefs.token = token.text.toString()
        prefs.cloudUrl = cloudUrl.text.toString()
        if (prefs.cloudUrl.isNotEmpty() && !prefs.cloudUrl.startsWith("https://")) {
            saveResult.text = "Debesies adresas turi prasidėti https://"
            return
        }
        if (!prefs.isConfigured) {
            saveResult.text = "Adresas turi prasidėti http:// arba https://, o slaptažodis būti bent 24 simbolių."
            return
        }
        saveResult.text = "Tikrinama..."
        lifecycleScope.launch {
            val message = withContext(Dispatchers.IO) {
                val pc = try {
                    JarvisApi(prefs.serverUrl, prefs.token).health()
                    "✓ Serveris pasiekiamas, slaptažodis tinka."
                } catch (e: Exception) {
                    "✗ ${e.message}"
                }
                if (!prefs.hasCloud) {
                    pc
                } else {
                    pc + "\n" + try {
                        JarvisApi(prefs.cloudUrl, prefs.token).health()
                        "✓ Jarvis debesyje pasiekiamas."
                    } catch (e: Exception) {
                        "✗ Debesis: ${e.message}"
                    }
                }
            }
            saveResult.text = message
        }
    }

    private fun saveAndTestClaude() {
        prefs.anthropicKey = anthropicKey.text.toString()
        if (!prefs.hasClaudeKey) {
            claudeResult.text = "Raktas turi prasidėti sk-ant-"
            return
        }
        claudeResult.text = "Klausiu Claude..."
        lifecycleScope.launch {
            val reply = withContext(Dispatchers.IO) {
                runCatching { PhoneBrain(prefs).answer("Pasisveikink vienu trumpu sakiniu.") }
                    .getOrElse { "✗ ${it.message}" }
            }
            claudeResult.text = reply
        }
    }

    private fun saveAndTestGemini() {
        prefs.geminiKey = geminiKey.text.toString()
        prefs.geminiVoice = geminiVoice.text.toString()
        prefs.city = city.text.toString()
        if (!prefs.hasGeminiKey) {
            findViewById<TextView>(R.id.geminiResult).text = "Įklijuokite raktą iš aistudio.google.com (Get API key)."
            return
        }
        val result = findViewById<TextView>(R.id.geminiResult)
        result.text = "Klausiu Gemini..."
        lifecycleScope.launch {
            val reply = withContext(Dispatchers.IO) {
                runCatching {
                    GeminiBrain(PhoneTools(prefs) { _, _ -> })
                        .answer(prefs.geminiKey, emptyList(), "Pasisveikink vienu trumpu sakiniu.").text
                }.getOrElse { "✗ ${it.message}" }
            }
            result.text = reply
        }
    }

    @SuppressLint("BatteryLife")
    private fun askBatteryExemption() {
        // Be šito Samsung po kurio laiko „užmigdo“ programėlę ir ji nustoja klausytis
        startActivity(
            Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")),
        )
    }

    companion object {
        private val OBD_LABELS = mapOf(
            "fuel_pct" to "kuras %", "coolant_c" to "aušinimo skystis °C", "rpm" to "apsukos", "speed_kmh" to "greitis km/h",
            "voltage" to "akumuliatorius V", "ambient_c" to "lauke °C", "odometer_km" to "rida km", "dtc_count" to "klaidų",
        )
    }
}
