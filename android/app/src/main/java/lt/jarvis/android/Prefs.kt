package lt.jarvis.android

import android.content.Context

/** Nustatymai telefone (privatus programėlės failas, kitos programos jo neskaito). */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("jarvis", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = sp.getString("server_url", "") ?: ""
        set(v) = sp.edit().putString("server_url", v.trim().trimEnd('/')).apply()

    var token: String
        get() = sp.getString("token", "") ?: ""
        set(v) = sp.edit().putString("token", v.trim()).apply()

    /**
     * Jarvio serveris debesyje (JARVIS_ROLE=cloud), pvz. https://jarvis.up.railway.app. Kai kompiuteris išjungtas,
     * telefonas klausia jo (Claude, atmintis, užrašai, priminimai). Slaptažodis tas pats JARVIS_TOKEN.
     */
    /** OBDeleven adapterio Bluetooth adresas („Rasti OBDeleven“ nustatymuose); tuščia – nenaudojamas. */
    var obdAddress: String
        get() = sp.getString("obd_address", "") ?: ""
        set(v) = sp.edit().putString("obd_address", v).apply()

    var obdName: String
        get() = sp.getString("obd_name", "") ?: ""
        set(v) = sp.edit().putString("obd_name", v).apply()

    var cloudUrl: String
        get() = sp.getString("cloud_url", "") ?: ""
        set(v) = sp.edit().putString("cloud_url", v.trim().trimEnd('/')).apply()

    val hasCloud: Boolean
        get() = cloudUrl.startsWith("https://") && token.length >= 24

    /** Paskutinis debesies serverio pranešimas, jau parodytas telefone (numeracija kita nei kompiuterio). */
    var lastCloudAlertId: Long
        get() = sp.getLong("last_cloud_alert_id", -1L)
        set(v) = sp.edit().putLong("last_cloud_alert_id", v).apply()

    /** Siurblio ir televizoriaus nustatymai iš kompiuterio (GET /home/devices), kad veiktų ir be jo. */
    var homeDevices: String
        get() = sp.getString("home_devices", "{}") ?: "{}"
        set(v) = sp.edit().putString("home_devices", v).apply()

    /** Pranešti kompiuteriui, kai išeinu iš namų ir grįžtu (automatizacijoms). */
    var reportPresence: Boolean
        get() = sp.getBoolean("report_presence", true)
        set(v) = sp.edit().putBoolean("report_presence", v).apply()

    /** Namų Wi-Fi „pirštų atspaudas“ (maršrutizatorius ir potinklis), kai paskutinį kartą atsiliepė siurblys ar TV. */
    var homeNetwork: String
        get() = sp.getString("home_network", "") ?: ""
        set(v) = sp.edit().putString("home_network", v).apply()

    /** openWakeWord slenkstis: didesnis = rečiau suveikia per klaidą, bet reikia aiškiau ištarti. */
    var threshold: Float
        get() = sp.getFloat("threshold", 0.5f)
        set(v) = sp.edit().putFloat("threshold", v).apply()

    /**
     * Ar žmogus nori, kad Jarvis klausytųsi: įjungta paleidus klausymą, išjungiama tik jam pačiam išjungus.
     * Jei klausymą sustabdė Android (perkrovimas, atnaujinimas, atmintis), atidarius programėlę jis grįžta pats.
     */
    var wantListening: Boolean
        get() = sp.getBoolean("want_listening", false)
        set(v) = sp.edit().putBoolean("want_listening", v).apply()

    /** Savininko „Hey Jarvis“ pavyzdžiai (WakeVoice.encode); tuščia – neįrašyti. Lieka tik telefone. */
    var wakeVoice: String
        get() = sp.getString("wake_voice", "") ?: ""
        set(v) = sp.edit().putString("wake_voice", v).apply()

    var speakReplies: Boolean
        get() = sp.getBoolean("speak_replies", true)
        set(v) = sp.edit().putBoolean("speak_replies", v).apply()

    /** „name“ – žodis „Jarvis“ (atpažįsta kompiuteris), „hey“ – „Hey Jarvis“ (atpažįsta telefonas). */
    var wakeMode: String
        get() = if (sp.getString("wake_mode", WAKE_NAME) == WAKE_HEY) WAKE_HEY else WAKE_NAME
        set(v) = sp.edit().putString("wake_mode", v).apply()

    val wakePhrase: String
        get() = if (wakeMode == WAKE_HEY) "„Hey Jarvis“" else "„Jarvis“"

    /** Anthropic API raktas: su juo telefonas kalbasi su Claude pats, kai kompiuteris išjungtas. */
    var anthropicKey: String
        get() = sp.getString("anthropic_key", "") ?: ""
        set(v) = sp.edit().putString("anthropic_key", v.trim()).apply()

    /** Kompiuterio serveris nustatytas (adresas ir slaptažodis). */
    val isConfigured: Boolean
        get() = serverUrl.startsWith("http") && token.length >= 24

    val hasClaudeKey: Boolean
        get() = anthropicKey.startsWith("sk-ant-")

    /** Nemokamas Google Gemini raktas (aistudio.google.com): AI telefone be mokamo Claude. */
    var geminiKey: String
        get() = sp.getString("gemini_key", "") ?: ""
        set(v) = sp.edit().putString("gemini_key", v.trim()).apply()

    val hasGeminiKey: Boolean
        get() = geminiKey.length >= 30

    /** Gemini balsas telefone: paruoštas (Charon, Algieba…) arba savas „voice_…“ (python -m jarvis.voice --design-voice). */
    var geminiVoice: String
        get() = sp.getString("gemini_voice", "")?.ifBlank { null } ?: GeminiVoice.DEFAULT_VOICE
        set(v) = sp.edit().putString("gemini_voice", v.trim()).apply()

    /** Kompiuterio Gemini balso nustatymai (GET /voice/phone), kad be kompiuterio kalbėtų tuo pačiu balsu. */
    var pcVoice: String
        get() = sp.getString("pc_voice", "") ?: ""
        set(v) = sp.edit().putString("pc_voice", v).apply()

    /**
     * Kuo kalbėti Gemini balsu telefone: kompiuterio balsas (raktas, balsas, modelis, stilius – tas pats
     * kaip kompiuteryje), o jei jo dar nėra – telefone įvestas raktas ir balsas. null – Gemini balso nėra.
     */
    val voiceConfig: VoiceConfig?
        get() = runCatching { VoiceConfig.fromPc(org.json.JSONObject(pcVoice)) }.getOrNull()
            ?: if (hasGeminiKey) VoiceConfig(geminiKey, geminiVoice) else null

    /** Miestas orams, kai jis nepasakytas. */
    var city: String
        get() = sp.getString("city", "")?.takeIf { it.isNotBlank() } ?: "Vilnius"
        set(v) = sp.edit().putString("city", v.trim()).apply()

    /** Po atsakymo dar kelias sekundes klausytis tęsinio, nesakant „Jarvis“. */
    var followUp: Boolean
        get() = sp.getBoolean("follow_up", true)
        set(v) = sp.edit().putBoolean("follow_up", v).apply()

    /** Kol Jarvis kalba, „Hey Jarvis“ / „Jarvis“ jį nutildo ir klausosi naujos komandos. */
    var bargeIn: Boolean
        get() = sp.getBoolean("barge_in", true)
        set(v) = sp.edit().putBoolean("barge_in", v).apply()

    /** Naujas žinutes (Messenger, Discord ir kt.) perskaityti balsu iš karto, kai jos ateina. */
    var announceMessages: Boolean
        get() = sp.getBoolean("announce_messages", true)
        set(v) = sp.edit().putBoolean("announce_messages", v).apply()

    /** Kompiuterio pranešimus (siurblys baigė, naujas laiškas, baigtas darbas...) rodyti telefone. */
    var phoneAlerts: Boolean
        get() = sp.getBoolean("phone_alerts", true)
        set(v) = sp.edit().putBoolean("phone_alerts", v).apply()

    /** Paskutinio parodyto kompiuterio pranešimo id (-1 – dar nė vieno, seni nerodomi). */
    var lastAlertId: Long
        get() = sp.getLong("last_alert_id", -1L)
        set(v) = sp.edit().putLong("last_alert_id", v).apply()

    /** Užrašų ir sąrašų kopija iš kompiuterio (GET /notes), kad matytųsi ir be ryšio. */
    var notesCache: String
        get() = sp.getString("notes_cache", "{}") ?: "{}"
        set(v) = sp.edit().putString("notes_cache", v).apply()

    /** Be ryšio padaryti užrašų pakeitimai (JSON masyvas), nusiunčiami kompiuteriui vėliau. */
    var notesPending: String
        get() = sp.getString("notes_pending", "[]") ?: "[]"
        set(v) = sp.edit().putString("notes_pending", v).apply()

    /** Paskutinis valdymo skydelio atsakymas iš kompiuterio (GET /panel), rodomas be ryšio. */
    var panelCache: String
        get() = sp.getString("panel_cache", "") ?: ""
        set(v) = sp.edit().putString("panel_cache", v).apply()

    /** Kada [panelCache] gautas (System.currentTimeMillis). */
    var panelCacheTime: Long
        get() = sp.getLong("panel_cache_time", 0L)
        set(v) = sp.edit().putLong("panel_cache_time", v).apply()

    /** Ką Jarvis įsiminė apie vartotoją (JSON masyvas, kopija iš kompiuterio ir telefono pakeitimai). */
    var memoryFacts: String
        get() = sp.getString("memory_facts", "[]") ?: "[]"
        set(v) = sp.edit().putString("memory_facts", v).apply()

    /** Telefone įsiminti faktai, dar nenusiųsti kompiuteriui. */
    var memoryAdd: String
        get() = sp.getString("memory_add", "[]") ?: "[]"
        set(v) = sp.edit().putString("memory_add", v).apply()

    /** Telefone pamiršti faktai, dar nenusiųsti kompiuteriui. */
    var memoryForget: String
        get() = sp.getString("memory_forget", "[]") ?: "[]"
        set(v) = sp.edit().putString("memory_forget", v).apply()

    /**
     * Jarvis gali veikti ir be kompiuterio, ir be jokio rakto: tada telefonas atlieka
     * paprastas komandas (laikas, orai, laikmačiai).
     */
    val canRun: Boolean
        get() = true

    /** Ar kompiuteris buvo pasiekiamas paskutinį kartą (kad įjungus klausymą režimas „Jarvis“ veiktų iškart). */
    var laptopWasOnline: Boolean
        get() = sp.getBoolean("laptop_was_online", false)
        set(v) = sp.edit().putBoolean("laptop_was_online", v).apply()

    companion object {
        const val WAKE_NAME = "name"
        const val WAKE_HEY = "hey"
    }
}
