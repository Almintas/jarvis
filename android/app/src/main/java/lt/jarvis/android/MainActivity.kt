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
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.launch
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
    private var replyShown = ""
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
                replyShown = JarvisStatus.state.value.reply // senas atsakymas iš naujo nerodomas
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
        findViewById<Button>(R.id.toggle).setOnClickListener {
            if (JarvisStatus.state.value.phase == Phase.OFF) startService(JarvisService.ACTION_START)
            else JarvisService.stop(this)
        }
        findViewById<Button>(R.id.talk).setOnClickListener { talk() }

        observeStatus()
        if (!prefs.isConfigured && savedInstanceState == null) openSettings()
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
        if (intent?.getBooleanExtra(EXTRA_AUTO_START, false) == true) {
            intent.removeExtra(EXTRA_AUTO_START)
            startService(JarvisService.ACTION_START)
        }
    }

    private fun startService(action: String) {
        if (!prefs.isConfigured) {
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
        !prefs.isConfigured -> "Įveskite serverio adresą nustatymuose ⚙"
        s.phase == Phase.OFF -> "Jarvis nesiklauso"
        s.phase == Phase.WAITING && prefs.wakeMode == Prefs.WAKE_NAME -> "Sakykite „Jarvis, …“, pvz. „Jarvis, paleisk Raid“"
        s.phase == Phase.WAITING -> "Sakykite „Hey Jarvis“, tada komandą"
        else -> ""
    }

    private fun observeStatus() {
        val heard = findViewById<TextView>(R.id.heard)
        val hint = findViewById<TextView>(R.id.hint)
        val toggle = findViewById<Button>(R.id.toggle)
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                JarvisStatus.state.collect { s ->
                    heard.text = if (s.heard.isBlank()) "" else "Jūs: ${s.heard}"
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
        var state = when {
            newError -> "error"
            s.phase == Phase.OFF -> "off"
            s.phase == Phase.LISTENING -> "listening"
            s.phase == Phase.THINKING -> "thinking"
            s.phase == Phase.SPEAKING -> "speaking"
            else -> "idle"
        }
        var text = if (state == "error") s.error else ""
        if (state == "listening" || state == "thinking") replyShown = ""
        // Atsakymas parodomas vieną kartą: kai kalbama arba kai jis atėjo be balso (balsas išjungtas
        // ar atsakė kompiuteris) – tada trumpai rodoma „kalbu“ būsena su tekstu
        if ((state == "speaking" || state == "idle") && s.reply.isNotBlank() && s.reply != replyShown) {
            replyShown = s.reply
            text = s.reply
            state = "speaking"
        }
        val rest = if (s.phase == Phase.OFF) "off" else "idle"
        val js = "jarvisHud.setRest(${JSONObject.quote(rest)});" +
            "jarvisHud.setState(${JSONObject.quote(state)}, ${JSONObject.quote(text)});"
        hud.evaluateJavascript(js, null)
    }

    companion object {
        const val EXTRA_AUTO_START = "auto_start"
    }
}
