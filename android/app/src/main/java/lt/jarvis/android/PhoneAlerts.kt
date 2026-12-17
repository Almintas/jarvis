package lt.jarvis.android

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.util.Log
import androidx.core.app.NotificationCompat
import org.json.JSONObject

/**
 * Kompiuterio pranešimai telefone: siurblys baigė valyti, naujas laiškas, baigtas ilgas darbas, priminimai,
 * kompiuterio būklė ir apsauga. Telefonas juos pasiima iš GET /announcements (per Tailscale, bet kur).
 */
object PhoneAlerts {
    private const val TAG = "JarvisAlerts"
    private const val CHANNEL_ID = "jarvis_alerts"
    private const val BASE_ID = 5000

    val TITLES = mapOf(
        "reminder" to "Priminimas",
        "calendar" to "Kalendorius",
        "mail" to "Naujas laiškas",
        "important_mail" to "Svarbus laiškas",
        "suggestion" to "Jarvis siūlo",
        "vacuum" to "Siurblys",
        "job" to "Darbas baigtas",
        "morning" to "Rytinė santrauka",
        "pc_health" to "Kompiuteris",
        "security" to "Apsauga",
        "automation" to "Automatizacija",
        "update" to "Jarvio atnaujinimas",
    )

    fun title(kind: String): String = TITLES[kind] ?: "Jarvis"

    /**
     * Paima naujus pranešimus ir juos parodo. Kviečiama kas ~15 s, kai kompiuteris (ar debesis) pasiekiamas.
     * @param cloud pranešimai iš debesies serverio (kai kompiuteris išjungtas): jų numeracija atskira. */
    fun poll(context: Context, prefs: Prefs, api: JarvisApi, cloud: Boolean = false) {
        fun setLast(v: Long) {
            if (cloud) prefs.lastCloudAlertId = v else prefs.lastAlertId = v
        }
        val after = if (cloud) prefs.lastCloudAlertId else prefs.lastAlertId
        var data = api.announcements(maxOf(after, 0L))
        val serverLast = data.optLong("last_id")
        if (after < 0) {
            // Pirmą kartą seni pranešimai nerodomi
            setLast(serverLast)
            return
        }
        // Serveris persikrovė ir numeruoja iš naujo: imame viską nuo pradžių
        if (after > serverLast) data = api.announcements(0)
        val arr = data.optJSONArray("items") ?: org.json.JSONArray()
        val items = (0 until arr.length()).map { arr.getJSONObject(it) }
        setLast(maxOf(serverLast, items.maxOfOrNull { it.optLong("id") } ?: 0L))
        for (item in items) show(context, api, item)
    }

    fun show(context: Context, api: JarvisApi?, item: JSONObject) {
        val kind = item.optString("kind")
        // „Rasti telefoną“ iš kompiuterio HUD: ne paprastas pranešimas, o garsus skambėjimas
        if (kind == "find_phone") return PhoneFinder.ring(context)
        // Kompiuteris atsinaujino: gal ir programėlės nauja versija jau paskelbta – pasitikriname iškart
        if (kind == "update") AppUpdater.checkAsync(context, force = true)
        val text = item.optString("text").ifBlank { return }
        ensureChannel(context)
        val open = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val b = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title(kind))
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setContentIntent(open)
            .setPriority(if (kind == "security") NotificationCompat.PRIORITY_MAX else NotificationCompat.PRIORITY_HIGH)
        // Nuotrauka (pvz. apsaugos kameros) – parsisiunčiama su slaptažodžiu
        val image = item.optString("image")
        if (image.startsWith("/") && api != null) {
            try {
                val bytes = api.bytes(image)
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.let { bmp ->
                    b.setLargeIcon(bmp)
                    b.setStyle(NotificationCompat.BigPictureStyle().bigPicture(bmp).setSummaryText(text))
                }
            } catch (e: Exception) {
                Log.w(TAG, "image", e)
            }
        }
        val id = BASE_ID + (item.optLong("id") % 1000).toInt()
        // Automatizacijos klausimas („Gal įjungti nakties režimą?“): atsakyti galima tiesiai iš pranešimo
        if (item.has("offer")) {
            val offer = item.optLong("offer")
            for ((label, accept) in listOf("Taip" to true, "Ne" to false)) {
                val intent = Intent(context, OfferReceiver::class.java)
                    .putExtra(OfferReceiver.EXTRA_OFFER, offer)
                    .putExtra(OfferReceiver.EXTRA_ACCEPT, accept)
                    .putExtra(OfferReceiver.EXTRA_NOTIFICATION, id)
                val pi = PendingIntent.getBroadcast(
                    context, id * 2 + (if (accept) 1 else 0), intent,
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                b.addAction(0, label, pi)
            }
        }
        try {
            context.getSystemService(NotificationManager::class.java).notify(id, b.build())
        } catch (e: SecurityException) {
            Log.w(TAG, "Pranešimai neleidžiami", e)
        }
    }

    /** Pakeičia pranešimą atsakymu (pvz. po „Taip“: „Nakties režimas įjungtas.“). */
    fun replace(context: Context, id: Int, text: String) {
        ensureChannel(context)
        val b = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle("Jarvis")
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
        try {
            context.getSystemService(NotificationManager::class.java).notify(id, b.build())
        } catch (e: SecurityException) {
            Log.w(TAG, "Pranešimai neleidžiami", e)
        }
    }

    private fun ensureChannel(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL_ID) != null) return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Jarvis pranešimai", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Siurblys baigė valyti, nauji laiškai, baigti darbai kompiuteryje, priminimai"
            },
        )
    }
}
