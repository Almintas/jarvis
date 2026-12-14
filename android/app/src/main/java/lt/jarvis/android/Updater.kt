package lt.jarvis.android

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.util.Log
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.FileProvider
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * Atnaujinimai iš GitHub leidimo „android-latest“: version.json pasako naujausios versijos numerį,
 * jarvis.apk atsisiunčiamas į programėlės talpyklą ir atidaromas Android diegimo langas.
 * Android visada paprašo patvirtinti diegimą vienu paspaudimu – be to programėlė savęs atnaujinti negali.
 */
class Updater(private val context: Context) {

    data class Release(val versionCode: Int, val versionName: String)

    private val sp = context.getSharedPreferences("jarvis_update", Context.MODE_PRIVATE)

    /** Naujesnė versija arba null (jei nėra ar nepavyko patikrinti). Kviesti ne pagrindinėje gijoje. */
    fun check(): Release? {
        sp.edit().putLong("checked_at", System.currentTimeMillis()).apply()
        return try {
            val json = JSONObject(String(get(VERSION_URL, 10_000)))
            val release = Release(json.getInt("versionCode"), json.optString("versionName"))
            release.takeIf { it.versionCode > BuildConfig.VERSION_CODE }
        } catch (e: Exception) {
            Log.w(TAG, "check", e)
            null
        }
    }

    /** Ar jau laikas tikrinti (ne dažniau kaip kartą per [intervalMs]). */
    fun due(intervalMs: Long): Boolean =
        System.currentTimeMillis() - sp.getLong("checked_at", 0) > intervalMs

    /** Kad tas pats pasiūlymas nebūtų rodomas kiekvieną kartą atidarius programėlę. */
    var dismissedVersion: Int
        get() = sp.getInt("dismissed", 0)
        set(v) = sp.edit().putInt("dismissed", v).apply()

    /** Atsisiunčia APK. Kviesti ne pagrindinėje gijoje. */
    fun download(onProgress: (Int) -> Unit = {}): File {
        val dir = File(context.cacheDir, "updates").apply { mkdirs() }
        dir.listFiles()?.forEach { it.delete() }
        val file = File(dir, "jarvis.apk")
        val conn = open(APK_URL, 60_000)
        try {
            val total = conn.contentLengthLong
            conn.inputStream.use { input ->
                file.outputStream().use { out ->
                    val buf = ByteArray(64 * 1024)
                    var done = 0L
                    var lastPercent = -1
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        out.write(buf, 0, n)
                        done += n
                        if (total > 0) {
                            val percent = (done * 100 / total).toInt()
                            if (percent != lastPercent) onProgress(percent).also { lastPercent = percent }
                        }
                    }
                }
            }
        } finally {
            conn.disconnect()
        }
        if (file.length() < 100_000) throw IOException("Atsisiųstas failas per mažas")
        return file
    }

    /** Ar leista diegti programas iš Jarvis (vienkartinis Android nustatymas). */
    fun canInstall(): Boolean = context.packageManager.canRequestPackageInstalls()

    /** Atidaro Android nustatymą „Leisti diegti iš šio šaltinio“. */
    fun openInstallPermission() {
        context.startActivity(
            Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}"))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    /** Atidaro Android diegimo langą: lieka paspausti „Atnaujinti“. */
    fun install(apk: File) {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.updates", apk)
        context.startActivity(
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    private fun get(url: String, timeoutMs: Int): ByteArray {
        val conn = open(url, timeoutMs)
        try {
            return conn.inputStream.use { it.readBytes() }
        } finally {
            conn.disconnect()
        }
    }

    /** GitHub leidimų failai nukreipiami (302) į kitą serverį; nukreipimai sekami ranka. */
    private fun open(url: String, timeoutMs: Int): HttpURLConnection {
        var current = url
        repeat(5) {
            val conn = URL(current).openConnection() as HttpURLConnection
            conn.instanceFollowRedirects = false
            conn.connectTimeout = 10_000
            conn.readTimeout = timeoutMs
            conn.setRequestProperty("Cache-Control", "no-cache")
            val code = conn.responseCode
            if (code in 300..399) {
                current = URL(URL(current), conn.getHeaderField("Location")).toString()
                conn.disconnect()
                return@repeat
            }
            if (code !in 200..299) {
                conn.disconnect()
                throw IOException("GitHub grąžino $code")
            }
            return conn
        }
        throw IOException("Per daug nukreipimų")
    }

    companion object {
        private const val TAG = "JarvisUpdate"
        private const val BASE = "https://github.com/Almintas/jarvis/releases/download/android-latest"
        private const val VERSION_URL = "$BASE/version.json"
        private const val APK_URL = "$BASE/jarvis.apk"
        const val DAY_MS = 24 * 60 * 60_000L
        const val HOUR_MS = 60 * 60_000L
    }
}

/** Atnaujinimo langai (pasiūlymas, leidimas, atsisiuntimas) ekranams. */
object UpdateUi {
    /**
     * @param interactive vartotojas pats paspaudė „Tikrinti“: pranešti ir kai naujos versijos nėra,
     * rodyti net jau atmestą pasiūlymą.
     */
    fun checkAndOffer(activity: AppCompatActivity, interactive: Boolean) {
        val updater = Updater(activity)
        if (interactive) Toast.makeText(activity, "Tikrinama...", Toast.LENGTH_SHORT).show()
        activity.lifecycleScope.launch {
            val release = withContext(Dispatchers.IO) { updater.check() }
            if (activity.isFinishing) return@launch
            when {
                release == null -> if (interactive) {
                    Toast.makeText(
                        activity, "Įdiegta naujausia versija (0.1.${BuildConfig.VERSION_CODE})",
                        Toast.LENGTH_LONG,
                    ).show()
                }
                !interactive && release.versionCode == updater.dismissedVersion -> Unit
                else -> offer(activity, updater, release)
            }
        }
    }

    private fun offer(activity: AppCompatActivity, updater: Updater, release: Updater.Release) {
        AlertDialog.Builder(activity)
            .setTitle("Nauja Jarvis versija")
            .setMessage(
                "Yra nauja versija ${release.versionName} (dabar ${BuildConfig.VERSION_NAME}). " +
                    "Atsisiųsti ir įdiegti? Android paprašys patvirtinti diegimą. " +
                    "Po atnaujinimo atidarykite Jarvis ir vėl įjunkite klausymą.",
            )
            .setPositiveButton("Atnaujinti") { _, _ -> install(activity, updater) }
            .setNegativeButton("Vėliau") { _, _ -> updater.dismissedVersion = release.versionCode }
            .show()
    }

    private fun install(activity: AppCompatActivity, updater: Updater) {
        if (!updater.canInstall()) {
            AlertDialog.Builder(activity)
                .setTitle("Reikia leidimo")
                .setMessage(
                    "Vieną kartą leiskite Jarvis diegti programas: atsidariusiame lange įjunkite " +
                        "„Leisti iš šio šaltinio“, grįžkite ir paspauskite „Atnaujinti“ dar kartą.",
                )
                .setPositiveButton("Atidaryti nustatymus") { _, _ -> updater.openInstallPermission() }
                .setNegativeButton("Atšaukti", null)
                .show()
            return
        }
        val progress = AlertDialog.Builder(activity)
            .setTitle("Atnaujinama")
            .setMessage("Atsisiunčiama...")
            .setCancelable(false)
            .show()
        activity.lifecycleScope.launch {
            val apk = withContext(Dispatchers.IO) {
                runCatching {
                    updater.download { percent ->
                        activity.runOnUiThread { progress.setMessage("Atsisiunčiama... $percent %") }
                    }
                }
            }
            progress.dismiss()
            apk.onSuccess { updater.install(it) }.onFailure {
                Toast.makeText(
                    activity, "Nepavyko atsisiųsti: ${it.message}", Toast.LENGTH_LONG,
                ).show()
            }
        }
    }
}
