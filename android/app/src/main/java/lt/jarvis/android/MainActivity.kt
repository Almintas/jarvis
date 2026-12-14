package lt.jarvis.android

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.View
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * Pagrindinis ekranas: tas pats HUD kaip kompiuteryje (žiedai, būsenos „pasiruošęs / klausausi /
 * galvoju / kalbu“). HUD puslapis įdėtas į programėlę, o būsenas jam perduoda fono paslauga.
 */
class MainActivity : AppCompatActivity() {
    private lateinit var prefs: Prefs
    private lateinit var hud: WebView
    private lateinit var error: TextView
    private var hudReady = false
    private var shown: Triple<Phase, String, String>? = null
    private var pendingAction: String? = null

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { granted ->
        if (granted[Manifest.permission.RECORD_AUDIO] == true) {
            pendingAction?.let { JarvisService.start(this, it) }
        } else {
            showError("Be mikrofono leidimo Jarvis negali klausytis.")
        }
        pendingAction = null
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        prefs = Prefs(this)
        error = findViewById(R.id.error)

        hud = findViewById(R.id.hud)
        hud.setBackgroundColor(0xFF02060A.toInt())
        hud.settings.javaScriptEnabled = true
        hud.settings.allowFileAccess = false
        hud.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView?, url: String?) {
                hudReady = true
                shown = null
                // HUD piešiamas per visą ekraną; laikrodis nuleidžiamas žemiau būsenos juostos
                @Suppress("DEPRECATION")
                val top = hud.rootWindowInsets?.systemWindowInsetTop ?: 0
                hud.evaluateJavascript("jarvisHud.setTopInset(${top / resources.displayMetrics.density});", null)
                render(JarvisStatus.state.value)
            }
        }
        // Puslapis iš programėlės vidaus (assets), be interneto; „#app“ paslepia kompiuterio mygtukus
        hud.loadUrl("file:///android_asset/hud.html#app")
        // Palietus HUD vidurį – kalbėti be pažadinimo žodžio
        hud.setOnTouchListener { v, e ->
            if (e.action == android.view.MotionEvent.ACTION_UP && e.eventTime - e.downTime < 300) {
                val dx = e.x - v.width / 2f
                val dy = e.y - v.height * 0.43f
                if (dx * dx + dy * dy < (v.width * 0.25f) * (v.width * 0.25f)) {
                    v.performClick()
                    talk()
                }
            }
            false
        }

        findViewById<View>(R.id.settings).setOnClickListener { openSettings() }
        findViewById<View>(R.id.notes).setOnClickListener { startActivity(Intent(this, NotesActivity::class.java)) }
        findViewById<Button>(R.id.toggle).setOnClickListener {
            if (JarvisStatus.state.value.phase == Phase.OFF) startService(JarvisService.ACTION_START)
            else JarvisService.stop(this)
        }
        findViewById<Button>(R.id.talk).setOnClickListener { talk() }
        homeButton(R.id.vacuumStart, "vacuum", "start", "įjunk siurblį")
        homeButton(R.id.vacuumDock, "vacuum", "dock", "siurbly, grįžk į bazę")
        homeButton(R.id.tvOn, "tv", "on", "įjunk televizorių")
        homeButton(R.id.tvOff, "tv", "off", "išjunk televizorių")

        observeStatus()
        if (!prefs.isConfigured && !prefs.hasGeminiKey && !prefs.hasClaudeKey && savedInstanceState == null) openSettings()
        handleAutoStart(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleAutoStart(intent)
    }

    override fun onResume() {
        super.onResume()
        hud.onResume()
        findViewById<TextView>(R.id.hint).text = hintText(JarvisStatus.state.value)
        showHomeButtons()
        // Atnaujinimų tikrinimas atidarius programėlę, ne dažniau kaip kartą per 6 valandas
        if (Updater(this).due(6 * Updater.HOUR_MS)) UpdateUi.checkAndOffer(this, interactive = false)
    }

    /** Mygtukai rodomi tik tiems įrenginiams, kurių nustatymus telefonas jau gavo iš kompiuterio. */
    private fun showHomeButtons() {
        val cfg = runCatching { JSONObject(prefs.homeDevices) }.getOrDefault(JSONObject())
        val vacuum = cfg.optJSONObject("vacuum") != null
        val tv = cfg.optJSONObject("tv") != null
        findViewById<View>(R.id.vacuumStart).visibility = if (vacuum) View.VISIBLE else View.GONE
        findViewById<View>(R.id.vacuumDock).visibility = if (vacuum) View.VISIBLE else View.GONE
        findViewById<View>(R.id.tvOn).visibility = if (tv) View.VISIBLE else View.GONE
        findViewById<View>(R.id.tvOff).visibility = if (tv) View.VISIBLE else View.GONE
        findViewById<View>(R.id.homeRow).visibility = if (vacuum || tv) View.VISIBLE else View.GONE
    }

    private fun homeButton(id: Int, device: String, action: String, phrase: String) {
        findViewById<Button>(id).setOnClickListener { button ->
            button.isEnabled = false
            lifecycleScope.launch {
                val text = withContext(Dispatchers.IO) {
                    runCatching { HomeRemote.run(applicationContext, prefs, device, action, phrase) }
                        .getOrElse { "Nepavyko: ${it.message ?: "nežinoma klaida"}" }
                }
                button.isEnabled = true
                Toast.makeText(this@MainActivity, text, Toast.LENGTH_LONG).show()
            }
        }
    }

    override fun onPause() {
        // Animacija sustabdoma, kai ekranas nematomas (baterija)
        hud.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        hud.destroy()
        super.onDestroy()
    }

    private fun openSettings() = startActivity(Intent(this, SettingsActivity::class.java))

    private fun talk() = startService(JarvisService.ACTION_LISTEN_NOW)

    private fun handleAutoStart(intent: Intent?) {
        if (intent?.getBooleanExtra(EXTRA_CHECK_UPDATE, false) == true) {
            intent.removeExtra(EXTRA_CHECK_UPDATE)
            UpdateUi.checkAndOffer(this, interactive = true)
        }
        if (intent?.getBooleanExtra(EXTRA_AUTO_START, false) == true) {
            intent.removeExtra(EXTRA_AUTO_START)
            startService(JarvisService.ACTION_START)
        }
    }

    private fun startService(action: String) {
        if (!prefs.canRun) {
            openSettings()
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

    private fun showError(text: String) {
        error.text = text
        error.visibility = if (text.isBlank()) View.GONE else View.VISIBLE
    }

    private fun hintText(s: Status) = when {
        s.phase == Phase.OFF -> "Jarvis nesiklauso"
        !s.laptop -> "Kompiuteris nepasiekiamas: Jarvis veikia telefone. Sakykite „Hey Jarvis“."
        else -> ""
    }

    private fun observeStatus() {
        val heard = findViewById<TextView>(R.id.heard)
        val hint = findViewById<TextView>(R.id.hint)
        val toggle = findViewById<Button>(R.id.toggle)
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                JarvisStatus.state.collect { s ->
                    // Atpažinto teksto ir atsakymo ekrane nerodome (atsakymas tik balsu)
                    heard.text = ""
                    hint.text = hintText(s)
                    showError(s.error)
                    toggle.text = if (s.phase == Phase.OFF) "Įjungti klausymą" else "Išjungti"
                    render(s)
                }
            }
        }
    }

    /** Perduoda būseną HUD puslapiui (tik kai ji pasikeičia). */
    private fun render(s: Status) {
        if (!hudReady) return
        val key = Triple(s.phase, s.reply, s.error)
        if (key == shown) return
        val newError = s.error.isNotBlank() && s.error != shown?.third
        shown = key
        val state = when {
            newError -> "error"
            s.phase == Phase.OFF -> "off"
            s.phase == Phase.LISTENING -> "listening"
            s.phase == Phase.THINKING -> "thinking"
            s.phase == Phase.SPEAKING -> "speaking"
            else -> "idle"
        }
        // Klaida rodoma apačioje raudonai; HUD centre jokio teksto (atsakymai tik balsu)
        val text = ""
        val rest = if (s.phase == Phase.OFF) "off" else "idle"
        val js = "jarvisHud.setRest(${JSONObject.quote(rest)});" +
            // „kalbu“ laikoma, kol programėlė praneša kitą būseną (telefonas žino, kada baigė kalbėti)
            "jarvisHud.setState(${JSONObject.quote(state)}, ${JSONObject.quote(text)}, ${if (state == "speaking") 600000 else 0});"
        hud.evaluateJavascript(js, null)
    }

    companion object {
        const val EXTRA_AUTO_START = "auto_start"
        const val EXTRA_CHECK_UPDATE = "check_update"
    }
}
