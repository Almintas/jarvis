package lt.jarvis.android

import android.util.Log
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URL
import java.net.URLEncoder
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * Siurblys ir LG televizorius tiesiai iš telefono, kai kompiuteris išjungtas (telefonas turi būti namų Wi-Fi).
 * Nustatymus (IP, tokeną, televizoriaus raktą) telefonas pasiima iš kompiuterio, kol šis įjungtas: GET /home/devices.
 */
class HomeDevices(private val prefs: Prefs) {
    private var miio: Pair<String, Miio>? = null

    private fun config(): JSONObject = runCatching { JSONObject(prefs.homeDevices) }.getOrDefault(JSONObject())

    val vacuumName: String
        get() = config().optJSONObject("vacuum")?.optString("name")?.ifBlank { null } ?: "Siurbikas"

    /** YouTube paskyrų vardai televizoriaus „Kas žiūri?“ lango tvarka (JARVIS_TV_YOUTUBE_ACCOUNTS kompiuteryje). */
    val youtubeAccounts: List<String>
        get() = config().optJSONObject("tv")?.optJSONArray("youtube_accounts")?.let { a ->
            (0 until a.length()).map { a.optString(it).trim() }.filter { it.isNotEmpty() }
        }.orEmpty()

    private fun tvList(key: String): List<String> =
        config().optJSONObject("tv")?.optJSONArray(key)?.let { a ->
            (0 until a.length()).map { a.optString(it).trim() }.filter { it.isNotEmpty() }
        }.orEmpty()

    /** Go3 profiliai (ekrano tvarka) ir kanalai (numerių tvarka): JARVIS_TV_GO3_PROFILES / _CHANNELS kompiuteryje. */
    val go3Profiles: List<String> get() = tvList("go3_profiles")
    val go3Channels: List<String> get() = tvList("go3_channels")

    fun parse(text: String): HomeCommand? = HomeCommands.parse(text, vacuumName, youtubeAccounts, go3Profiles, go3Channels)

    val hasVacuum: Boolean get() = config().optJSONObject("vacuum") != null
    val hasTv: Boolean get() = config().optJSONObject("tv") != null

    private fun save(key: String, value: JSONObject) {
        val cfg = config()
        cfg.put(key, value)
        prefs.homeDevices = cfg.toString()
    }

    // ---------------- Nustatymai be kompiuterio ----------------

    /**
     * Siurblys be kompiuterio: IP (rastas tinkle) ir tokenas (32 simboliai, tas pats kaip JARVIS_VACUUM_TOKEN).
     * Patikrina, ar siurblys atsako su šiuo raktu, ir sužino jo modelį.
     */
    fun setupVacuum(ip: String, token: String, name: String = vacuumName): String {
        val t = token.trim().lowercase().filter { it.isLetterOrDigit() }
        if (!Regex("[0-9a-f]{32}").matches(t)) throw HomeException("Tokenas turi būti 32 simbolių (0-9, a-f).")
        val info = Miio(ip.trim(), t).send("miIO.info") as? JSONObject
        val model = info?.optString("model").orEmpty()
        save("vacuum", JSONObject().put("ip", ip.trim()).put("token", t).put("name", name).put("model", model))
        miio = null
        return "Siurblys prijungtas" + if (model.isNotBlank()) " ($model)." else "."
    }

    /**
     * Televizorius be kompiuterio: susiejama (televizoriuje paspauskite „Leisti“) ir sužinomas MAC adresas,
     * kad vėliau jį būtų galima įjungti per Wake-on-LAN.
     */
    fun setupTv(ip: String): String {
        val old = config().optJSONObject("tv")
        val keep = if (old?.optString("ip") == ip) old else null
        val t = JSONObject().put("ip", ip).put("kind", "webos")
            .put("mac", keep?.optString("mac").orEmpty())
            .put("client_key", keep?.optString("client_key").orEmpty())
            .put("netcast_key", "")
            .put("youtube_accounts", old?.optJSONArray("youtube_accounts") ?: JSONArray())
            .put("go3_app", keep?.optString("go3_app").orEmpty())
            .put("go3_profiles", old?.optJSONArray("go3_profiles") ?: JSONArray())
            .put("go3_channels", old?.optJSONArray("go3_channels") ?: JSONArray())
        save("tv", t)
        val mac = session(ip, t).use { s ->
            val info = s.request("ssap://com.webos.service.connectionmanager/getinfo", null)
            listOf("wiredInfo", "wifiInfo").firstNotNullOfOrNull { k ->
                info.optJSONObject(k)?.optString("macAddress")?.takeIf { it.count { c -> c.isLetterOrDigit() } == 12 }
            }.orEmpty()
        }
        val cfg = config()
        cfg.optJSONObject("tv")?.let { if (mac.isNotBlank()) it.put("mac", mac) }
        prefs.homeDevices = cfg.toString()
        return if (mac.isNotBlank() || t.optString("mac").isNotBlank()) "Televizorius prijungtas."
        else "Televizorius prijungtas, bet MAC adreso nesužinojau: įjungti jį balsu galės tik kompiuteris."
    }

    /** Komanda -> atsakymas, arba null, jei tai ne siurblio ar televizoriaus komanda. */
    fun handle(text: String): String? {
        val cmd = parse(text) ?: return null
        return try {
            when (cmd) {
                is HomeCommand.Vacuum -> vacuum(cmd.action)
                is HomeCommand.Tv -> tv(cmd)
            }
        } catch (e: HomeException) {
            e.message
        } catch (e: Exception) {
            Log.e(TAG, "home", e)
            "Nepavyko: ${e.message ?: "nežinoma klaida"}."
        }
    }

    // ---------------- Siurblys ----------------

    private fun vacuum(action: String): String {
        val v = config().optJSONObject("vacuum")
            ?: return "Siurblio telefone dar nėra. Valdymo skydelyje paspauskite „Ieškoti namų tinkle“ arba įjunkite kompiuterį."
        val name = v.optString("name", "Siurbikas")
        val client = client(v.getString("ip"), v.getString("token"))
        val model = v.optString("model")
        if (model.startsWith("roborock.") || model.startsWith("rockrobo.")) {
            when (action) {
                "status" -> {
                    val st = (client.send("get_status") as? JSONArray)?.optJSONObject(0) ?: JSONObject()
                    val state = ROBOROCK[st.optInt("state", -1)] ?: "nežinomos būsenos"
                    return "$name $state, baterija ${st.optInt("battery")} procentų."
                }
                "dock" -> { client.send("app_stop"); client.send("app_charge") }
                "start" -> client.send("app_start")
                "pause" -> client.send("app_pause")
                else -> client.send("app_stop")
            }
            return done(name, action)
        }
        val spec = v.optJSONObject("spec") ?: JSONObject()
        fun ids(key: String, fallback: IntArray?): IntArray? =
            spec.optJSONArray(key)?.let { intArrayOf(it.getInt(0), it.getInt(1)) } ?: fallback
        if (action == "status") {
            val status = ids("status", intArrayOf(2, 1))!!
            val battery = ids("battery", intArrayOf(3, 1))!!
            val params = JSONArray()
                .put(JSONObject().put("did", "0").put("siid", status[0]).put("piid", status[1]))
                .put(JSONObject().put("did", "1").put("siid", battery[0]).put("piid", battery[1]))
            val result = client.send("get_properties", params) as? JSONArray ?: JSONArray()
            var state = ""
            var level = -1
            for (i in 0 until result.length()) {
                val item = result.getJSONObject(i)
                if (item.optInt("code", 0) != 0) continue
                when (item.optString("did")) {
                    "0" -> state = statusText(spec.optJSONObject("status_names")?.optString(item.optString("value")).orEmpty())
                    "1" -> level = item.optInt("value", -1)
                }
            }
            val parts = listOfNotNull(if (state.isNotEmpty()) "$name $state" else name,
                if (level >= 0) "baterija $level ${PhoneTools.plural(level.toLong(), "procentas", "procentai", "procentų")}" else null)
            return parts.joinToString(", ") + "."
        }
        val target = when (action) {
            "start" -> ids("start", intArrayOf(2, 1))
            "dock" -> ids("dock", intArrayOf(3, 1))
            "pause" -> ids("pause", null) ?: ids("stop", intArrayOf(2, 2))
            else -> ids("stop", null) ?: ids("pause", intArrayOf(2, 2))
        }!!
        val result = client.send(
            "action",
            JSONObject().put("did", "jarvis").put("siid", target[0]).put("aiid", target[1]).put("in", JSONArray()),
        )
        val code = (result as? JSONObject)?.optInt("code", 0) ?: 0
        if (code != 0) return "Siurblys šios komandos nepriėmė (kodas $code)."
        return done(name, action)
    }

    private fun client(ip: String, token: String): Miio {
        miio?.let { (k, c) -> if (k == "$ip/$token") return c }
        return Miio(ip, token).also { miio = "$ip/$token" to it }
    }

    private fun done(name: String, action: String) = when (action) {
        "start" -> "$name pradeda valyti."
        "dock" -> "$name grįžta į bazę."
        else -> "$name sustabdytas."
    }

    // ---------------- Televizorius ----------------

    private fun tv(cmd: HomeCommand.Tv): String {
        val t = config().optJSONObject("tv")
            ?: return "Televizoriaus telefone dar nėra. Valdymo skydelyje paspauskite „Ieškoti namų tinkle“ arba įjunkite kompiuterį."
        val ip = t.getString("ip")
        if (cmd.action == "on") {
            val mac = t.optString("mac")
            if (mac.isBlank()) return "Nežinau televizoriaus MAC adreso, todėl įjungti negaliu."
            wakeOnLan(mac, ip)
            return "Įjungiu televizorių."
        }
        val mac = t.optString("mac")
        val canWake = cmd.action !in NO_AUTO_WAKE && mac.isNotBlank()
        // „Įjunk televizorių ir YouTube“: televizorius dar išjungtas – pirma pažadiname, tada vykdome
        val woke = canWake && !reachable(ip, t.optString("kind")) && run { wakeAndWait(ip, mac, t.optString("kind")); true }
        val reply = try {
            dispatch(ip, t, cmd)
        } catch (e: HomeException) {
            if (e.message != TV_OFF || !canWake || woke) throw e
            wakeAndWait(ip, mac, t.optString("kind"))
            dispatch(ip, t, cmd)
        }
        return reply
    }

    private fun dispatch(ip: String, t: JSONObject, cmd: HomeCommand.Tv): String {
        val netcast = when (t.optString("kind")) {
            "netcast" -> true
            "webos" -> false
            else -> !portOpen(ip, 3001) && !portOpen(ip, 3000) && portOpen(ip, 8080)
        }
        return if (netcast) netcast(ip, t.optString("netcast_key"), cmd) else webos(ip, t, cmd)
    }

    private fun reachable(ip: String, kind: String): Boolean = when (kind) {
        "netcast" -> listOf(8080)
        "webos" -> listOf(3001, 3000)
        else -> listOf(3001, 3000, 8080)
    }.any { portOpen(ip, it) }

    /** Wake-on-LAN (kartojamas kas 5 s) ir laukimas, kol televizorius priims komandas. */
    private fun wakeAndWait(ip: String, mac: String, kind: String) {
        val deadline = System.currentTimeMillis() + BOOT_WAIT_MS
        var nextWake = 0L
        while (System.currentTimeMillis() < deadline) {
            if (System.currentTimeMillis() >= nextWake) {
                wakeOnLan(mac, ip)
                nextWake = System.currentTimeMillis() + 5_000
            }
            if (reachable(ip, kind)) {
                Thread.sleep(BOOT_SETTLE_MS)
                return
            }
            Thread.sleep(1_000)
        }
        throw HomeException(WAKE_FAILED)
    }

    private fun session(ip: String, t: JSONObject) = WebOsSession(ip, t.optString("client_key")) { newKey ->
        val cfg = config()
        cfg.optJSONObject("tv")?.put("client_key", newKey)
        prefs.homeDevices = cfg.toString()
    }

    /**
     * YouTube „Kas žiūri?“ lange nueina iki reikiamos paskyros pultelio mygtukais ir ją patvirtina
     * (kaip kompiuterio jarvis/tv.py). Jei YouTube neatidarytas – pirma jį atidaro.
     */
    private fun pickAccount(ip: String, t: JSONObject, value: String): String {
        val accounts = youtubeAccounts
        val index = HomeCommands.accountIndex(value, accounts)
            ?: return if (accounts.isNotEmpty()) "Neradau paskyros „$value“. Yra: ${accounts.joinToString(", ")}."
            else "Nežinau paskyrų vardų. Sakykite, kelintą paskyrą pasirinkti, pvz. „pasirink antrą paskyrą“."
        session(ip, t).use { s ->
            val app = s.request("ssap://com.webos.applicationManager/getForegroundAppInfo", null)
            if (app.optString("appId") != APPS.getValue("youtube").first) {
                s.request("ssap://system.launcher/launch", JSONObject().put("id", APPS.getValue("youtube").first))
                Thread.sleep(PICKER_WAIT_MS)
            }
            // Pirma į patį kairį kraštą, tada į reikiamą paskyrą ir patvirtinti
            s.buttons(List(4) { "LEFT" } + List(index - 1) { "RIGHT" } + "ENTER")
        }
        return if (index <= accounts.size) "Renkuosi YouTube paskyrą „${accounts[index - 1]}“."
        else "Renkuosi $index-ą YouTube paskyrą."
    }

    // ---------------- Go3 televizoriuje (kaip jarvis/tv.py) ----------------

    /** Go3 programėlės ID televizoriuje: iš kompiuterio arba surandamas tarp įdiegtų ir įsimenamas. */
    private fun go3App(s: WebOsSession, t: JSONObject, required: Boolean = true): String {
        t.optString("go3_app").takeIf { it.isNotBlank() }?.let { return it }
        val apps = s.request("ssap://com.webos.applicationManager/listApps", null).optJSONArray("apps") ?: JSONArray()
        val id = (0 until apps.length()).map { apps.getJSONObject(it) }
            .filter { HomeCommands.plain(it.optString("title")).startsWith("go3") }
            .minByOrNull { it.optString("title").length }?.optString("id").orEmpty()
        if (id.isBlank()) {
            if (required) throw HomeException("Televizoriuje neradau Go3 programėlės.")
            return ""
        }
        t.put("go3_app", id)
        val cfg = config()
        cfg.optJSONObject("tv")?.put("go3_app", id)
        prefs.homeDevices = cfg.toString()
        return id
    }

    private fun foreground(s: WebOsSession) =
        s.request("ssap://com.webos.applicationManager/getForegroundAppInfo", null).optString("appId")

    /** Atidaro Go3 (restart – iš naujo, kad atsirastų profilių langas). @return true, jei teko paleisti. */
    private fun go3Open(s: WebOsSession, t: JSONObject, restart: Boolean): Boolean {
        val app = go3App(s, t)
        val running = foreground(s) == app
        if (running && !restart) return false
        if (running) s.request("ssap://system.launcher/close", JSONObject().put("id", app))
        s.request("ssap://system.launcher/launch", JSONObject().put("id", app))
        return true
    }

    private fun go3Profile(ip: String, t: JSONObject, value: String): String {
        val profiles = go3Profiles
        val index = HomeCommands.accountIndex(value, profiles)
            ?: return if (profiles.isNotEmpty()) "Neradau Go3 profilio „$value“. Yra: ${profiles.joinToString(", ")}."
            else "Nežinau Go3 profilių vardų. Sakykite, kelintą profilį pasirinkti, pvz. „Go3 antras profilis“."
        session(ip, t).use { s ->
            go3Open(s, t, restart = true)
            Thread.sleep(GO3_WAIT_MS)
            s.buttons(List(5) { "LEFT" } + List(index - 1) { "RIGHT" } + "ENTER")
        }
        return if (index <= profiles.size) "Įjungiu Go3, profilis „${profiles[index - 1]}“." else "Įjungiu Go3, $index-as profilis."
    }

    private fun go3Channel(ip: String, t: JSONObject, value: String, amount: Int): String {
        val channels = go3Channels
        val number = amount.takeIf { it in 1..999 } ?: HomeCommands.go3ChannelNumber(value, channels)
            ?: return if (channels.isNotEmpty()) "Neradau Go3 kanalo „$value“. Sakykite kanalo numerį arba vieną iš: " +
                "${channels.take(10).joinToString(", ")}."
            else "Sakykite kanalo numerį, pvz. „Go3 penktas kanalas“."
        session(ip, t).use { s ->
            if (go3Open(s, t, restart = false)) {
                Thread.sleep(GO3_WAIT_MS)
                if (go3Profiles.isNotEmpty()) {
                    s.buttons(listOf("ENTER")) // profilių langas: pirmas (paryškintas) profilis
                    Thread.sleep(GO3_HOME_WAIT_MS)
                }
            }
            s.buttons(number.toString().map { it.toString() }, gapMs = 250)
        }
        val name = channels.getOrNull(number - 1)
        return if (name != null) "Go3 perjungiu į $name." else "Go3 perjungiu į $number kanalą."
    }

    private fun webos(ip: String, t: JSONObject, cmd: HomeCommand.Tv): String {
        if (cmd.action == "youtube_account") {
            // vardas yra tik tarp Go3 profilių – Go3 profilis
            if (HomeCommands.accountIndex(cmd.value, youtubeAccounts) == null &&
                HomeCommands.accountIndex(cmd.value, go3Profiles) != null && go3Profiles.isNotEmpty()
            ) return go3Profile(ip, t, cmd.value)
            return pickAccount(ip, t, cmd.value)
        }
        when (cmd.action) {
            "go3" -> {
                session(ip, t).use { s -> go3Open(s, t, restart = false) }
                return "Atidarau Go3 televizoriuje."
            }
            "go3_profile" -> return go3Profile(ip, t, cmd.value)
            "go3_channel" -> return go3Channel(ip, t, cmd.value, cmd.amount)
            "channel_up", "channel_down" -> session(ip, t).use { s ->
                val go3 = go3App(s, t, required = false)
                if (go3.isNotBlank() && foreground(s) == go3) {
                    // Go3 tiesioginėje TV kanalus perjungia pultelio CH+/CH- mygtukai
                    val n = cmd.amount.coerceIn(1, 20)
                    s.buttons(List(n) { if (cmd.action == "channel_up") "CHANNELUP" else "CHANNELDOWN" })
                    return if (cmd.action == "channel_up") "Kitas Go3 kanalas." else "Ankstesnis Go3 kanalas."
                }
            }
        }
        val step = cmd.amount.coerceIn(1, 20).takeIf { cmd.amount > 0 } ?: 3
        val (calls, reply) = when (cmd.action) {
            "off" -> listOf("ssap://system/turnOff" to null) to "Išjungiu televizorių."
            "volume_up" -> List(step) { "ssap://audio/volumeUp" to null } to "Televizorius garsiau."
            "volume_down" -> List(step) { "ssap://audio/volumeDown" to null } to "Televizorius tyliau."
            "set_volume" -> listOf("ssap://audio/setVolume" to JSONObject().put("volume", cmd.amount.coerceIn(0, 100))) to
                "Televizoriaus garsas ${cmd.amount.coerceIn(0, 100)}."
            "mute" -> listOf("ssap://audio/setMute" to JSONObject().put("mute", true)) to "Televizorius nutildytas."
            "channel_up" -> listOf("ssap://tv/channelUp" to null) to "Kitas kanalas."
            "channel_down" -> listOf("ssap://tv/channelDown" to null) to "Ankstesnis kanalas."
            "play" -> listOf("ssap://media.controls/play" to null) to "Tęsiu."
            "pause" -> listOf("ssap://media.controls/pause" to null) to "Pauzė."
            "pair" -> listOf("ssap://system.notifications/createToast" to JSONObject().put("message", "Jarvis prijungtas")) to
                "Televizorius susietas su Jarvis."
            "input" -> {
                val id = "HDMI_" + (cmd.value.filter(Char::isDigit).ifEmpty { "1" })
                listOf("ssap://tv/switchInput" to JSONObject().put("inputId", id)) to "Perjungiu į ${id.replace('_', ' ')}."
            }
            "open_app" -> {
                val app = APPS[cmd.value] ?: return "Nežinau, kaip atidaryti „${cmd.value}“."
                listOf("ssap://system.launcher/launch" to JSONObject().put("id", app.first)) to "Atidarau ${app.second} televizoriuje."
            }
            "youtube" -> {
                val video = if (cmd.value.isNotBlank()) firstVideo(cmd.value) else null
                val payload = JSONObject().put("id", "youtube.leanback.v4")
                if (video != null && youtubeAccounts.isNotEmpty()) {
                    // YouTube dar neatidarytas: „Kas žiūri?“ lange nuoroda į video pasimestų (kaip jarvis/tv.py)
                    session(ip, t).use { s ->
                        if (foreground(s) != APPS.getValue("youtube").first) {
                            s.request("ssap://system.launcher/launch", JSONObject().put("id", APPS.getValue("youtube").first))
                            Thread.sleep(PICKER_WAIT_MS)
                            val last = t.optInt("youtube_account", 1).coerceIn(1, 9)
                            s.buttons(List(4) { "LEFT" } + List(last - 1) { "RIGHT" } + "ENTER")
                            Thread.sleep(PROFILE_SETTLE_MS)
                        }
                    }
                }
                if (video != null) payload.put("contentId", video).put("params", JSONObject().put("contentTarget", "v=$video"))
                listOf("ssap://system.launcher/launch" to payload) to
                    (if (video != null) "Paleidžiu YouTube televizoriuje: ${cmd.value}." else "Atidarau YouTube televizoriuje.")
            }
            else -> return "Šios komandos televizorius nepalaiko."
        }
        session(ip, t).use { session -> calls.forEach { (uri, payload) -> session.request(uri, payload) } }
        return reply
    }

    private fun netcast(ip: String, key: String, cmd: HomeCommand.Tv): String {
        val codes = mapOf("off" to 1, "volume_up" to 24, "volume_down" to 25, "mute" to 26, "channel_up" to 27,
            "channel_down" to 28, "play" to 33, "pause" to 34, "input" to 47)
        val code = codes[cmd.action] ?: return "Senas LG televizorius šios komandos nepalaiko."
        if (key.isBlank()) return "Senam LG televizoriui reikia poravimo kodo: susiekite jį per kompiuterį."
        fun post(path: String, xml: String): Int {
            val conn = URL("http://$ip:8080$path").openConnection() as HttpURLConnection
            try {
                conn.requestMethod = "POST"
                conn.connectTimeout = 4000
                conn.readTimeout = 5000
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/atom+xml")
                conn.setRequestProperty("User-Agent", "Linux/2.6.18 UDAP/2.0")
                conn.outputStream.use { it.write(xml.toByteArray()) }
                return conn.responseCode
            } finally {
                conn.disconnect()
            }
        }
        try {
            val head = "<?xml version=\"1.0\" encoding=\"utf-8\"?>"
            if (post("/roap/api/auth", "$head<auth><type>AuthReq</type><value>$key</value></auth>") != 200) {
                return "Televizorius nepriėmė poravimo kodo."
            }
            val times = if (cmd.action.startsWith("volume")) (cmd.amount.takeIf { it > 0 } ?: 3).coerceAtMost(20) else 1
            repeat(times) {
                post("/roap/api/command", "$head<command><name>HandleKeyInput</name><value>$code</value></command>")
            }
        } catch (e: IOException) {
            throw HomeException(TV_OFF)
        }
        return mapOf("off" to "Išjungiu televizorių.", "volume_up" to "Televizorius garsiau.",
            "volume_down" to "Televizorius tyliau.", "channel_up" to "Kitas kanalas.",
            "channel_down" to "Ankstesnis kanalas.", "pause" to "Pauzė.", "play" to "Tęsiu.")[cmd.action] ?: "Gerai."
    }

    /** Pirmas YouTube paieškos rezultatas (video ID); be interneto – null. */
    /** YouTube paieška; „naujausias X video“ – naujausias to kanalo įrašas iš RSS srauto (kaip jarvis/tv.py). */
    private fun firstVideo(query: String): String? = try {
        val (text, newest) = HomeCommands.youtubeSearch(query)
        val searchUrl = "https://www.youtube.com/results?search_query=" + URLEncoder.encode(text, "UTF-8")
        val html = fetch(searchUrl)
        val video = Regex("\"videoRenderer\":\\{\"videoId\":\"([\\w-]{11})\"").find(html)
        var result = video?.groupValues?.get(1)
        if (newest) {
            val channel = Regex("\"channelRenderer\":\\{\"channelId\":\"(UC[\\w-]{22})\"").find(html)
            val channelId = if (channel != null && (video == null || channel.range.first < video.range.first)) {
                channel.groupValues[1]
            } else video?.let {
                Regex("\"browseId\":\"(UC[\\w-]{22})\"")
                    .find(html.substring(it.range.last, minOf(html.length, it.range.last + 8000)))?.groupValues?.get(1)
            }
            val latest = channelId?.let { id ->
                try {
                    Regex("<yt:videoId>([\\w-]{11})</yt:videoId>")
                        .find(fetch("https://www.youtube.com/feeds/videos.xml?channel_id=$id"))?.groupValues?.get(1)
                } catch (e: IOException) {
                    null
                }
            } ?: Regex("\"videoRenderer\":\\{\"videoId\":\"([\\w-]{11})\"")
                .find(fetch("$searchUrl&sp=CAI%3D"))?.groupValues?.get(1)
            result = latest ?: result
        }
        result
    } catch (e: IOException) {
        null
    }

    private fun fetch(url: String): String {
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.connectTimeout = 5000
        conn.readTimeout = 6000
        conn.setRequestProperty("Accept-Language", "lt,en;q=0.8")
        conn.setRequestProperty("Cookie", "SOCS=CAI")
        return conn.inputStream.use { String(it.readBytes()) }
    }

    companion object {
        private const val TAG = "JarvisHome"
        const val TV_OFF = "Televizorius išjungtas arba nepasiekiamas. Ar telefonas namų Wi-Fi tinkle?"
        // Kiek laukti, kol atsidarys YouTube „Kas žiūri?“ langas
        private const val BOOT_WAIT_MS = 35_000L // kiek laukti, kol televizorius po Wake-on-LAN atsibus
        private const val BOOT_SETTLE_MS = 4_000L // atsibudus webOS dar krauna programėlių paleidiklį
        private val NO_AUTO_WAKE = setOf("on", "off", "pair", "status")
        const val WAKE_FAILED = "Siunčiau įjungimo signalą, bet televizorius neatsibudo. Televizoriaus nustatymuose " +
            "įjunkite „Įjungti per Wi-Fi“ (Bendrieji → Įrenginiai → TV valdymas; senesniuose – „Mobile TV On“)."
        private const val PICKER_WAIT_MS = 7_000L
        private const val PROFILE_SETTLE_MS = 3_000L
        private const val GO3_WAIT_MS = 10_000L // Go3 kraunasi lėčiau nei YouTube
        private const val GO3_HOME_WAIT_MS = 6_000L

        /**
         * Kompiuterio nustatymai (GET /home/devices) sujungiami su telefone esamais: ko kompiuteris neturi
         * (pvz. telefone rastas televizorius ar įvestas siurblio tokenas), tas lieka; televizoriaus raktas
         * ir MAC iš telefono lieka, jei kompiuteris savų dar neturi.
         */
        /** Pasiima nustatymus iš kompiuterio ir sujungia su telefone esamais. */
        fun syncFrom(prefs: Prefs, api: JarvisApi) {
            val laptop = JSONObject(api.homeDevices())
            val phone = runCatching { JSONObject(prefs.homeDevices) }.getOrDefault(JSONObject())
            prefs.homeDevices = merge(phone, laptop).toString()
        }

        fun merge(phone: JSONObject, laptop: JSONObject): JSONObject {
            val out = JSONObject(phone.toString())
            for (key in listOf("vacuum", "tv")) {
                val fresh = laptop.optJSONObject(key) ?: continue
                val old = phone.optJSONObject(key)
                if (key == "tv" && old != null && old.optString("ip") == fresh.optString("ip")) {
                    for (k in listOf("client_key", "mac", "go3_app")) {
                        if (fresh.optString(k).isBlank() && old.optString(k).isNotBlank()) fresh.put(k, old.optString(k))
                    }
                }
                out.put(key, fresh)
            }
            return out
        }
        private val APPS = mapOf(
            "youtube" to ("youtube.leanback.v4" to "YouTube"), "netflix" to ("netflix" to "Netflix"),
            "spotify" to ("spotify-beehive" to "Spotify"), "prime" to ("amazon" to "Prime Video"),
            "disney" to ("com.disney.disneyplus-prod" to "Disney+"), "browser" to ("com.webos.app.browser" to "naršyklę"),
        )
        private val ROBOROCK = mapOf(
            2 to "miega", 3 to "stovi ir laukia", 5 to "valo", 6 to "grįžta į bazę", 8 to "kraunasi bazėje",
            10 to "sustabdytas", 12 to "turi klaidą", 100 to "stovi bazėje, pilnai įkrautas",
        )
        private val STATUS = listOf(
            "go charging" to "grįžta į bazę", "returning" to "grįžta į bazę",
            "charging completed" to "stovi bazėje, pilnai įkrautas", "fully charged" to "stovi bazėje, pilnai įkrautas",
            "charging" to "kraunasi bazėje", "mopping" to "plauna grindis", "sweep" to "valo", "clean" to "valo",
            "pause" to "sustabdytas", "idle" to "stovi ir laukia", "sleep" to "miega", "error" to "turi klaidą",
        )

        fun statusText(description: String): String {
            val d = description.lowercase()
            return STATUS.firstOrNull { it.first in d }?.second ?: description
        }

        /** Su ip – ir į namų tinklo transliacijos adresą (pvz. 192.168.1.255), ne tik 255.255.255.255. */
        fun wakeOnLan(mac: String, ip: String = "") {
            val raw = mac.filter { it.isLetterOrDigit() }
            if (raw.length != 12) throw HomeException("Neteisingas televizoriaus MAC adresas.")
            val macBytes = Miio.hex(raw.lowercase())
            val packet = ByteArray(6) { 0xff.toByte() } + (1..16).flatMap { macBytes.toList() }.toByteArray()
            val targets = listOf("255.255.255.255") +
                listOfNotNull(ip.trim().takeIf { Regex("""\d+\.\d+\.\d+\.\d+""").matches(it) }
                    ?.substringBeforeLast('.')?.plus(".255"))
            DatagramSocket().use { s ->
                s.broadcast = true
                for (target in targets) for (port in listOf(9, 7)) {
                    try {
                        s.send(DatagramPacket(packet, packet.size, InetAddress.getByName(target), port))
                    } catch (e: IOException) {
                        Log.w(TAG, "Wake-on-LAN į $target nepavyko", e)
                    }
                }
            }
        }

        fun portOpen(ip: String, port: Int) = try {
            Socket().use { it.connect(InetSocketAddress(ip, port), 1000); true }
        } catch (e: IOException) {
            false
        }
    }
}

/** webOS WebSocket ryšys: registracija su raktu (ar patvirtinimu televizoriuje) ir užklausos. */
private class WebOsSession(ip: String, key: String, onNewKey: (String) -> Unit) : AutoCloseable {
    private val inbox = LinkedBlockingQueue<String>()
    private val socket: WebSocket
    private var counter = 0

    init {
        socket = open(ip) ?: throw HomeException(HomeDevices.TV_OFF)
        val register = JSONObject(REGISTER)
        if (key.isNotBlank()) register.getJSONObject("payload").put("client-key", key)
        socket.send(register.toString())
        val deadline = System.currentTimeMillis() + if (key.isBlank()) 60_000 else 10_000
        while (true) {
            val left = deadline - System.currentTimeMillis()
            val raw = if (left > 0) inbox.poll(left, TimeUnit.MILLISECONDS) else null
            if (raw == null) {
                close()
                throw HomeException("Televizoriuje ryšio niekas nepatvirtino. Spauskite pulteliu „Leisti“.")
            }
            if (raw == CLOSED) throw HomeException(HomeDevices.TV_OFF)
            val msg = JSONObject(raw)
            if (msg.optString("type") == "registered") {
                val newKey = msg.optJSONObject("payload")?.optString("client-key").orEmpty()
                if (newKey.isNotEmpty() && newKey != key) onNewKey(newKey)
                break
            }
            if (msg.optString("type") == "error") {
                close()
                throw HomeException("Televizorius atmetė ryšį.")
            }
        }
    }

    private fun open(ip: String): WebSocket? {
        for (url in listOf("wss://$ip:3001", "ws://$ip:3000")) {
            val opened = LinkedBlockingQueue<Boolean>()
            val ws = CLIENT.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) { opened.offer(true) }
                override fun onMessage(webSocket: WebSocket, text: String) { inbox.offer(text) }
                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    opened.offer(false)
                    inbox.offer(CLOSED)
                }
                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) { inbox.offer(CLOSED) }
            })
            if (opened.poll(6, TimeUnit.SECONDS) == true) return ws
            ws.cancel()
            inbox.clear()
        }
        return null
    }

    /** @return atsakymo „payload“ (tuščias, jei jo nėra). */
    fun request(uri: String, payload: JSONObject?): JSONObject {
        val id = "jarvis_${counter++}"
        val req = JSONObject().put("type", "request").put("id", id).put("uri", uri)
        if (payload != null) req.put("payload", payload)
        socket.send(req.toString())
        while (true) {
            val raw = inbox.poll(8, TimeUnit.SECONDS) ?: throw HomeException("Televizorius neatsakė laiku.")
            if (raw == CLOSED) throw HomeException(HomeDevices.TV_OFF)
            val msg = JSONObject(raw)
            if (msg.optString("id") != id) continue
            if (msg.optString("type") == "error") throw HomeException("Televizorius nepriėmė komandos.")
            return msg.optJSONObject("payload") ?: JSONObject()
        }
    }

    /** Pultelio mygtukai (LEFT, RIGHT, UP, DOWN, ENTER, BACK, HOME) per webOS mygtukų lizdą. */
    fun buttons(names: List<String>, gapMs: Long = 350) {
        val url = request("ssap://com.webos.service.networkinput/getPointerInputSocket", null).optString("socketPath")
        if (url.isBlank()) throw HomeException("Televizorius neleido spausti pultelio mygtukų.")
        val opened = LinkedBlockingQueue<Boolean>()
        val pad = CLIENT.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) { opened.offer(true) }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) { opened.offer(false) }
        })
        try {
            if (opened.poll(6, TimeUnit.SECONDS) != true) throw HomeException(HomeDevices.TV_OFF)
            for (name in names) {
                if (!pad.send("type:button\nname:$name\n\n")) throw HomeException(HomeDevices.TV_OFF)
                Thread.sleep(gapMs)
            }
        } finally {
            pad.close(1000, null)
        }
    }

    override fun close() {
        socket.close(1000, null)
    }

    companion object {
        private const val CLOSED = "\u0000closed"

        // Televizoriaus sertifikatas pasirašytas jo paties: tikriname tik namų tinkle, tik šiam ryšiui
        private val TRUST_ALL = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {}
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {}
            override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
        }
        private val CLIENT: OkHttpClient = OkHttpClient.Builder()
            .sslSocketFactory(
                SSLContext.getInstance("TLS").apply { init(null, arrayOf<TrustManager>(TRUST_ALL), SecureRandom()) }.socketFactory,
                TRUST_ALL,
            )
            .hostnameVerifier { _, _ -> true }
            .connectTimeout(5, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.SECONDS)
            .build()

        private val PERMISSIONS = listOf(
            "LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_MEDIA_PLAYBACK",
            "CONTROL_POWER", "READ_INSTALLED_APPS", "CONTROL_INPUT_TV", "READ_INPUT_DEVICE_LIST", "READ_TV_CHANNEL_LIST",
            "WRITE_NOTIFICATION_TOAST", "READ_CURRENT_CHANNEL", "READ_RUNNING_APPS", "READ_POWER_STATE",
            "CONTROL_TV_SCREEN", "CONTROL_MOUSE_AND_KEYBOARD",
        )
        private val REGISTER: String = JSONObject()
            .put("type", "register").put("id", "register_0")
            .put("payload", JSONObject()
                .put("forcePairing", false).put("pairingType", "PROMPT")
                .put("manifest", JSONObject()
                    .put("manifestVersion", 1).put("appVersion", "1.1")
                    .put("permissions", JSONArray(PERMISSIONS))
                    .put("signed", JSONObject()
                        .put("appId", "lt.jarvis").put("vendorId", "lt.jarvis").put("created", "20261214")
                        .put("localizedAppNames", JSONObject().put("", "Jarvis"))
                        .put("localizedVendorNames", JSONObject().put("", "Jarvis"))
                        .put("permissions", JSONArray(PERMISSIONS)).put("serial", "jarvis"))
                    .put("signatures", JSONArray().put(JSONObject().put("signatureVersion", 1).put("signature", "jarvis")))))
            .toString()
    }
}
