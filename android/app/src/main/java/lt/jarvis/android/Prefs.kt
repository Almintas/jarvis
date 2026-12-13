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

    val isConfigured: Boolean
        get() = serverUrl.startsWith("http") && token.length >= 24
}
