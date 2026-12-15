package lt.jarvis.android

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.BatteryManager
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.os.Vibrator
import android.util.Log
import androidx.core.app.NotificationCompat

/**
 * „Rasti telefoną“ iš kompiuterio HUD: telefonas garsiai skamba žadintuvo garsu (girdėti ir begarsiame
 * režime) ir vibruoja, kol paspaudžiama „Radau“ pranešime arba praeina minutė.
 */
object PhoneFinder {
    private const val TAG = "JarvisFinder"
    private const val CHANNEL_ID = "jarvis_find_phone"
    private const val NOTIFICATION_ID = 4900
    private const val RING_MS = 60_000L

    private val main = Handler(Looper.getMainLooper())
    private var player: MediaPlayer? = null
    private var vibrator: Vibrator? = null
    private var restoreVolume: Int? = null
    private var appContext: Context? = null
    private val stopLater = Runnable { stopNow() }

    fun ring(context: Context) {
        val app = context.applicationContext
        main.post { start(app) }
    }

    fun stop(context: Context) {
        appContext = appContext ?: context.applicationContext
        main.post { stopNow() }
    }

    private fun start(context: Context) {
        stopNow()
        appContext = context
        val audio = context.getSystemService(AudioManager::class.java)
        try {
            // Žadintuvo garsumas į maksimumą; po paieškos grąžinamas atgal
            restoreVolume = audio.getStreamVolume(AudioManager.STREAM_ALARM)
            audio.setStreamVolume(AudioManager.STREAM_ALARM, audio.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0)
        } catch (e: Exception) {
            Log.w(TAG, "volume", e)
            restoreVolume = null
        }
        val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
        try {
            player = MediaPlayer().apply {
                setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build(),
                )
                setDataSource(context, uri)
                isLooping = true
                prepare()
                start()
            }
        } catch (e: Exception) {
            Log.w(TAG, "ringtone", e)
            player?.release()
            player = null
        }
        try {
            vibrator = context.getSystemService(Vibrator::class.java)?.also {
                it.vibrate(VibrationEffect.createWaveform(longArrayOf(0, 800, 400), 0))
            }
        } catch (e: Exception) {
            Log.w(TAG, "vibrate", e)
        }
        showNotification(context)
        main.postDelayed(stopLater, RING_MS)
    }

    private fun stopNow() {
        main.removeCallbacks(stopLater)
        player?.let { runCatching { it.stop() }; it.release() }
        player = null
        vibrator?.cancel()
        vibrator = null
        val app = appContext ?: return
        restoreVolume?.let { v ->
            runCatching { app.getSystemService(AudioManager::class.java).setStreamVolume(AudioManager.STREAM_ALARM, v, 0) }
        }
        restoreVolume = null
        app.getSystemService(NotificationManager::class.java)?.cancel(NOTIFICATION_ID)
    }

    private fun showNotification(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL_ID) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "Telefono paieška", NotificationManager.IMPORTANCE_HIGH).apply {
                    description = "Kai kompiuteryje paspaudžiama „Rasti telefoną“"
                    setSound(null, null)  // garsą groja pati programėlė žadintuvo garsu
                },
            )
        }
        val found = PendingIntent.getBroadcast(
            context, NOTIFICATION_ID, Intent(context, FoundReceiver::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val b = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle("Ieškote telefono?")
            .setContentText("Aš čia! Paspauskite „Radau“, kad nutilčiau.")
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setOngoing(true)
            .setContentIntent(found)
            .setDeleteIntent(found)
            .addAction(0, "Radau", found)
        try {
            nm.notify(NOTIFICATION_ID, b.build())
        } catch (e: SecurityException) {
            Log.w(TAG, "Pranešimai neleidžiami", e)
        }
    }

    /** Pranešimo mygtukas „Radau“ (arba nubrauktas pranešimas): nutildo telefoną. */
    class FoundReceiver : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = stop(context)
    }

    /** Baterija ir įkrovimas kompiuterio HUD skydeliui. null – nepavyko nuskaityti. */
    fun battery(context: Context): Pair<Int, Boolean>? {
        val i = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return null
        val level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
        if (level < 0 || scale <= 0) return null
        val status = i.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        val charging = status == BatteryManager.BATTERY_STATUS_CHARGING || status == BatteryManager.BATTERY_STATUS_FULL
        return Pair(level * 100 / scale, charging)
    }
}
