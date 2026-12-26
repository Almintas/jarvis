package lt.jarvis.android

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId

/** Vienas telefono priminimas ar laikmatis. @param timer laikmatis („po 5 min“), ne priminimas konkrečiu laiku. */
data class Reminder(val id: Int, val at: Long, val text: String, val timer: Boolean)

/**
 * Telefono priminimai ir laikmačiai per Android AlarmManager: suskamba ir tada, kai Jarvis klausymas
 * išjungtas ar telefonas perkrautas. Jei Jarvis klausosi, jis priminimą ir pasako balsu.
 * Tiksliam laikui reikia leidimo „Signalai ir priminimai“ (nustatymuose); be jo Android gali
 * priminimą šiek tiek pavėlinti.
 */
object Reminders {
    private const val TAG = "JarvisReminders"
    private const val FILE = "jarvis_reminders"
    private const val KEY = "items"
    const val CHANNEL = "jarvis_reminders"
    const val ACTION_FIRE = "lt.jarvis.android.REMINDER"
    const val EXTRA_ID = "id"
    private const val MAX = 50

    @Synchronized
    fun add(context: Context, at: Long, text: String, timer: Boolean): Reminder {
        val items = load(context).toMutableList()
        val id = (items.maxOfOrNull { it.id } ?: 0) + 1
        val r = Reminder(id, at, text.trim(), timer)
        items.add(r)
        save(context, items.sortedBy { it.at }.takeLast(MAX))
        schedule(context, r)
        return r
    }

    /** Būsimi priminimai, artimiausi pirmi. */
    @Synchronized
    fun upcoming(context: Context): List<Reminder> {
        val now = System.currentTimeMillis()
        return load(context).filter { it.at > now - 60_000 }.sortedBy { it.at }
    }

    /** Atšaukia priminimus. @return kiek atšaukta. */
    @Synchronized
    fun cancel(context: Context, all: Boolean, timersOnly: Boolean): List<Reminder> {
        val items = upcoming(context)
        val pool = if (timersOnly) items.filter { it.timer } else items
        val gone = if (all) pool else pool.take(1)
        if (gone.isEmpty()) return gone
        val am = context.getSystemService(AlarmManager::class.java)
        gone.forEach { am.cancel(pending(context, it.id)) }
        save(context, load(context).filter { r -> gone.none { it.id == r.id } })
        return gone
    }

    /** Po telefono perkrovimo ar programėlės atnaujinimo AlarmManager signalai dingsta: suplanuojame iš naujo. */
    @Synchronized
    fun rescheduleAll(context: Context) {
        val now = System.currentTimeMillis()
        val items = load(context)
        // Per perkrovimą praleisti priminimai suskamba iškart
        items.forEach { schedule(context, if (it.at < now) it.copy(at = now + 5_000) else it) }
    }

    /** Ar Android leidžia tikslius priminimus (Android 12+ – „Signalai ir priminimai“). */
    fun canBeExact(context: Context): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()

    private fun schedule(context: Context, r: Reminder) {
        val am = context.getSystemService(AlarmManager::class.java)
        val pi = pending(context, r.id)
        try {
            if (canBeExact(context)) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, r.at, pi)
            else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, r.at, pi)
        } catch (e: SecurityException) {
            Log.w(TAG, "exact alarm", e)
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, r.at, pi)
        }
    }

    private fun pending(context: Context, id: Int): PendingIntent = PendingIntent.getBroadcast(
        context, id,
        Intent(context, ReminderReceiver::class.java).setAction(ACTION_FIRE).putExtra(EXTRA_ID, id),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    /** Priminimo laikas atėjo: pranešimas su garsu, o jei Jarvis klausosi – ir balsu. */
    fun fire(context: Context, id: Int) {
        val r = synchronized(this) {
            val items = load(context)
            val hit = items.firstOrNull { it.id == id } ?: return
            save(context, items.filter { it.id != id })
            hit
        }
        val text = spoken(r)
        Log.i(TAG, text)
        val nm = context.getSystemService(NotificationManager::class.java)
        ensureChannel(context)
        nm.notify(
            3000 + r.id % 1000,
            NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(if (r.timer) "Jarvis laikmatis" else "Jarvis priminimas")
                .setContentText(text)
                .setStyle(NotificationCompat.BigTextStyle().bigText(text))
                .setCategory(NotificationCompat.CATEGORY_REMINDER)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setAutoCancel(true)
                .build(),
        )
        JarvisService.remind(text)
    }

    fun spoken(r: Reminder): String = when {
        r.text.isBlank() -> "Laikmatis baigėsi."
        else -> "Primenu: ${r.text.trimEnd('.', '!')}."
    }

    /** „Šiandien 18:30 paskambinti mamai; rytoj 9:00 nupirkti pieno.“ */
    fun describe(items: List<Reminder>, now: LocalDateTime = LocalDateTime.now()): String {
        if (items.isEmpty()) return "Priminimų ir laikmačių nėra."
        val shown = items.take(5).joinToString("; ") { r ->
            val at = LocalDateTime.ofInstant(Instant.ofEpochMilli(r.at), ZoneId.systemDefault())
            val what = r.text.ifBlank { "laikmatis" }
            "${ExtraCommands.describeWhen(at, now)} $what"
        }
        val more = items.size - 5
        val tail = if (more > 0) " Ir dar $more." else ""
        return "${shown.replaceFirstChar { it.uppercase() }}.$tail"
    }

    private fun ensureChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "Priminimai ir laikmačiai", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Jarvis priminimai ir laikmačiai: skamba net išjungus klausymą"
                setSound(
                    RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM),
                    AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build(),
                )
                enableVibration(true)
            },
        )
    }

    private fun load(context: Context): List<Reminder> {
        val raw = context.getSharedPreferences(FILE, Context.MODE_PRIVATE).getString(KEY, "[]") ?: "[]"
        val arr = runCatching { JSONArray(raw) }.getOrDefault(JSONArray())
        return (0 until arr.length()).mapNotNull { i ->
            val o = arr.optJSONObject(i) ?: return@mapNotNull null
            Reminder(o.optInt("id"), o.optLong("at"), o.optString("text"), o.optBoolean("timer"))
        }
    }

    private fun save(context: Context, items: List<Reminder>) {
        val arr = JSONArray()
        items.forEach {
            arr.put(JSONObject().put("id", it.id).put("at", it.at).put("text", it.text).put("timer", it.timer))
        }
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit().putString(KEY, arr.toString()).commit()
    }
}

/** Priminimo signalas, telefono perkrovimas ar programėlės atnaujinimas. */
class ReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            Reminders.ACTION_FIRE -> Reminders.fire(context, intent.getIntExtra(Reminders.EXTRA_ID, -1))
            Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED -> {
                Reminders.rescheduleAll(context)
                // Klausymo iš fono Android įjungti neleidžia, todėl bent parodoma, kad jis dingo
                if (Prefs(context).wantListening && JarvisStatus.state.value.phase == Phase.OFF) {
                    JarvisService.notifyStopped(context)
                }
            }
        }
    }
}
