package lt.jarvis.android

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.content.Context
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Ar klausymas nebuvo nutrūkęs be žinios (pvz. naktį): kas minutę įsimenama, kad mikrofonas dar veikia,
 * o vėl įjungus klausymą žurnale parašoma, nuo kada Jarvis negirdėjo ir kodėl Android jį sustabdė.
 */
object ListenGap {
    private const val PREFS = "jarvis_alive"
    private const val KEY = "alive_at"
    const val ALIVE_EVERY_MS = 60_000L
    private const val MIN_GAP_MS = 3 * 60_000L

    fun alive(context: Context) = prefs(context).edit().putLong(KEY, System.currentTimeMillis()).apply()

    /** Klausymą išjungė pats žmogus: tai ne nutrūkimas. */
    fun clear(context: Context) = prefs(context).edit().remove(KEY).apply()

    /** Klausymas pradedamas: jei prieš tai jis dingo pats, tai įrašoma į žurnalą. */
    fun report(context: Context) {
        val last = prefs(context).getLong(KEY, 0L)
        clear(context)
        val now = System.currentTimeMillis()
        if (!isGap(last, now)) return
        val reason = runCatching { reason(context, last, now) }.getOrDefault("priežastis nežinoma")
        val power = context.getSystemService(PowerManager::class.java)
        val battery = buildList {
            if (!power.isIgnoringBatteryOptimizations(context.packageName)) add("Jarviui neleista veikti fone be apribojimų")
            if (power.isPowerSaveMode) add("įjungtas baterijos taupymas")
        }
        val time = SimpleDateFormat("MM-dd HH:mm", Locale.US).format(Date(last))
        WakeLog.add(context, (listOf("Jarvis nesiklausė nuo $time: $reason") + battery).joinToString("; "))
    }

    internal fun isGap(last: Long, now: Long) = last > 0 && now - last >= MIN_GAP_MS

    private fun reason(context: Context, last: Long, now: Long): String {
        if (now - SystemClock.elapsedRealtime() > last) return "telefonas persikrovė"
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return "Android sustabdė programėlę"
        val exit = context.getSystemService(ActivityManager::class.java)
            .getHistoricalProcessExitReasons(context.packageName, 0, 5)
            .filter { it.timestamp >= last - ALIVE_EVERY_MS }
            .minByOrNull { it.timestamp } ?: return "priežastis nežinoma"
        return describe(exit.reason) + (exit.description?.let { " ($it)" } ?: "")
    }

    internal fun describe(reason: Int) = when (reason) {
        ApplicationExitInfo.REASON_LOW_MEMORY -> "Android sustabdė programėlę, nes trūko atminties"
        ApplicationExitInfo.REASON_CRASH, ApplicationExitInfo.REASON_CRASH_NATIVE -> "programėlė užstrigo dėl klaidos"
        ApplicationExitInfo.REASON_ANR -> "programėlė neatsakė, todėl Android ją uždarė"
        ApplicationExitInfo.REASON_USER_REQUESTED -> "programėlė sustabdyta arba atnaujinta"
        ApplicationExitInfo.REASON_EXCESSIVE_RESOURCE_USAGE -> "Android sustabdė programėlę dėl baterijos ar procesoriaus naudojimo"
        ApplicationExitInfo.REASON_PERMISSION_CHANGE -> "pasikeitė programėlės leidimai"
        ApplicationExitInfo.REASON_PACKAGE_UPDATED -> "programėlė atnaujinta"
        else -> "Android sustabdė programėlę (kodas $reason)"
    }

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
}
