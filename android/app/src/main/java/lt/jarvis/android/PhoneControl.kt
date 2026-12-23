package lt.jarvis.android

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.AlarmClock
import android.provider.ContactsContract
import android.provider.Settings
import android.telecom.TelecomManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import kotlin.math.roundToInt

/**
 * Telefono valdymas balsu: skambučiai, SMS, programos, žibintuvėlis, žadintuvas, garsumas,
 * žinučių (Messenger, Discord ir kt.) skaitymas ir atsakymas. Viskas vyksta telefone ir nemokamai.
 * Prieš skambinant ar siunčiant Jarvis paklausia patvirtinimo.
 */
class PhoneControl(private val context: Context) {

    /**
     * @param reply ką pasakyti. @param expectsAnswer Jarvis paklausė „taip ar ne“ – klausytis iškart, be pažadinimo.
     * @param afterSpeech veiksmas po atsakymo (pvz. skambutis, kad mikrofonas ir balsas jam netrukdytų).
     */
    data class Result(val reply: String, val expectsAnswer: Boolean = false, val afterSpeech: (() -> Unit)? = null)

    private class Pending(val action: () -> Result, val until: Long)

    @Volatile private var pending: Pending? = null
    @Volatile private var torchOn = false
    private val torchCallback = object : CameraManager.TorchCallback() {
        override fun onTorchModeChanged(cameraId: String, enabled: Boolean) {
            torchOn = enabled
        }
    }

    init {
        runCatching {
            context.getSystemService(CameraManager::class.java)
                .registerTorchCallback(ContextCompat.getMainExecutor(context), torchCallback)
        }
    }

    val hasPending: Boolean
        get() = pending?.let { System.currentTimeMillis() < it.until } == true

    /**
     * Atsakymas į „Skambinti mamai?“. Grąžina null, jei klausimo nebuvo arba atsakyta kita komanda
     * (tada ji vykdoma įprastai, o klausimas atšaukiamas).
     */
    fun answerPending(text: String): Result? {
        val p = pending ?: return null
        pending = null
        if (System.currentTimeMillis() > p.until) return null
        return when (PhoneCommands.answer(text)) {
            PhoneCommands.Answer.YES -> p.action()
            PhoneCommands.Answer.NO -> Result("Gerai, atšaukiau.")
            PhoneCommands.Answer.OTHER -> null
        }
    }

    /**
     * Telefono komanda arba null, jei tai ne telefonui (tada atsako kompiuteris ar AI).
     * @param laptopOnline kai kompiuteris įjungtas, programos ir garsumas valdomi telefone tik
     * pasakius „telefone“ (kitaip tai kompiuterio komandos).
     */
    fun handle(text: String, laptopOnline: Boolean): Result? {
        val cmd = PhoneCommands.parse(text) ?: return null
        return try {
            when (cmd) {
                is PhoneCommand.Call -> call(cmd)
                is PhoneCommand.Sms -> sms(cmd)
                is PhoneCommand.OpenApp -> if (laptopOnline && !cmd.saidPhone) null else openApp(cmd.name, cmd.saidPhone)
                is PhoneCommand.Flashlight -> flashlight(cmd.on)
                is PhoneCommand.Alarm -> alarm(cmd.hour, cmd.minute)
                is PhoneCommand.Volume -> if (laptopOnline && !cmd.saidPhone) null else volume(cmd)
                PhoneCommand.ReadMessages -> readMessages()
                is PhoneCommand.Reply -> reply(cmd)
            }
        } catch (e: SecurityException) {
            Log.e(TAG, "leidimas", e)
            Result("Neturiu leidimo tam. Atidarykite Jarvis nustatymus, skiltį „Telefono valdymas“.")
        }
    }

    // ---------- Skambučiai ----------

    private fun call(cmd: PhoneCommand.Call): Result {
        if (!granted(Manifest.permission.CALL_PHONE)) return needPermission("skambinti")
        if (cmd.number != null) {
            val spoken = cmd.number.toList().joinToString(" ")
            return ask("Skambinti numeriu $spoken?") { placeCall(cmd.number, spoken) }
        }
        if (!granted(Manifest.permission.READ_CONTACTS)) return needPermission("matyti kontaktus")
        val words = cmd.who.split(' ').filter { it.isNotBlank() }
        val match = findContact(words) ?: return Result("Kontaktuose neradau „${cmd.who}“.")
        val name = match.first.name
        return ask("Skambinti: $name?") { placeCall(match.second, name) }
    }

    private fun placeCall(number: String, name: String): Result =
        Result("Skambinu: $name.") {
            try {
                val telecom = context.getSystemService(TelecomManager::class.java)
                // placeCall veikia ir iš fono paslaugos (kitaip nei skambučio langas)
                telecom.placeCall(Uri.fromParts("tel", number, null), Bundle())
            } catch (e: SecurityException) {
                Log.e(TAG, "placeCall", e)
                JarvisStatus.update { it.copy(error = "Nėra leidimo skambinti") }
            }
        }

    // ---------- SMS ----------

    private fun sms(cmd: PhoneCommand.Sms): Result? {
        if (!granted(Manifest.permission.READ_CONTACTS)) {
            // Be kontaktų nežinome, ar „parašyk Jonui“ – žinutė, ar prašymas AI (pvz. „parašyk eilėraštį“)
            return if (cmd.explicit) needPermission("matyti kontaktus") else null
        }
        val contacts = loadContacts()
        val names = contacts.map { it.contact }
        val match = if (cmd.explicit) PhoneCommands.matchContactLoosely(cmd.words, names)
        else PhoneCommands.matchContact(cmd.words, names)
        if (match == null) {
            return if (cmd.explicit) Result("Kontaktuose neradau, kam siųsti žinutę.") else null
        }
        val number = contacts.first { it.contact == match.contact }.number
        val name = match.contact.name
        val message = PhoneCommands.messageAfter(cmd.words, match.wordsUsed)
        if (message.isBlank()) return Result("Ką parašyti $name? Pasakykite viską iš karto, pavyzdžiui: parašyk mamai, kad vėluosiu.")
        return ask("Rašyti $name SMS: $message?") {
            Result("Žinutė paruošta, liko paspausti „Siųsti“.") { composeSms(number, message, name) }
        }
    }

    /**
     * Atidaro Žinučių programą su gavėju ir tekstu – lieka paspausti „Siųsti“. Tiesioginis siuntimas
     * (SEND_SMS leidimas) sąmoningai nenaudojamas: dėl jo Play Protect laiko programėlę kenkėjiška.
     */
    private fun composeSms(number: String, message: String, name: String) {
        val intent = Intent(Intent.ACTION_SENDTO, Uri.fromParts("smsto", number, null))
            .putExtra("sms_body", message)
        launch(intent, "SMS $name")
    }

    // ---------- Kontaktai ----------

    private data class PhoneContact(val contact: PhoneCommands.Contact, val number: String)

    /** Kontaktai su telefono numeriais (vienam vardui – pagrindinis arba mobilusis numeris). */
    private fun loadContacts(): List<PhoneContact> {
        val byName = LinkedHashMap<String, Pair<PhoneContact, Int>>()
        context.contentResolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            arrayOf(
                ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                ContactsContract.CommonDataKinds.Phone.NUMBER,
                ContactsContract.CommonDataKinds.Phone.TYPE,
                ContactsContract.CommonDataKinds.Phone.STARRED,
                ContactsContract.CommonDataKinds.Phone.IS_SUPER_PRIMARY,
            ),
            null, null, null,
        )?.use { c ->
            while (c.moveToNext()) {
                val name = c.getString(0)?.trim().orEmpty()
                val number = c.getString(1)?.trim().orEmpty()
                if (name.isEmpty() || number.isEmpty()) continue
                val rank = when {
                    c.getInt(4) == 1 -> 3
                    c.getInt(2) == ContactsContract.CommonDataKinds.Phone.TYPE_MOBILE -> 2
                    else -> 1
                }
                val prev = byName[name]
                if (prev == null || rank > prev.second) {
                    byName[name] = PhoneContact(PhoneCommands.Contact(name, c.getInt(3) == 1), number) to rank
                }
            }
        }
        return byName.values.map { it.first }
    }

    private fun findContact(words: List<String>): Pair<PhoneCommands.Contact, String>? {
        val contacts = loadContacts()
        val match = PhoneCommands.matchContact(words, contacts.map { it.contact }) ?: return null
        return match.contact to contacts.first { it.contact == match.contact }.number
    }

    // ---------- Programos ----------

    fun openApp(spoken: String, saidPhone: Boolean): Result? {
        val pm = context.packageManager
        val launchable = pm.queryIntentActivities(
            Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0,
        )
        val target = PhoneCommands.plain(spoken).filter { it.isLetterOrDigit() }
        if (target.length < 2) return null
        val best = launchable
            .map { it to PhoneCommands.plain(it.loadLabel(pm).toString()).filter { c -> c.isLetterOrDigit() } }
            .filter { (_, label) -> label.isNotEmpty() }
            .mapNotNull { (info, label) ->
                val score = when {
                    label == target -> 3
                    label.startsWith(target) || (target.startsWith(label) && label.length >= 3) -> 2
                    target.length >= 4 && target in label -> 1
                    else -> 0
                }
                if (score > 0) Triple(info, label, score) else null
            }
            .maxByOrNull { it.third }
            ?: return if (saidPhone) Result("Telefone neradau programos „$spoken“.") else null
        val info = best.first
        val intent = pm.getLaunchIntentForPackage(info.activityInfo.packageName) ?: return null
        val label = info.loadLabel(pm).toString()
        return Result("Atidarau $label.") { launch(intent, label) }
    }

    /**
     * Android neleidžia fono paslaugai atidaryti langų, nebent duotas leidimas „Rodyti virš kitų programų“.
     * Be jo parodomas pranešimas, kurį palietus programa atsidaro.
     */
    fun launch(intent: Intent, label: String) {
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (Settings.canDrawOverlays(context)) {
            try {
                context.startActivity(intent)
                return
            } catch (e: Exception) {
                Log.w(TAG, "startActivity", e)
            }
        }
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(ACTION_CHANNEL, "Jarvis veiksmai", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Programos ir žadintuvas, kuriuos Jarvis atidaro palietus"
            },
        )
        val pi = PendingIntent.getActivity(
            context, label.hashCode(), intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        nm.notify(
            ACTION_NOTIFICATION_ID,
            NotificationCompat.Builder(context, ACTION_CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle("Jarvis: $label")
                .setContentText("Palieskite, kad atidaryčiau. Nustatymuose leiskite atidaryti iš karto.")
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(pi)
                .setAutoCancel(true)
                .build(),
        )
    }

    // ---------- Žibintuvėlis ----------

    private fun flashlight(on: Boolean?): Result {
        val cm = context.getSystemService(CameraManager::class.java)
        val id = cm.cameraIdList.firstOrNull {
            cm.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        } ?: return Result("Šiame telefone žibintuvėlio neradau.")
        val target = on ?: !torchOn
        return try {
            cm.setTorchMode(id, target)
            torchOn = target
            Result(if (target) "Žibintuvėlis įjungtas." else "Žibintuvėlis išjungtas.")
        } catch (e: Exception) {
            Log.w(TAG, "torch", e)
            Result("Žibintuvėlio įjungti nepavyko: kamera gal užimta.")
        }
    }

    // ---------- Žadintuvas ----------

    fun alarm(hour: Int, minute: Int): Result {
        val intent = Intent(AlarmClock.ACTION_SET_ALARM)
            .putExtra(AlarmClock.EXTRA_HOUR, hour)
            .putExtra(AlarmClock.EXTRA_MINUTES, minute)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
            .putExtra(AlarmClock.EXTRA_MESSAGE, "Jarvis")
        if (intent.resolveActivity(context.packageManager) == null) return Result("Telefone neradau laikrodžio programos.")
        val time = "%d:%02d".format(hour, minute)
        return Result("Žadintuvas $time.") { launch(intent, "žadintuvas $time") }
    }

    // ---------- Garsumas ----------

    private fun volume(cmd: PhoneCommand.Volume): Result {
        val am = context.getSystemService(AudioManager::class.java)
        val stream = AudioManager.STREAM_MUSIC
        val flags = AudioManager.FLAG_SHOW_UI
        when (cmd.change) {
            PhoneCommand.Volume.Change.UP -> repeat(2) { am.adjustStreamVolume(stream, AudioManager.ADJUST_RAISE, flags) }
            PhoneCommand.Volume.Change.DOWN -> repeat(2) { am.adjustStreamVolume(stream, AudioManager.ADJUST_LOWER, flags) }
            PhoneCommand.Volume.Change.MUTE -> {
                am.adjustStreamVolume(stream, AudioManager.ADJUST_MUTE, flags)
                // Nutildžius atsakymas nebūtų girdimas, todėl tik parodome
                return Result("")
            }
            PhoneCommand.Volume.Change.UNMUTE -> am.adjustStreamVolume(stream, AudioManager.ADJUST_UNMUTE, flags)
            PhoneCommand.Volume.Change.SET -> {
                val max = am.getStreamMaxVolume(stream)
                am.setStreamVolume(stream, (max * cmd.percent / 100.0).roundToInt(), flags)
            }
        }
        val pct = (100.0 * am.getStreamVolume(stream) / am.getStreamMaxVolume(stream)).roundToInt()
        return Result("Garsas $pct ${PhoneTools.plural(pct.toLong(), "procentas", "procentai", "procentų")}.")
    }

    // ---------- Žinutės ----------

    private fun readMessages(): Result {
        if (!MessageNotifications.isEnabled(context)) {
            return Result("Neturiu leidimo skaityti pranešimų. Nustatymuose, skiltyje „Telefono valdymas“, jį įjunkite.")
        }
        val unread = MessageStore.takeUnread()
        if (unread.isEmpty()) return Result("Naujų žinučių nėra.")
        val shown = unread.takeLast(MAX_READ)
        val text = shown.joinToString(" ") { it.spoken() }
        val more = unread.size - shown.size
        val tail = if (more > 0) " Ir dar $more ${PhoneTools.plural(more.toLong(), "žinutė", "žinutės", "žinučių")}." else ""
        return Result(text + tail)
    }

    private fun reply(cmd: PhoneCommand.Reply): Result? {
        val last = MessageStore.lastRead()
        if (last == null || last.reply == null) {
            return if (cmd.direct) Result("Nežinau, kam atsakyti. Pirmiau paprašykite perskaityti žinutes.") else null
        }
        val text = cmd.text.replaceFirstChar { it.uppercase() }
        return ask("Atsakyti ${last.sender}: $text?") {
            if (MessageStore.sendReply(context, last, text)) Result("Atsakiau.") else Result("Nepavyko atsakyti: pokalbis jau užvertas.")
        }
    }

    // ---------- Pagalbinės ----------

    private fun ask(question: String, action: () -> Result): Result {
        pending = Pending(action, System.currentTimeMillis() + CONFIRM_TIMEOUT_MS)
        return Result(question, expectsAnswer = true)
    }

    private fun granted(permission: String) =
        ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

    private fun needPermission(what: String) =
        Result("Neturiu leidimo $what. Jarvis nustatymuose, skiltyje „Telefono valdymas“, paspauskite „Leisti“.")

    companion object {
        private const val TAG = "JarvisPhone"
        private const val CONFIRM_TIMEOUT_MS = 30_000L
        private const val MAX_READ = 5
        private const val ACTION_CHANNEL = "jarvis_actions"
        private const val ACTION_NOTIFICATION_ID = 2000

        val PERMISSIONS = arrayOf(
            Manifest.permission.READ_CONTACTS,
            Manifest.permission.CALL_PHONE,
            Manifest.permission.READ_CALENDAR,
        )
    }
}
