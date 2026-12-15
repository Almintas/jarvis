package lt.jarvis.android

import android.content.Intent
import android.graphics.Typeface
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.InetSocketAddress
import java.net.Socket

/**
 * Valdymo skydelis: visi įrenginiai (siurblys, televizorius, kompiuteris ir jo apsauga), automatizacijos
 * su jungikliais, priminimai ir užrašai vienoje vietoje. Duomenys gaunami per kompiuterį (namie ar per
 * Tailscale). Kai kompiuteris išjungtas, o telefonas namų Wi-Fi, siurblys ir televizorius valdomi tiesiogiai,
 * o kita rodoma iš paskutinės žinomos būsenos.
 */
class DashboardActivity : AppCompatActivity() {
    private lateinit var prefs: Prefs
    private lateinit var content: LinearLayout
    private lateinit var status: TextView
    private val loading = Mutex()
    private var state = Loaded(PanelMode.AWAY, null)

    /** Vienas skydelio atnaujinimas. @param vacuum / @param tvOn – tiesiogiai iš namų tinklo (be kompiuterio). */
    private data class Loaded(
        val mode: PanelMode,
        val panel: JSONObject?,
        val cacheTime: Long = 0L,
        val vacuum: String? = null,
        val tvOn: Boolean? = null,
        val error: String? = null,
    )

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            fitsSystemWindows = true
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        val head = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        head.addView(TextView(this).apply {
            text = "Valdymo skydelis"
            setTextColor(ACCENT)
            textSize = 20f
            setTypeface(typeface, Typeface.BOLD)
        }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        head.addView(pill("Atnaujinti") { lifecycleScope.launch { refresh() } })
        root.addView(head)
        status = TextView(this).apply {
            textSize = 12f
            setTextColor(MUTED)
            setPadding(0, dp(4), 0, dp(8))
        }
        root.addView(status)
        content = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(ScrollView(this).apply { addView(content) },
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        setContentView(root)

        // Rodoma iškart iš atminties, o paskui atnaujinama kas 20 s, kol ekranas atidarytas
        state = Loaded(PanelMode.AWAY, cached(), prefs.panelCacheTime)
        status.text = "Jungiamasi..."
        render()
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.RESUMED) {
                while (isActive) {
                    refresh()
                    delay(REFRESH_MS)
                }
            }
        }
    }

    private suspend fun refresh() {
        if (!loading.tryLock()) return
        try {
            state = withContext(Dispatchers.IO) { load() }
            render()
        } finally {
            loading.unlock()
        }
    }

    private fun api() = JarvisApi(prefs.serverUrl, prefs.token)

    private fun cached(): JSONObject? =
        prefs.panelCache.takeIf { it.isNotBlank() }?.let { runCatching { JSONObject(it) }.getOrNull() }

    /** Kompiuteris -> namų Wi-Fi -> paskutinė žinoma būsena. Vykdoma fone. */
    private fun load(): Loaded {
        var error: String? = null
        if (prefs.isConfigured) {
            try {
                val body = api().panel()
                val json = JSONObject(body)
                prefs.panelCache = body
                prefs.panelCacheTime = System.currentTimeMillis()
                // Siurblio ir televizoriaus nustatymai telefonui, kad juos valdytų ir be kompiuterio
                if (!HomeDevices(prefs).let { it.hasVacuum && it.hasTv }) runCatching { HomeDevices.syncFrom(prefs, api()) }
                return Loaded(PanelMode.LAPTOP, json, prefs.panelCacheTime)
            } catch (e: JarvisApiException) {
                if (!e.unreachable) error = e.message
            } catch (e: org.json.JSONException) {
                error = "Kompiuteris atsakė netikėtai: ${e.message}"
            }
        }
        val cache = cached()
        val home = HomePresence.check(this, prefs)
        // Nežinoma (dar nėra įrenginių nustatymų), bet Wi-Fi yra – leidžiame juos susirasti tinkle
        val onWifi = getSystemService(android.net.ConnectivityManager::class.java)
            ?.let { HomeDiscovery.wifiNetwork(it) } != null
        if (home == false || (home == null && !onWifi)) return Loaded(PanelMode.AWAY, cache, prefs.panelCacheTime, error = error)
        val cfg = homeConfig()
        val vacuum = if (cfg.optJSONObject("vacuum") != null) {
            runCatching { HomeDevices(prefs).handle("kokia siurblio būsena") }.getOrNull()
        } else {
            null
        }
        val tvIp = cfg.optJSONObject("tv")?.optString("ip").orEmpty()
        val tvOn = if (tvIp.isNotBlank()) listOf(3001, 3000, 8080).any { portOpen(tvIp, it) } else null
        return Loaded(PanelMode.LOCAL, cache, prefs.panelCacheTime, vacuum, tvOn, error)
    }

    private fun portOpen(ip: String, port: Int): Boolean = runCatching {
        Socket().use { it.connect(InetSocketAddress(ip, port), 700) }
        true
    }.getOrDefault(false)

    private fun homeConfig(): JSONObject = runCatching { JSONObject(prefs.homeDevices) }.getOrDefault(JSONObject())

    // ---------- vaizdas ----------

    private fun render() {
        val s = state
        val age = if (s.mode != PanelMode.LAPTOP && s.panel != null && s.cacheTime > 0) {
            (System.currentTimeMillis() - s.cacheTime) / 60_000
        } else {
            null
        }
        status.text = PanelFormat.modeText(s.mode, age) + (s.error?.let { "\n$it" } ?: "")
        status.setTextColor(if (s.mode == PanelMode.LAPTOP) OK else MUTED)
        content.removeAllViews()
        addDevices(s)
        addPc(s)
        addSecurity(s)
        addAutomations(s)
        addReminders(s)
        addNotes()
    }

    private fun addDevices(s: Loaded) {
        val cfg = homeConfig()
        val devices = s.panel?.optJSONObject("devices")
        val vac = devices?.optJSONObject("vacuum")
        val tv = devices?.optJSONObject("tv")
        val hasVacuum = cfg.optJSONObject("vacuum") != null || (vac != null && vac.optBoolean("configured", true) && vac.has("name"))
        val hasTv = cfg.optJSONObject("tv") != null || (tv != null && tv.optBoolean("configured", true) && tv.has("online"))
        val box = card("Namų įrenginiai")
        val canControl = s.mode != PanelMode.AWAY
        if (hasVacuum) {
            val name = vac?.optString("name")?.ifBlank { null } ?: cfg.optJSONObject("vacuum")?.optString("name")
                ?.ifBlank { null } ?: "Siurblys"
            val vacText = when {
                s.mode == PanelMode.LOCAL && s.vacuum != null -> s.vacuum
                vac != null && vac.has("state") -> buildString {
                    append("$name: ${vac.optString("state")}")
                    if (!vac.isNull("battery") && vac.has("battery")) append(", baterija ${vac.optInt("battery")}%")
                    if (s.mode != PanelMode.LAPTOP) append(" (paskutinė žinoma)")
                }
                else -> "$name: būsena nežinoma"
            }
            box.addView(line(vacText, TEXT))
            box.addView(buttons(canControl,
                "Siurbti" to { home("vacuum", "start", "įjunk siurblį") },
                "Pauzė" to { home("vacuum", "pause", "pristabdyk siurblį") },
                "Į bazę" to { home("vacuum", "dock", "siurbly, grįžk į bazę") },
            ))
        }
        if (hasTv) {
            val on = when {
                s.mode == PanelMode.LOCAL && s.tvOn != null -> s.tvOn
                tv != null && tv.has("online") && s.mode == PanelMode.LAPTOP -> tv.optBoolean("online")
                else -> null
            }
            box.addView(line("Televizorius: " + when (on) {
                true -> "įjungtas"
                false -> "išjungtas"
                null -> "būsena nežinoma"
            }, TEXT, top = dp(10)))
            box.addView(buttons(canControl,
                "Įjungti" to { home("tv", "on", "įjunk televizorių") },
                "Išjungti" to { home("tv", "off", "išjunk televizorių") },
            ))
            box.addView(buttons(canControl,
                "Tyliau" to { home("tv", "volume_down", "televizorius tyliau") },
                "Garsiau" to { home("tv", "volume_up", "televizorius garsiau") },
                "Nutildyti" to { home("tv", "mute", "nutildyk televizorių") },
            ))
        }
        if (!hasVacuum || !hasTv) {
            box.addView(line(
                if (!hasVacuum && !hasTv) "Siurblio ir televizoriaus telefone dar nėra. Būdami namie paspauskite " +
                    "„Ieškoti namų tinkle“ (televizorius turi būti įjungtas) arba įjunkite kompiuterį – telefonas " +
                    "nustatymus pasiims pats."
                else if (!hasVacuum) "Siurblio telefone dar nėra."
                else "Televizoriaus telefone dar nėra (paieškai jis turi būti įjungtas).",
                MUTED, top = dp(6),
            ))
            box.addView(buttons(true,
                "Ieškoti namų tinkle" to { runOnUiThread { setupHome() }; "" },
                "Siurblio tokenas" to { runOnUiThread { askVacuum(cfg.optJSONObject("vacuum")?.optString("ip").orEmpty()) }; "" },
            ))
        }
        if (!canControl && (hasVacuum || hasTv)) {
            box.addView(line("Ne namie ir be kompiuterio valdyti negalima: įjunk kompiuterį ir Tailscale.", MUTED, top = dp(6)))
        }
        content.addView(box)
    }

    private fun addPc(s: Loaded) {
        val box = card("Kompiuteris")
        val pc = s.panel?.optJSONObject("pc")
        if (s.mode != PanelMode.LAPTOP) {
            box.addView(line("Išjungtas arba nepasiekiamas.", MUTED))
        } else if (pc == null || pc.has("loading")) {
            box.addView(line("Matuojama...", MUTED))
        } else if (pc.has("error")) {
            box.addView(line(pc.optString("error"), MUTED))
        } else {
            box.addView(line(PanelFormat.load(num(pc, "cpu"), num(pc, "ram"), num(pc, "cpu_temp"), num(pc, "gpu_temp")), TEXT))
            val disks = pc.optJSONArray("disks")
            if (disks != null) {
                for (i in 0 until disks.length()) {
                    val d = disks.optJSONObject(i) ?: continue
                    box.addView(line(PanelFormat.disk(d.optString("drive"), d.optLong("free"), d.optLong("total")), TEXT))
                }
            }
            pc.optJSONObject("battery")?.let { b ->
                box.addView(line("Baterija ${b.optInt("percent")}%, " + if (b.optBoolean("plugged")) "kraunasi" else "nesikrauna", TEXT))
            }
            val notes = buildList {
                if (!pc.isNull("updates") && pc.optInt("updates") > 0) add("Windows atnaujinimų: ${pc.optInt("updates")}")
                if (pc.optBoolean("reboot")) add("reikia perkrauti")
                if (!pc.isNull("defender") && pc.has("defender") && !pc.optBoolean("defender")) add("Defender išjungtas!")
            }
            if (notes.isNotEmpty()) box.addView(line(notes.joinToString(" · "), WARN))
            box.addView(buttons(true, "Išsami ataskaita" to {
                val text = api().pcHealth()
                runOnUiThread { AlertDialog.Builder(this).setTitle("Kompiuteris").setMessage(text).setPositiveButton("Gerai", null).show() }
                ""
            }))
        }
        content.addView(box)
    }

    private fun addSecurity(s: Loaded) {
        val guard = s.panel?.optJSONObject("guard")
        val box = card("Kompiuterio apsauga")
        if (guard == null || guard.has("error") || guard.has("loading")) {
            box.addView(line("Būsena nežinoma.", MUTED))
        } else {
            val armed = guard.optBoolean("armed")
            val events = guard.optInt("events")
            box.addView(line(when {
                !armed -> "Išjungta."
                events > 0 -> "Įjungta. Kompiuteriu naudotasi $events kart${if (events == 1) "ą" else "us"}!"
                else -> "Įjungta, kompiuterio niekas nelietė."
            } + if (s.mode != PanelMode.LAPTOP) " (paskutinė žinoma)" else "", if (armed && events > 0) WARN else TEXT))
            box.addView(buttons(s.mode == PanelMode.LAPTOP,
                (if (armed) "Išjungti apsaugą" else "Įjungti apsaugą") to { api().security(!armed) }))
        }
        content.addView(box)
    }

    private fun addAutomations(s: Loaded) {
        val auto = s.panel?.optJSONObject("automations")
        val box = card("Automatizacijos")
        val live = s.mode == PanelMode.LAPTOP
        auto?.optJSONObject("presence")?.let { p ->
            if (!p.isNull("home") && p.has("home")) {
                box.addView(line(if (p.optBoolean("home")) "Jarvis žino, kad tu namie." else "Jarvis žino, kad tu ne namie.", MUTED))
            }
        }
        val rules = auto?.optJSONArray("rules")
        if (rules == null || rules.length() == 0) {
            box.addView(line(if (auto == null) "Automatizacijos matomos, kai pasiekiamas kompiuteris." else
                "Automatizacijų dar nėra. Pasakyk „Jarvis, kai išeinu iš namų, įjunk siurblį“.", MUTED))
        } else {
            for (i in 0 until rules.length()) {
                val r = rules.optJSONObject(i) ?: continue
                box.addView(automationRow(r, live))
            }
        }
        auto?.optString("error")?.takeIf { it.isNotBlank() && it != "null" }?.let {
            box.addView(line("config/automations.json klaida: $it", WARN))
        }
        if (!live) box.addView(line("Įjungti ir išjungti galima, kai pasiekiamas kompiuteris.", MUTED, top = dp(6)))
        content.addView(box)
    }

    private fun automationRow(r: JSONObject, live: Boolean): View {
        val id = r.optString("id")
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(6), 0, dp(6))
        }
        val texts = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        texts.addView(TextView(this).apply {
            text = r.optString("name", id)
            setTextColor(TEXT)
            textSize = 15f
        })
        r.optString("description").takeIf { it.isNotBlank() }?.let {
            texts.addView(TextView(this).apply {
                text = it.replaceFirstChar { c -> c.uppercase() }
                setTextColor(MUTED)
                textSize = 12f
            })
        }
        row.addView(texts, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(pill("▶") { button ->
            act(button) { api().runAutomation(id) }
        }.apply {
            isEnabled = live
            contentDescription = "Paleisti dabar"
        })
        val switch = SwitchCompat(this).apply {
            isChecked = r.optBoolean("enabled", true)
            isEnabled = live
            setPadding(dp(8), 0, 0, 0)
        }
        switch.setOnCheckedChangeListener { view, checked ->
            view.isEnabled = false
            lifecycleScope.launch {
                val result = withContext(Dispatchers.IO) { runCatching { api().setAutomation(id, checked) } }
                result.onFailure {
                    // Nepavyko: jungiklis grąžinamas atgal
                    view.setOnCheckedChangeListener(null)
                    view.isChecked = !checked
                    Toast.makeText(this@DashboardActivity, it.message ?: "Nepavyko.", Toast.LENGTH_LONG).show()
                }
                result.onSuccess { r.put("enabled", checked) }
                refresh()
            }
        }
        row.addView(switch)
        return row
    }

    private fun addReminders(s: Loaded) {
        val items = s.panel?.optJSONObject("reminders")?.optJSONArray("items")
        val box = card("Priminimai" + (items?.let { " (${it.length()})" } ?: ""))
        val live = s.mode == PanelMode.LAPTOP
        if (items == null || items.length() == 0) {
            box.addView(line(if (items == null) "Priminimai matomi, kai pasiekiamas kompiuteris." else
                "Priminimų nėra. Pasakyk „Jarvis, primink rytoj 9 paskambinti mamai“.", MUTED))
        }
        for (i in 0 until (items?.length() ?: 0)) {
            val r = items!!.optJSONObject(i) ?: continue
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(0, dp(4), 0, dp(4))
            }
            row.addView(TextView(this).apply {
                text = "${PanelFormat.due(r.optString("due"))} · ${r.optString("text")}"
                setTextColor(TEXT)
                textSize = 15f
            }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            val id = r.optLong("id", -1)
            if (id > 0) {
                row.addView(pill("✕") { button -> act(button) { api().cancelReminder(id) } }.apply {
                    isEnabled = live
                    contentDescription = "Atšaukti priminimą"
                })
            }
            box.addView(row)
        }
        content.addView(box)
    }

    private fun addNotes() {
        val box = card("Užrašai ir sąrašai")
        val notes = PhoneNotes.notes(prefs)
        val lists = PhoneNotes.lists(prefs)
        val open = lists.sumOf { l -> l.items.count { !it.done } }
        box.addView(line("Užrašų: ${notes.size} · sąrašuose nenupirkta / nepadaryta: $open", TEXT))
        notes.takeLast(3).reversed().forEach { box.addView(line("• ${it.text}", MUTED)) }
        box.addView(pill("Atidaryti užrašus ir sąrašus") {
            startActivity(Intent(this, NotesActivity::class.java))
        }.apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(42)).apply { topMargin = dp(6) }
        })
        content.addView(box)
    }

    // ---------- veiksmai ----------

    private fun home(device: String, action: String, phrase: String): String =
        HomeRemote.run(applicationContext, prefs, device, action, phrase)

    /** Veiksmas fone; atsakymas parodomas, o po kelių sekundžių skydelis atnaujinamas. */
    private fun act(button: View, work: () -> String) {
        button.isEnabled = false
        lifecycleScope.launch {
            val text = withContext(Dispatchers.IO) {
                runCatching(work).getOrElse { it.message ?: "Nepavyko." }
            }
            if (text.isNotBlank()) Toast.makeText(this@DashboardActivity, text, Toast.LENGTH_LONG).show()
            button.isEnabled = true
            delay(1_500)
            refresh()
        }
    }

    /** Siurblio ir televizoriaus paieška namų Wi-Fi tinkle be kompiuterio. */
    private fun setupHome() {
        Toast.makeText(this, "Ieškau siurblio ir televizoriaus namų tinkle...", Toast.LENGTH_SHORT).show()
        lifecycleScope.launch {
            val devices = HomeDevices(prefs)
            val found = withContext(Dispatchers.IO) { HomeDiscovery.scan(this@DashboardActivity) }
            if (!found.onWifi) {
                info("Prisijunkite prie namų Wi-Fi ir bandykite dar kartą.")
                return@launch
            }
            val lines = mutableListOf<String>()
            val tvIp = found.tvs.firstOrNull()
            val oldTv = homeConfig().optJSONObject("tv")?.optString("ip").orEmpty()
            when {
                tvIp == null -> lines += if (devices.hasTv) "Televizorius jau nustatytas." else
                    "Televizoriaus neradau: jis turi būti įjungtas ir tame pačiame Wi-Fi."
                tvIp == oldTv && devices.hasTv -> lines += "Televizorius jau nustatytas ($tvIp)."
                else -> {
                    Toast.makeText(this@DashboardActivity,
                        "Radau televizorių. Jei televizoriuje paklaus, spauskite „Leisti“.", Toast.LENGTH_LONG).show()
                    lines += withContext(Dispatchers.IO) {
                        runCatching { devices.setupTv(tvIp) }.getOrElse { "Televizorius: ${it.message ?: "nepavyko"}" }
                    }
                }
            }
            val vac = found.vacuums.firstOrNull()
            var askToken: String? = null
            when {
                vac == null -> lines += if (devices.hasVacuum) "Siurblys jau nustatytas." else
                    "Siurblio neradau. Jei žinote jo IP, spauskite „Siurblio tokenas“."
                vac.token != null -> lines += withContext(Dispatchers.IO) {
                    runCatching { devices.setupVacuum(vac.ip, vac.token) }.getOrElse { "Siurblys: ${it.message ?: "nepavyko"}" }
                }
                homeConfig().optJSONObject("vacuum")?.optString("ip") == vac.ip -> lines += "Siurblys jau nustatytas (${vac.ip})."
                else -> {
                    lines += "Radau siurblį (${vac.ip}), bet jis neatskleidžia savo rakto."
                    askToken = vac.ip
                }
            }
            AlertDialog.Builder(this@DashboardActivity)
                .setTitle("Namų įrenginiai")
                .setMessage(lines.joinToString("\n\n"))
                .setPositiveButton(if (askToken != null) "Įvesti tokeną" else "Gerai") { _, _ ->
                    askToken?.let { askVacuum(it) }
                }
                .show()
            refresh()
        }
    }

    /** Siurblio IP ir tokenas ranka (tokenas – tas pats, kaip kompiuterio .env JARVIS_VACUUM_TOKEN). */
    private fun askVacuum(ip: String) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(8), dp(20), 0)
        }
        val ipField = EditText(this).apply {
            hint = "Siurblio IP, pvz. 192.168.1.50"
            setText(ip)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
        }
        val tokenField = EditText(this).apply {
            hint = "Tokenas (32 simboliai)"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
        }
        box.addView(ipField)
        box.addView(tokenField)
        AlertDialog.Builder(this)
            .setTitle("Siurblys be kompiuterio")
            .setMessage("Tokenas yra kompiuterio .env faile (JARVIS_VACUUM_TOKEN). Įvesti reikia tik kartą.")
            .setView(box)
            .setPositiveButton("Išsaugoti") { _, _ ->
                val newIp = ipField.text.toString().trim()
                val token = tokenField.text.toString()
                lifecycleScope.launch {
                    val text = withContext(Dispatchers.IO) {
                        runCatching { HomeDevices(prefs).setupVacuum(newIp, token) }.getOrElse { it.message ?: "Nepavyko." }
                    }
                    info(text)
                    refresh()
                }
            }
            .setNegativeButton("Atšaukti", null)
            .show()
    }

    private fun info(text: String) {
        AlertDialog.Builder(this).setTitle("Namų įrenginiai").setMessage(text).setPositiveButton("Gerai", null).show()
    }

    // ---------- elementai ----------

    private fun num(o: JSONObject, key: String): Double? =
        if (!o.has(key) || o.isNull(key)) null else o.optDouble(key).takeUnless { it.isNaN() }

    private fun card(title: String): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundResource(R.drawable.bg_card)
        setPadding(dp(14), dp(10), dp(14), dp(12))
        layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            .apply { bottomMargin = dp(12) }
        addView(TextView(this@DashboardActivity).apply {
            text = title
            setTextColor(ACCENT)
            textSize = 16f
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, 0, 0, dp(6))
        })
    }

    private fun line(text: String, color: Int, top: Int = 0) = TextView(this).apply {
        this.text = text
        setTextColor(color)
        textSize = 14f
        setPadding(0, top + dp(2), 0, dp(2))
    }

    /** Mygtukų eilė vienodo pločio; kiekvienas veiksmas vykdomas fone ([act]). */
    private fun buttons(enabled: Boolean, vararg items: Pair<String, () -> String>): View {
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(6), 0, 0)
        }
        for ((label, work) in items) {
            row.addView(pill(label) { button -> act(button, work) }.apply { isEnabled = enabled },
                LinearLayout.LayoutParams(0, dp(42), 1f).apply {
                    marginStart = dp(3)
                    marginEnd = dp(3)
                })
        }
        return row
    }

    private fun pill(label: String, onClick: (View) -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setTextColor(TEXT)
        setBackgroundResource(R.drawable.bg_pill)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        minWidth = dp(48)
        minimumWidth = dp(48)
        setPadding(dp(8), 0, dp(8), 0)
        setOnClickListener { onClick(it) }
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    companion object {
        private const val REFRESH_MS = 20_000L
        private const val ACCENT = 0xFF4FD8FF.toInt()
        private const val TEXT = 0xFFD6ECFF.toInt()
        private const val MUTED = 0xFF5A7A99.toInt()
        private const val OK = 0xFF6FD9A8.toInt()
        private const val WARN = 0xFFFFB86B.toInt()
    }
}
