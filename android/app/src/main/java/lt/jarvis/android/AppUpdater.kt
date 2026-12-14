package lt.jarvis.android

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.util.Log
import androidx.core.app.NotificationCompat
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Programėlė pati atsinaujina iš GitHub leidimo „android-latest“: kiekvieną kartą atidarius (ne dažniau nei kas
 * 2 min.) ir fone kas 6 valandas pažiūri version.json,
 * ir jei yra naujesnė versija – atsisiunčia APK ir įdiegia per Android PackageInstaller.
 * Pirmą kartą Android paprašo leisti diegti iš Jarvis ir patvirtinti; vėliau (Android 12+)
 * atnaujinimai įdiegiami be klausimų, nes Jarvis jau pats save įdiegė.
 */
object AppUpdater {
    private const val TAG = "JarvisUpdate"
    private const val BASE = "https://github.com/Almintas/jarvis/releases/download/android-latest"
    private const val CHECK_EVERY_MS = 6 * 60 * 60 * 1000L
    /** Atidarius programėlę tikrinama iškart, tik ne dažniau nei kas 2 min. (perjungiant langus). */
    const val ON_OPEN_MS = 2 * 60 * 1000L
    private const val RETRY_MS = 2 * 60 * 1000L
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
        Log.i(TAG, "Nauja versija $remote (įdiegta ${BuildConfig.VERSION_CODE})")
        if (!context.packageManager.canRequestPackageInstalls()) {
            // leidimą duos per kelias minutes – tada bandoma vėl, ne po 6 valandų
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putLong("checked_at", System.currentTimeMillis() - CHECK_EVERY_MS + RETRY_MS).apply()
            // Vienąkart reikia leisti: Nustatymai > Diegti nežinomas programas > Jarvis
            notify(
                context, "Yra nauja Jarvis versija",
                "Paliesk ir leisk Jarvis diegti atnaujinimus (vieną kartą).",
                Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}")),
            )
            return
        }
        val apk = File(context.cacheDir, "update.apk")
        apk.writeBytes(download("$BASE/jarvis.apk", 120_000))
        install(context, apk)
    }

    private fun install(context: Context, apk: File) {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(context.packageName)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
            }
        }
        val id = installer.createSession(params)
        installer.openSession(id).use { session ->
            session.openWrite("jarvis.apk", 0, apk.length()).use { out ->
                apk.inputStream().use { it.copyTo(out) }
                session.fsync(out)
            }
            val done = PendingIntent.getBroadcast(
                context, id, Intent(context, UpdateReceiver::class.java),
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE,
            )
            session.commit(done.intentSender)
        }
        apk.delete()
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

/** PackageInstaller praneša apie diegimą: jei reikia patvirtinimo, parodomas pranešimas „Įdiegti“. */
class UpdateReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirm = (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                } else {
                    intent.getParcelableExtra(Intent.EXTRA_INTENT)
                }) ?: return
                AppUpdater.notify(context, "Jarvis atnaujinimas paruoštas", "Paliesk, kad įdiegtum naują versiją.", confirm)
            }
            PackageInstaller.STATUS_SUCCESS -> Log.i("JarvisUpdate", "Atnaujinta")
            else -> Log.w("JarvisUpdate", "Diegimas nepavyko ($status): ${intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)}")
        }
    }
}
