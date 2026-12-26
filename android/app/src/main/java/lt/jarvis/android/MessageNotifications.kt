package lt.jarvis.android

import android.app.Notification
import android.app.PendingIntent
import android.app.RemoteInput
import android.content.Context
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.os.Build
import android.os.Bundle
import android.os.Parcelable
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import android.util.Log
import androidx.core.app.NotificationManagerCompat

/** Žinutė iš pranešimo. @param reply pranešimo „Atsakyti“ veiksmas (jei programa jį turi). */
data class Message(
    val key: String,
    val app: String,
    val sender: String,
    val text: String,
    val time: Long,
    val reply: Notification.Action?,
) {
    fun spoken(): String = "$sender per $app: ${text.trimEnd('.', '!', '?')}."
}

/** Neperskaitytos žinutės (tik atmintyje: išjungus telefoną dingsta). */
object MessageStore {
    private val unread = ArrayList<Message>()
    private var lastRead: Message? = null
    private var lastReadAt = 0L

    /** @return true, jei žinutė nauja (ne to paties pranešimo atnaujinimas su tuo pačiu tekstu). */
    @Synchronized
    fun add(m: Message): Boolean {
        if (unread.any { it.key == m.key && it.text == m.text }) return false
        unread.add(m)
        while (unread.size > MAX) unread.removeAt(0)
        return true
    }

    /** Pranešimas nuimtas (vartotojas jį atidarė ar nubraukė): žinutė laikoma perskaityta. */
    @Synchronized
    fun remove(key: String) {
        unread.removeAll { it.key == key }
    }

    @Synchronized
    fun takeUnread(): List<Message> {
        val list = unread.toList()
        unread.clear()
        if (list.isNotEmpty()) {
            lastRead = list.last()
            lastReadAt = System.currentTimeMillis()
        }
        return list
    }

    @Synchronized
    fun markRead(m: Message) {
        unread.removeAll { it.key == m.key && it.text == m.text }
        lastRead = m
        lastReadAt = System.currentTimeMillis()
    }

    /** Paskutinė perskaityta žinutė, į kurią galima atsakyti (ne senesnė nei 10 minučių). */
    @Synchronized
    fun lastRead(): Message? = lastRead?.takeIf { System.currentTimeMillis() - lastReadAt < REPLY_WINDOW_MS }

    /** Atsako per pranešimo „Atsakyti“ laukelį (kaip atsakant iš pranešimų juostos). */
    fun sendReply(context: Context, m: Message, text: String): Boolean {
        val action = m.reply ?: return false
        val inputs = action.remoteInputs ?: return false
        val intent = Intent()
        val results = Bundle()
        for (input in inputs) results.putCharSequence(input.resultKey, text)
        RemoteInput.addResultsToIntent(inputs, intent, results)
        return try {
            action.actionIntent.send(context, 0, intent)
            true
        } catch (e: PendingIntent.CanceledException) {
            Log.w("JarvisMessages", "reply", e)
            false
        }
    }

    private const val MAX = 30
    private const val REPLY_WINDOW_MS = 10 * 60_000L
}

/**
 * Skaito pranešimus iš Messenger, Discord, WhatsApp, SMS ir kitų pokalbių programų, kad Jarvis galėtų
 * jas perskaityti balsu ir atsakyti. Leidimą vartotojas įjungia Android nustatymuose („Prieiga prie pranešimų“).
 */
class MessageNotifications : NotificationListenerService() {

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        try {
            val m = toMessage(sbn) ?: return
            if (!MessageStore.add(m)) return
            Log.i(TAG, "Žinutė iš ${m.sender} (${m.app})")
            if (Prefs(this).announceMessages) JarvisService.announce(m)
        } catch (e: Exception) {
            Log.w(TAG, "onNotificationPosted", e)
        }
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification) {
        MessageStore.remove(sbn.key)
    }

    private fun toMessage(sbn: StatusBarNotification): Message? {
        if (sbn.packageName == packageName || sbn.isOngoing) return null
        val n = sbn.notification
        if (n.flags and Notification.FLAG_GROUP_SUMMARY != 0) return null
        val extras = n.extras
        val template = extras.getString(Notification.EXTRA_TEMPLATE).orEmpty()
        if (!isConversation(sbn.packageName, n.category, "MessagingStyle" in template, replyAction(n) != null)) return null

        // Pokalbio stiliaus pranešimas: paskutinė žinutė ir jos siuntėjas
        var sender = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString().orEmpty()
        var text = (extras.getCharSequence(Notification.EXTRA_TEXT) ?: extras.getCharSequence(Notification.EXTRA_BIG_TEXT))
            ?.toString().orEmpty()
        lastStyleMessage(extras)?.let { b ->
            b.getCharSequence("text")?.toString()?.takeIf { it.isNotBlank() }?.let { text = it }
            val who = b.getCharSequence("sender")?.toString()
                ?: personName(b)
            if (!who.isNullOrBlank()) {
                val group = extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)?.toString()
                sender = if (!group.isNullOrBlank() && group != who) "$who grupėje $group" else who
            }
        }
        if (text.isBlank() || sender.isBlank()) return null
        return Message(
            key = sbn.key,
            app = appName(sbn, extras),
            sender = sender.take(80),
            text = text.take(400),
            time = sbn.postTime,
            reply = replyAction(n),
        )
    }

    @Suppress("DEPRECATION")
    private fun lastStyleMessage(extras: Bundle): Bundle? {
        val arr: Array<Parcelable>? = extras.getParcelableArray(Notification.EXTRA_MESSAGES)
        return arr?.lastOrNull() as? Bundle
    }

    @Suppress("DEPRECATION")
    private fun personName(b: Bundle): String? =
        (b.getParcelable<android.app.Person>("sender_person"))?.name?.toString()

    @Suppress("DEPRECATION")
    private fun appName(sbn: StatusBarNotification, extras: Bundle): String {
        APPS[sbn.packageName]?.let { return it }
        val info = extras.getParcelable<ApplicationInfo>("android.appInfo")
        return runCatching {
            if (info != null) packageManager.getApplicationLabel(info).toString()
            else packageManager.getApplicationLabel(packageManager.getApplicationInfo(sbn.packageName, 0)).toString()
        }.getOrDefault("telefoną")
    }

    private fun replyAction(n: Notification): Notification.Action? {
        val actions = (n.actions ?: emptyArray()) + Notification.WearableExtender(n).actions.toTypedArray()
        val withInput = actions.filter { !it.remoteInputs.isNullOrEmpty() }
        return withInput.firstOrNull { Build.VERSION.SDK_INT >= 28 && it.semanticAction == Notification.Action.SEMANTIC_ACTION_REPLY }
            ?: withInput.firstOrNull()
    }

    companion object {
        private const val TAG = "JarvisMessages"

        private val CHAT_CATEGORIES = setOf(Notification.CATEGORY_MESSAGE, Notification.CATEGORY_EMAIL)

        /** Žinomos pokalbių programos ir jų pavadinimai, kaip juos taria Jarvis. */
        private val APPS = mapOf(
            "com.facebook.orca" to "Messenger",
            "com.facebook.mlite" to "Messenger",
            "com.discord" to "Discord",
            "com.whatsapp" to "WhatsApp",
            "org.telegram.messenger" to "Telegram",
            "com.viber.voip" to "Viber",
            "com.instagram.android" to "Instagram",
            "com.snapchat.android" to "Snapchat",
            "com.google.android.apps.messaging" to "SMS",
            "com.samsung.android.messaging" to "SMS",
            "com.google.android.gm" to "Gmail",
            "com.microsoft.teams" to "Teams",
            "com.Slack" to "Slack",
        )

        /** Čia ne tik žinutės: siunčiami ir pranešimai apie įrašus, nuotraukas, patiktukus. */
        private val SOCIAL_APPS = setOf("com.instagram.android", "com.snapchat.android")

        /** Ar pranešimas – kieno nors parašyta žinutė, o ne socialinio tinklo naujiena („4 photos“). */
        internal fun isConversation(app: String, category: String?, messagingStyle: Boolean, canReply: Boolean) =
            messagingStyle || category in CHAT_CATEGORIES || (app in APPS && (app !in SOCIAL_APPS || canReply))

        fun isEnabled(context: Context): Boolean =
            context.packageName in NotificationManagerCompat.getEnabledListenerPackages(context)
    }
}
