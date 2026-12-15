package lt.jarvis.android

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Log
import androidx.core.app.NotificationCompat
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Naujos versijos paieška GitHub leidime „android-latest“: kiekvieną kartą atidarius (ne dažniau nei kas
 * 2 min.) ir fone kas 6 valandas pažiūri version.json, ir jei yra naujesnė versija, parodo pranešimą.
 * Palietus jį, APK atsisiunčia naršyklė, o įdiegia pats Android.
 *
 * Programėlė pati APK nebesisiunčia ir nebediegia: Google Play Protect programėles, kurios iš interneto
 * atsisiunčia ir be klausimų įdiegia APK, laiko kenkėjiškomis („dropper“) ir blokuoja.
 */
object AppUpdater {
    private const val TAG = "JarvisUpdate"
    private const val BASE = "https://github.com/Almintas/jarvis/releases/download/android-latest"
    const val APK_URL = "$BASE/jarvis.apk"
    private const val CHECK_EVERY_MS = 6 * 60 * 60 * 1000L
    /** Atidarius programėlę tikrinama iškart, tik ne dažniau nei kas 2 min. (perjungiant langus). */
    const val ON_OPEN_MS = 2 * 60 * 1000L
    private const val CHANNEL_ID = "jarvis_update"
    private const val NOTIFICATION_ID = 7100
    private const val PREFS = "jarvis_update"
    private val busy = AtomicBoolean(false)

    /** Ar `remote` versija naujesnė už įdiegtą. */
    fun isNewer(remote: Int, installed: Int) = remote > installed

    /** Iš version.json („{"versionCode": 57}“) – versijos numeris arba null. */
    fun parseVersion(json: String): Int? =
        Regex("\"versionCode\"\\s*:\\s*(\\d{1,9})").find(json)?.groupValues?.get(1)?.toInt()?.takeIf { it > 0 }

    /** Ar laikas tikrinti: nuo paskutinio tikrinimo praėjo bent `everyMs`. */
    fun due(now: Long, checkedAt: Long, everyMs: Long) = now - checkedAt >= everyMs

    /** Patikrina fone, jei nuo paskutinio karto praėjo `everyMs` (numatyta 6 val.) arba `force`. */
    fun checkAsync(context: Context, force: Boolean = false, everyMs: Long = CHECK_EVERY_MS) {
        val app = context.applicationContext
        val sp = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (!force && !due(now, sp.getLong("checked_at", 0L), everyMs)) return
        if (!busy.compareAndSet(false, true)) return
        Thread {
            try {
                sp.edit().putLong("checked_at", now).apply()
                check(app)
            } catch (e: Exception) {
                Log.w(TAG, "check", e)
            } finally {
                busy.set(false)
            }
        }.start()
    }

    private fun check(context: Context) {
        val remote = parseVersion(String(download("$BASE/version.json", 20_000))) ?: return
        if (!isNewer(remote, BuildConfig.VERSION_CODE)) return
        val sp = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (sp.getInt("notified_version", 0) == remote) return  // apie tą pačią versiją pranešama vieną kartą
        sp.edit().putInt("notified_version", remote).apply()
        Log.i(TAG, "Nauja versija $remote (įdiegta ${BuildConfig.VERSION_CODE})")
        notify(
            context, "Yra nauja Jarvis versija",
            "Paliesk: naršyklė atsisiųs jarvis.apk, tada atidaryk jį ir spausk „Atnaujinti“.",
            Intent(Intent.ACTION_VIEW, Uri.parse(APK_URL)),
        )
    }

    private fun download(url: String, timeoutMs: Int): ByteArray {
        val conn = URL(url).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 15_000
            conn.readTimeout = timeoutMs
            conn.instanceFollowRedirects = true
            val code = conn.responseCode
            if (code !in 200..299) throw java.io.IOException("$url: $code")
            return conn.inputStream.use { it.readBytes() }
        } finally {
            conn.disconnect()
        }
    }

    fun notify(context: Context, title: String, text: String, intent: Intent) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Jarvis atnaujinimai", NotificationManager.IMPORTANCE_DEFAULT),
        )
        val pi = PendingIntent.getActivity(
            context, NOTIFICATION_ID, intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        nm.notify(
            NOTIFICATION_ID,
            NotificationCompat.Builder(context, CHANNEL_ID)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(NotificationCompat.BigTextStyle().bigText(text))
                .setAutoCancel(true)
                .setContentIntent(pi)
                .build(),
        )
    }
}
