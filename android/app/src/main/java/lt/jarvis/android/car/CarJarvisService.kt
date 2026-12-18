package lt.jarvis.android.car

import android.content.Intent
import androidx.car.app.CarAppService
import androidx.car.app.Screen
import androidx.car.app.Session
import androidx.car.app.validation.HostValidator

/**
 * Jarvis Android Auto ekrane (mašinos MMI ekrane atsiranda Jarvio piktograma).
 * Programėlė įdiegta ne iš Play parduotuvės, todėl Android Auto kūrėjo nustatymuose reikia įjungti
 * „Nežinomi šaltiniai“ (žr. android/README.md).
 */
class CarJarvisService : CarAppService() {
    // Jungtis leidžiama tik tikram Android Auto (Google pasirašytam), ne bet kuriai programėlei
    override fun createHostValidator(): HostValidator =
        HostValidator.Builder(applicationContext)
            .addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample)
            .build()

    override fun onCreateSession(): Session = object : Session() {
        override fun onCreateScreen(intent: Intent): Screen = CarJarvisScreen(carContext)
    }
}
