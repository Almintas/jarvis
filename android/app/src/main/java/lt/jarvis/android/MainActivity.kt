package lt.jarvis.android

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ProgressBar
import android.widget.SeekBar
import android.widget.Switch
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : AppCompatActivity() {
    private lateinit var prefs: Prefs
    private lateinit var serverUrl: EditText
    private lateinit var token: EditText
    private lateinit var threshold: SeekBar
    private lateinit var thresholdLabel: TextView
    private lateinit var speak: Switch
    private lateinit var saveResult: TextView
    private lateinit var battery: Button
    private var pendingAction: String? = null

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { granted ->
        if (granted[Manifest.permission.RECORD_AUDIO] == true) {
            pendingAction?.let { JarvisService.start(this, it) }
        } else {
            saveResult.text = "Be mikrofono leidimo Jarvis negali klausytis."
        }
        pendingAction = null
    }

    @SuppressLint("UseSwitchCompatOrMaterialCode")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        prefs = Prefs(this)

        serverUrl = findViewById(R.id.serverUrl)
        token = findViewById(R.id.token)
        threshold = findViewById(R.id.threshold)
        thresholdLabel = findViewById(R.id.thresholdLabel)
        speak = findViewById(R.id.speak)
        saveResult = findViewById(R.id.saveResult)
        battery = findViewById(R.id.battery)

        serverUrl.setText(prefs.serverUrl)
        token.setText(prefs.token)
        speak.isChecked = prefs.speakReplies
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
        speak.setOnCheckedChangeListener { _, on -> prefs.speakReplies = on }

        findViewById<Button>(R.id.save).setOnClickListener { saveAndTest() }
        findViewById<Button>(R.id.toggle).setOnClickListener {
            if (JarvisStatus.state.value.phase == Phase.OFF) startService(JarvisService.ACTION_START)
            else JarvisService.stop(this)
        }
        findViewById<Button>(R.id.talk).setOnClickListener { startService(JarvisService.ACTION_LISTEN_NOW) }
        battery.setOnClickListener { askBatteryExemption() }

        observeStatus()
        handleAutoStart(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleAutoStart(intent)
    }

    override fun onResume() {
        super.onResume()
        val pm = getSystemService(PowerManager::class.java)
        battery.visibility = if (pm.isIgnoringBatteryOptimizations(packageName)) View.GONE else View.VISIBLE
    }

    private fun handleAutoStart(intent: Intent?) {
        if (intent?.getBooleanExtra(EXTRA_AUTO_START, false) == true) {
            intent.removeExtra(EXTRA_AUTO_START)
            startService(JarvisService.ACTION_START)
        }
    }

    private fun showThreshold() {
        thresholdLabel.text = "Jautrumas: slenkstis %.2f (mažesnis – lengviau pažadinti, bet daugiau klaidų)"
            .format(prefs.threshold)
    }

    private fun startService(action: String) {
        if (!prefs.isConfigured) {
            saveResult.text = "Pirma įveskite serverio adresą ir slaptažodį (bent 24 simboliai), tada spauskite Išsaugoti."
            return
        }
        val needed = buildList {
            add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
        }.filter { ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED }
        if (needed.isEmpty()) {
            JarvisService.start(this, action)
        } else {
            pendingAction = action
            permissions.launch(needed.toTypedArray())
        }
    }

    private fun saveAndTest() {
        prefs.serverUrl = serverUrl.text.toString()
        prefs.token = token.text.toString()
        if (!prefs.isConfigured) {
            saveResult.text = "Adresas turi prasidėti http:// , o slaptažodis būti bent 24 simbolių."
            return
        }
        saveResult.text = "Tikrinama..."
        lifecycleScope.launch {
            val message = withContext(Dispatchers.IO) {
                try {
                    JarvisApi(prefs.serverUrl, prefs.token).health()
                    "✓ Serveris pasiekiamas, slaptažodis tinka."
                } catch (e: Exception) {
                    "✗ ${e.message}"
                }
            }
            saveResult.text = message
        }
    }

    @SuppressLint("BatteryLife")
    private fun askBatteryExemption() {
        // Be šito Samsung po kurio laiko „užmigdo“ programėlę ir ji nustoja klausytis
        startActivity(
            Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")),
        )
    }

    private fun observeStatus() {
        val phase = findViewById<TextView>(R.id.phase)
        val score = findViewById<ProgressBar>(R.id.score)
        val heard = findViewById<TextView>(R.id.heard)
        val reply = findViewById<TextView>(R.id.reply)
        val error = findViewById<TextView>(R.id.error)
        val toggle = findViewById<Button>(R.id.toggle)
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                JarvisStatus.state.collect { s ->
                    phase.text = s.phase.label
                    score.progress = (s.score * 100).toInt()
                    heard.text = if (s.heard.isBlank()) "Pasakykite „Hey Jarvis“, tada komandą." else "Jūs: ${s.heard}"
                    reply.text = if (s.reply.isBlank()) "" else "Jarvis: ${s.reply}"
                    error.text = s.error
                    error.visibility = if (s.error.isBlank()) View.GONE else View.VISIBLE
                    toggle.text = if (s.phase == Phase.OFF) "Įjungti klausymą" else "Išjungti klausymą"
                }
            }
        }
    }

    companion object {
        const val EXTRA_AUTO_START = "auto_start"
    }
}
