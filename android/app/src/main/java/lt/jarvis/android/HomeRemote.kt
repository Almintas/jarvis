package lt.jarvis.android

import android.content.Context

/**
 * Siurblys ir televizorius iš bet kur (pagrindinio ekrano mygtukai): per kompiuterį (Tailscale), o jei jis
 * išjungtas – tiesiai iš telefono, kai šis namų Wi-Fi tinkle.
 */
object HomeRemote {
    const val AWAY = "Kompiuteris nepasiekiamas, o tu ne namie, todėl siurblio ir televizoriaus valdyti negaliu. " +
        "Iš toli jie valdomi per kompiuterį: jis turi būti įjungtas, o telefone – Tailscale."

    /**
     * @param device „vacuum“ arba „tv“; @param action kaip kompiuterio įrankiuose (start, dock, on, off);
     * @param phrase ta pati komanda žodžiais, telefonui valdant pačiam („įjunk siurblį“).
     */
    fun run(context: Context, prefs: Prefs, device: String, action: String, phrase: String): String {
        if (prefs.isConfigured) {
            try {
                return JarvisApi(prefs.serverUrl, prefs.token).home(device, action)
            } catch (e: JarvisApiException) {
                if (!e.unreachable) return e.message ?: "Nepavyko."
            }
        }
        if (HomePresence.check(context, prefs) == false) return AWAY
        return HomeDevices(prefs).handle(phrase) ?: "Nepavyko."
    }
}
