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

    /** openWakeWord slenkstis: didesnis = rečiau suveikia per klaidą, bet reikia aiškiau ištarti. */
    var threshold: Float
        get() = sp.getFloat("threshold", 0.5f)
        set(v) = sp.edit().putFloat("threshold", v).apply()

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

    /** Jarvis gali veikti: arba su kompiuteriu, arba vienas telefone. */
    val canRun: Boolean
        get() = isConfigured || hasClaudeKey

    companion object {
        const val WAKE_NAME = "name"
        const val WAKE_HEY = "hey"
    }
}
