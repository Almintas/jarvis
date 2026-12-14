package lt.jarvis.android

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Mygtukai „Taip“ / „Ne“ pranešime „Gal įjungti nakties režimą?“: atsakymas nusiunčiamas kompiuteriui. */
class OfferReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val offer = intent.getLongExtra(EXTRA_OFFER, -1L)
        val accept = intent.getBooleanExtra(EXTRA_ACCEPT, false)
        val notification = intent.getIntExtra(EXTRA_NOTIFICATION, 0)
        if (offer < 0) return
        val pending = goAsync()
        Thread {
            try {
                val prefs = Prefs(context)
                val text = try {
                    JarvisApi(prefs.serverUrl, prefs.token).answerOffer(offer, accept)
                } catch (e: Exception) {
                    "Nepavyko: ${e.message ?: "kompiuteris nepasiekiamas"}"
                }
                PhoneAlerts.replace(context, notification, text)
            } finally {
                pending.finish()
            }
        }.start()
    }

    companion object {
        const val EXTRA_OFFER = "offer"
        const val EXTRA_ACCEPT = "accept"
        const val EXTRA_NOTIFICATION = "notification"
    }
}
