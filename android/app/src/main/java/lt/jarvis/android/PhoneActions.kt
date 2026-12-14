package lt.jarvis.android

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.provider.ContactsContract
import android.telecom.TelecomManager
import android.telephony.SmsManager
import android.util.Log

/**
 * Telefono valdymas balsu: „paskambink mamai“, „parašyk Jonui žinutę, kad vėluosiu“,
 * „įjunk žibintuvėlį“, „kiek baterijos“. Vykdo pats telefonas (kontaktai, skambučiai ir SMS yra čia),
 * nesvarbu, ar kompiuteris įjungtas.
 *
 * Skambinama iškart (galima tiesiog padėti ragelį), o žinutė siunčiama tik vartotojui patvirtinus „taip“.
 */
class PhoneActions(private val context: Context) {

    /**
     * @param reply ką pasakyti. @param after veiksmas po atsakymo (pvz. skambutis, kad „Skambinu mamai“
     * būtų pasakyta prieš ragelio signalą). @param followUp laukti atsakymo („taip“ / „ne“) be pažadinimo žodžio.
     */
    class Result(val reply: String, val after: (() -> Unit)? = null, val followUp: Boolean = false)

    private class PendingSms(val contact: PhoneContact, val text: String, val at: Long)

    @Volatile private var pending: PendingSms? = null
    @Volatile private var torchOn = false

    /** Ar laukiama patvirtinimo („taip“ / „ne“), kurį turi išgirsti telefonas, o ne kompiuteris. */
    val hasPending: Boolean
        get() = pending?.let { System.currentTimeMillis() - it.at < CONFIRM_MS } == true

    /** Telefono komanda -> atsakymas, arba null, jei tai ne telefono komanda. */
    fun handle(text: String): Result? {
        val words = PhoneCommands.words(text)
        if (words.isEmpty()) return null
        confirm(words)?.let { return it }
        return when (val cmd = PhoneCommands.parse(text)) {
            null -> null
            is PhoneCommand.CallNumber -> callNumber(cmd.number)
            is PhoneCommand.Call -> call(cmd.contactWords)
            is PhoneCommand.Sms -> sms(cmd.contactWords, cmd.message)
            is PhoneCommand.Torch -> torch(cmd.on)
            PhoneCommand.Battery -> Result(battery())
        }
    }

    private fun confirm(words: List<PhoneWord>): Result? {
        val sms = pending ?: return null
        pending = null
        if (System.currentTimeMillis() - sms.at > CONFIRM_MS) return null
        val first = words.first().plain
        return when {
            first in PhoneCommands.YES -> Result("Siunčiu.", after = { sendSms(sms.contact.number, sms.text) })
            first in PhoneCommands.NO -> Result("Gerai, nesiunčiu.")
            else -> null
        }
    }

    // ---- skambučiai ----
    private fun callNumber(number: String): Result {
        if (number.count { it.isDigit() } < 5) return Result("Trumpuosius ir pagalbos numerius rinkite patys.")
        if (!granted(Manifest.permission.CALL_PHONE)) return Result(NO_CALL_PERMISSION)
        return Result("Skambinu ${PhoneCommands.spellNumber(number)}.", after = { placeCall(number) })
    }

    private fun call(contactWords: List<String>): Result {
        if (!granted(Manifest.permission.READ_CONTACTS)) return Result(NO_CONTACTS_PERMISSION)
        if (!granted(Manifest.permission.CALL_PHONE)) return Result(NO_CALL_PERMISSION)
        return when (val found = findContact(contactWords)) {
            is ContactMatch.Found -> Result("Skambinu: ${found.contact.name}.", after = { placeCall(found.contact.number) })
            is ContactMatch.Ambiguous -> Result("Radau kelis: ${found.names.joinToString(", ")}. Pasakykite tiksliau.")
            ContactMatch.None -> Result("Kontaktuose neradau „${contactWords.joinToString(" ")}“.")
        }
    }

    @SuppressLint("MissingPermission") // leidimas patikrintas prieš atsakant „Skambinu“
    private fun placeCall(number: String) {
        val telecom = context.getSystemService(TelecomManager::class.java)
        try {
            telecom.placeCall(Uri.fromParts("tel", number, null), Bundle())
        } catch (e: SecurityException) {
            Log.e(TAG, "placeCall", e)
        }
    }

    // ---- SMS ----
    private fun sms(contactWords: List<String>, message: String): Result {
        if (contactWords.isEmpty() || message.isBlank()) {
            return Result("Pasakykite kam ir ką, pavyzdžiui: parašyk mamai žinutę, kad vėluosiu.")
        }
        if (!granted(Manifest.permission.READ_CONTACTS)) return Result(NO_CONTACTS_PERMISSION)
        if (!granted(Manifest.permission.SEND_SMS)) return Result(NO_SMS_PERMISSION)
        return when (val found = findContact(contactWords)) {
            is ContactMatch.Found -> {
                pending = PendingSms(found.contact, message, System.currentTimeMillis())
                Result("Siųsti ${found.contact.name}: „$message“? Sakykite taip arba ne.", followUp = true)
            }
            is ContactMatch.Ambiguous -> Result("Radau kelis: ${found.names.joinToString(", ")}. Pasakykite tiksliau.")
            ContactMatch.None -> Result("Kontaktuose neradau „${contactWords.joinToString(" ")}“.")
        }
    }

    @SuppressLint("MissingPermission")
    private fun sendSms(number: String, text: String) {
        try {
            val sms = if (Build.VERSION.SDK_INT >= 31) {
                context.getSystemService(SmsManager::class.java)
            } else {
                @Suppress("DEPRECATION") SmsManager.getDefault()
            }
            val parts = sms.divideMessage(text)
            sms.sendMultipartTextMessage(number, null, parts, null, null)
        } catch (e: Exception) {
            Log.e(TAG, "sms", e)
        }
    }

    // ---- žibintuvėlis ir baterija ----
    private fun torch(on: Boolean?): Result {
        val cameras = context.getSystemService(CameraManager::class.java)
        val id = cameras.cameraIdList.firstOrNull {
            cameras.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        } ?: return Result("Šis telefonas neturi žibintuvėlio.")
        val target = on ?: !torchOn
        return try {
            cameras.setTorchMode(id, target)
            torchOn = target
            Result(if (target) "Žibintuvėlis įjungtas." else "Žibintuvėlis išjungtas.")
        } catch (e: Exception) {
            Log.e(TAG, "torch", e)
            Result("Žibintuvėlio įjungti nepavyko: gal kamera užimta.")
        }
    }

    private fun battery(): String {
        val bm = context.getSystemService(BatteryManager::class.java)
        val level = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        val charging = if (bm.isCharging) ", kraunasi" else ""
        val unit = PhoneTools.plural(level.toLong(), "procentas", "procentai", "procentų")
        return "Telefono baterija $level $unit$charging."
    }

    // ---- kontaktai ----
    private fun contacts(): List<PhoneContact> {
        val out = LinkedHashMap<String, Pair<PhoneContact, Int>>()
        val projection = arrayOf(
            ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
            ContactsContract.CommonDataKinds.Phone.NUMBER,
            ContactsContract.CommonDataKinds.Phone.TYPE,
            ContactsContract.CommonDataKinds.Phone.IS_SUPER_PRIMARY,
        )
        context.contentResolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI, projection, null, null, null,
        )?.use { c ->
            while (c.moveToNext()) {
                val name = c.getString(0)?.trim().orEmpty()
                val number = c.getString(1)?.trim().orEmpty()
                if (name.isEmpty() || number.isEmpty()) continue
                // Kiekvienam žmogui vienas numeris: pagrindinis, tada mobilusis
                val rank = when {
                    c.getInt(3) != 0 -> 3
                    c.getInt(2) == ContactsContract.CommonDataKinds.Phone.TYPE_MOBILE -> 2
                    else -> 1
                }
                val old = out[name]
                if (old == null || rank > old.second) out[name] = PhoneContact(name, number) to rank
            }
        }
        return out.values.map { it.first }
    }

    private fun findContact(spoken: List<String>): ContactMatch = PhoneCommands.bestContact(spoken, contacts())

    private fun granted(permission: String) =
        context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    companion object {
        private const val TAG = "JarvisPhone"
        private const val CONFIRM_MS = 60_000L

        const val NO_CONTACTS_PERMISSION =
            "Leiskite Jarvis matyti kontaktus: Nustatymai, Programos, Jarvis, Leidimai, Kontaktai."
        const val NO_CALL_PERMISSION =
            "Leiskite Jarvis skambinti: Nustatymai, Programos, Jarvis, Leidimai, Telefonas."
        const val NO_SMS_PERMISSION =
            "Leiskite Jarvis siųsti žinutes: Nustatymai, Programos, Jarvis, Leidimai, SMS."
    }
}
