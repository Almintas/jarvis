package lt.jarvis.android

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.app.UiModeManager
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.media.AudioFormat
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.ToneGenerator
import android.os.IBinder
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import android.util.Log
import androidx.car.app.connection.CarConnection
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.Observer
import lt.jarvis.android.car.CarLink
import java.util.concurrent.Callable
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.max

/**
 * Fono paslauga: nuolat klausosi mikrofono ir laukia pažadinimo.
 *  - Režimas „Jarvis“ (numatytas): telefonas išskiria frazes pagal garsumą ir siunčia jas kompiuteriui
 *    (POST /hear); kompiuterio Whisper pasako, ar frazė prasideda „Jarvis“. Galima sakyti vienu ypu
 *    „Jarvis, paleisk Raid“. Tyla ir triukšmas niekur nesiunčiami.
 *  - Režimas „Hey Jarvis“: openWakeWord telefone, be interneto; garsas siunčiamas tik po pažadinimo.
 *  - Kai kompiuteris nepasiekiamas, Jarvis veikia vien telefone: pažadina „Hey Jarvis“ (openWakeWord),
 *    komandą atpažįsta Android, atsako Claude (tiesiogiai per Anthropic API) ir Android balsas.
 *    Kompiuteris tikrinamas kas 30 s; kai vėl pasiekiamas, grįžtama prie įprasto režimo.
 *  - Po atsakymo Jarvis dar kelias sekundes klausosi tęsinio be pažadinimo žodžio („o rytoj?“).
 *  - Jei kompiuteryje įrašytas savininko balsas, į kitų balsus (televizorius, svečiai) nereaguojama.
 *  - „Kaip angliškai ...“ verčia ir taria tos kalbos balsu; „vertimo režimas“ verčia pokalbį gyvai.
 * Android reikalauja, kad tokia paslauga rodytų nuolatinį pranešimą (ir mikrofono indikatorių).
 */
class JarvisService : Service() {
    private val running = AtomicBoolean(false)
    private val listenNow = AtomicBoolean(false)
    private val reload = AtomicBoolean(false)
    // Kitas klausymas – pokalbio tęsinys: be signalo, trumpai, „Jarvis“ sakyti nebūtina
    private val followUpNext = AtomicBoolean(false)
    // Gyvo vertimo kalba (pradedama garso gijoje)
    @Volatile private var interpretLang: String? = null
    // Režimas „Jarvis“: kol vykdoma komanda ar kalbama, išgirstos frazės nesiunčiamos
    private val busy = AtomicBoolean(false)
    private val pendingPhrases = AtomicInteger(0)
    @Volatile private var serverDownUntil = 0L
    private val hearing = Executors.newSingleThreadExecutor()
    @Volatile private var destroyed = false
    private val micWatch = MicWatch()
    private var slowLoggedAt = -SLOW_LOG_EVERY_MS
    @Volatile private var activeRecorder: AudioRecord? = null
    private var audioThread: Thread? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private val background = Executors.newSingleThreadExecutor()
    // Komanda vykdoma čia, kol garso gija prireikus sako „Minutėlę.“; čia ir įgarsinama atsakymo tąsa
    private val thinking = Executors.newCachedThreadPool()
    @Volatile private var fillersWarm = false
    // Pertraukimas kalbant: kol Jarvis kalba, „Hey Jarvis“ (ar „Jarvis“) jį nutildo ir klausomasi naujos komandos
    private val barged = AtomicBoolean(false)
    private var bargeDetector: WakeWordDetector? = null
    private val bargeGate = WakeGate()
    @Volatile private var bargeBroken = false
    private lateinit var prefs: Prefs
    private lateinit var replyCache: ReplyCache
    private lateinit var phoneBrain: PhoneBrain
    private lateinit var phoneRecognizer: PhoneRecognizer
    private lateinit var phoneControl: PhoneControl
    private lateinit var extras: PhoneExtras
    private lateinit var home: HomeDevices
    @Volatile private var homeSyncedAt = 0L
    private var phoneSpeech: PhoneSpeech? = null
    // Ar kompiuterio serveris pasiekiamas (tikrinama paleidžiant ir kas 30 s)
    @Volatile private var laptopOnline = false
    // Kompiuteris išjungtas, bet pasiekiamas Jarvio serveris debesyje (Prefs.cloudUrl): atsako jis
    @Volatile private var cloudOnline = false
    private val monitor: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor()
    private var monitorTask: ScheduledFuture<*>? = null
    // Kompiuterio pranešimai telefone ir užrašų sinchronizavimas (kas 15 s, kai kompiuteris pasiekiamas)
    private var phoneSyncTask: ScheduledFuture<*>? = null
    // Ar telefonas namie (namų Wi-Fi tinkle): automatizacijoms ir kad žinotume, ar siurblį galima valdyti tiesiogiai
    private var presenceTask: ScheduledFuture<*>? = null
    // Ar mikrofonas vis dar duoda garsą (watchMic)
    private var watchTask: ScheduledFuture<*>? = null
    @Volatile private var lastChunkAt = 0L
    private var aliveAt = 0L
    @Volatile private var atHome: Boolean? = null
    @Volatile private var reportedHome: Boolean? = null
    @Volatile private var reportedAt = 0L
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    @Volatile private var notesSyncedAt = 0L
    // Kada ir kokia baterija paskutinį kartą nusiųsta kompiuteriui (HUD „Telefonas“ eilutė)
    @Volatile private var statusSentAt = 0L
    @Volatile private var statusCharging: Boolean? = null
    // Mašina (Android Auto): ar prijungta ir kada paskutinį kartą pranešta kompiuteriui
    private var carConnection: CarConnection? = null
    @Volatile private var carType = CarConnection.CONNECTION_TYPE_NOT_CONNECTED
    private val carObserver = Observer<Int> { type ->
        carType = type
        updateCarConnected()
    }
    @Volatile private var carSentAt = 0L
    @Volatile private var carReported: Boolean? = null
    // OBDeleven: važiuojant kas OBD_EVERY_MS skaitomi variklio duomenys (atskira gija, Bluetooth lėtas)
    private val obdWorker = Executors.newSingleThreadExecutor()
    @Volatile private var obdAt = 0L
    @Volatile private var obdBusy = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        replyCache = ReplyCache(this)
        phoneControl = PhoneControl(this)
        extras = PhoneExtras(this, prefs, phoneControl)
        // Laikmačiai ir priminimai – per AlarmManager: suskamba ir išjungus klausymą
        phoneBrain = PhoneBrain(prefs, { seconds, label -> extras.timer(seconds, label) }, extras)
        phoneRecognizer = PhoneRecognizer(this)
        home = HomeDevices(prefs)
        createChannel(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                if (running.get()) WakeLog.add(this, "Klausymas išjungtas mygtuku")
                prefs.wantListening = false
                ListenGap.clear(this)
                stopListening()
                return START_NOT_STICKY
            }
            ACTION_LISTEN_NOW -> {
                WakeLog.add(this, "Paspaustas „Kalbėti“ (programėlė ar pranešimas)")
                listenNow.set(true)
            }
            ACTION_START -> if (running.get() && micSilent) {
                // Programėlė atidaryta: paslauga vėl iškeliama į priekį (Android grąžina mikrofoną),
                // o klausymas perkraunamas su nauju AudioRecord
                WakeLog.add(this, "Programėlė atidaryta: mikrofonas paleidžiamas iš naujo")
                reload.set(true)
            }
            ACTION_RELOAD -> {
                // Pakeistas pažadinimo režimas: klausymas perkraunamas su naujais nustatymais
                if (running.get()) reload.set(true) else stopSelf()
                return START_STICKY
            }
        }
        try {
            // Su vietos leidimu – ir vieta, kad atsijungus nuo mašinos žinotume, kur ji pastatyta
            val types = ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE or
                (if (CarLink.hasLocation(this)) ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION else 0)
            ServiceCompat.startForeground(this, NOTIFICATION_ID, buildNotification(waitingText()), types)
        } catch (e: Exception) {
            // Android 14+: mikrofono paslaugą galima paleisti tik kai programėlė atidaryta
            Log.e(TAG, "startForeground", e)
            JarvisStatus.update { it.copy(phase = Phase.OFF, error = "Atidarykite Jarvis programėlę ir įjunkite iš jos") }
            WakeLog.add(this, "Klausymas neįsijungė: Android neleido mikrofono fone")
            notifyStopped(this)
            stopSelf()
            return START_NOT_STICKY
        }
        startListening()
        return START_STICKY
    }

    override fun onDestroy() {
        destroyed = true
        stopListening()
        background.shutdown()
        thinking.shutdownNow()
        hearing.shutdownNow()
        monitor.shutdownNow()
        obdWorker.shutdownNow()
        phoneSpeech?.close()
        phoneSpeech = null
        super.onDestroy()
    }

    @SuppressLint("WakelockTimeout")
    private fun startListening() {
        if (!running.compareAndSet(false, true)) return
        prefs.wantListening = true
        ListenGap.report(this)
        WakeLog.add(this, "Klausymas įjungtas (versija ${BuildConfig.VERSION_CODE})")
        micWatch.reset()
        micSilent = false
        lastChunkAt = SystemClock.elapsedRealtime()
        getSystemService(NotificationManager::class.java).cancel(STOPPED_NOTIFICATION_ID)
        wakeLock = (getSystemService(Context.POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Jarvis::listen")
            .apply { acquire() }
        audioThread = Thread({ audioLoop() }, "jarvis-audio").apply { start() }
        monitorTask?.cancel(false)
        // Kompiuteris tikrinamas fone: klausymas prasideda iškart, nelaukiant /health ir sinchronizavimo
        monitorTask = monitor.scheduleWithFixedDelay({ checkLaptop() }, 0, LAPTOP_CHECK_S, TimeUnit.SECONDS)
        phoneSyncTask?.cancel(false)
        phoneSyncTask = monitor.scheduleWithFixedDelay({ syncPhone() }, 5, 15, TimeUnit.SECONDS)
        presenceTask?.cancel(false)
        presenceTask = monitor.scheduleWithFixedDelay({ checkPresence() }, 10, PRESENCE_CHECK_S, TimeUnit.SECONDS)
        watchTask?.cancel(false)
        watchTask = monitor.scheduleWithFixedDelay({ watchMic() }, 5, WATCH_MIC_S, TimeUnit.SECONDS)
        watchWifi()
        watchCar()
    }

    /** Ar garso gija tikrai gauna garsą: mikrofonui „pakibus“ skaitymas niekada nebaigtųsi, o Jarvis atrodytų įjungtas. */
    private fun watchMic() {
        val quiet = SystemClock.elapsedRealtime() - lastChunkAt
        if (quiet < MIC_STUCK_MS) {
            if (System.currentTimeMillis() - aliveAt >= ListenGap.ALIVE_EVERY_MS) {
                aliveAt = System.currentTimeMillis()
                ListenGap.alive(this)
            }
            return
        }
        val recorder = activeRecorder ?: return
        // Vykdant komandą ar kalbant mikrofonas neskaitomas: tai ne gedimas
        if (busy.get() || JarvisStatus.state.value.phase != Phase.WAITING) return
        WakeLog.add(this, "Mikrofonas nebeatsako ${quiet / 1000} s: paleidžiu iš naujo")
        lastChunkAt = SystemClock.elapsedRealtime()
        reload.set(true)
        runCatching { recorder.stop() }
    }

    /** Android Auto: ar telefonas prijungtas prie mašinos (Jarvio mašinos ekrane atidaryti nereikia). */
    private fun watchCar() {
        if (carConnection != null) return
        try {
            carConnection = CarConnection(this).also { it.type.observeForever(carObserver) }
        } catch (e: Exception) {
            Log.w(TAG, "car connection", e)
        }
    }

    /** OBDeleven: kol telefonas prijungtas prie mašinos, kas minutę perskaito kurą, temperatūras, įtampą ir kt. */
    private fun readObd() {
        val address = prefs.obdAddress
        if (address.isBlank() || !CarLink.state.value.connected || obdBusy) return
        if (System.currentTimeMillis() - obdAt < OBD_EVERY_MS) return
        if (!lt.jarvis.android.car.ObdEleven.hasPermission(this)) return
        obdBusy = true
        obdAt = System.currentTimeMillis()
        obdWorker.post {
            try {
                val values = lt.jarvis.android.car.ObdEleven.readOnce(this, address)
                if (values.isNotEmpty()) {
                    CarLink.updateInfo { it.copy(obd = it.obd + values, obdAt = System.currentTimeMillis()) }
                }
                Log.i(TAG, "OBD: $values")
            } catch (e: Exception) {
                Log.w(TAG, "OBD", e) // adapteris miega, užimtas OBDeleven programėlės ar mašina neužvesta
            } finally {
                obdBusy = false
            }
        }
    }

    /** Mašinos būsena kompiuteriui: prisijungus ar atsijungus iškart, važiuojant – kas minutę. */
    private fun reportCar(api: JarvisApi) {
        val body = CarLink.pendingReport(this, carSentAt) ?: return
        val connected = body.optBoolean("connected")
        try {
            api.carStatus(body)
            CarLink.sent()
            if (connected != carReported) {
                WakeLog.add(this, if (connected) "Mašina prijungta: pranešiau kompiuteriui"
                    else "Mašina atjungta: kompiuteris žino, kur ji liko")
                carReported = connected
            }
        } catch (e: Exception) {
            Log.w(TAG, "car status", e) // senas serveris be /car/status ar laikina klaida
        }
        carSentAt = System.currentTimeMillis()
    }

    /** Prisijungus ar atsijungus nuo Wi-Fi buvimas namie patikrinamas iškart, nelaukiant kito karto. */
    private fun watchWifi() {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        networkCallback?.let { runCatching { cm.unregisterNetworkCallback(it) } }
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = schedulePresence()
            override fun onLost(network: Network) = schedulePresence()
        }
        try {
            cm.registerNetworkCallback(
                NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build(), cb,
            )
            networkCallback = cb
        } catch (e: Exception) {
            Log.w(TAG, "network callback", e)
        }
    }

    private fun schedulePresence() {
        if (running.get()) runCatching { monitor.schedule({ checkPresence() }, 5, TimeUnit.SECONDS) }
    }

    /**
     * Ar telefonas namie, ir pranešimas kompiuteriui (POST /presence): pasikeitus iškart, kitaip kas 5 min.
     * Išėjimą kompiuteris užskaito tik po kelių minučių be namų Wi-Fi, todėl trumpas dingimas nieko nepaleidžia.
     */
    private fun checkPresence() {
        val isHome: Boolean = runCatching { HomePresence.check(this, prefs) }
            .onFailure { Log.w(TAG, "presence", it) }
            .getOrNull() ?: return
        if (atHome != isHome) Log.i(TAG, if (isHome) "Telefonas namie" else "Telefonas ne namie")
        atHome = isHome
        if (!prefs.reportPresence || !laptopOnline || !prefs.isConfigured) return
        val now = System.currentTimeMillis()
        if (isHome == reportedHome && now - reportedAt < PRESENCE_REPORT_MS) return
        try {
            JarvisApi(prefs.serverUrl, prefs.token).presence(isHome)
            reportedHome = isHome
            reportedAt = now
        } catch (e: Exception) {
            // Senas serveris be /presence ar laikina klaida: bandysime kitą kartą
            Log.w(TAG, "presence report", e)
        }
    }

    /** Parodo naujus kompiuterio pranešimus ir sinchronizuoja užrašus bei sąrašus. */
    /**
     * Ar tikrai mašinoje. Android Auto kartais palieka CarConnection „PROJECTION“ ir po atsijungimo,
     * todėl projekcija skaitoma tik kai telefonas dar ir automobilio režime (jį Android Auto įjungia
     * važiuojant). Tikrinama ir kas sinchronizaciją, nes CarConnection pasikeitimo gali ir neatsiųsti.
     */
    private fun updateCarConnected() {
        val type = carType
        val connected = when (type) {
            CarConnection.CONNECTION_TYPE_NATIVE -> true
            CarConnection.CONNECTION_TYPE_PROJECTION -> inCarMode()
            else -> false
        }
        if (type == CarConnection.CONNECTION_TYPE_PROJECTION && !connected && CarLink.state.value.connected) {
            WakeLog.add(this, "Android Auto rodo prijungtą, bet telefonas ne automobilio režime: laikau atjungtu")
        }
        CarLink.setConnected(this, connected)
    }

    private fun inCarMode(): Boolean {
        val ui = getSystemService(UiModeManager::class.java) ?: return true
        return ui.currentModeType == Configuration.UI_MODE_TYPE_CAR
    }

    private fun syncPhone() {
        if (carConnection != null) updateCarConnected()
        AppUpdater.checkAsync(this)  // naujos programėlės versijos (kas 6 val., per GitHub)
        val cloud = !laptopOnline && cloudOnline
        if (!(laptopOnline && prefs.isConfigured) && !cloud) return
        // Be kompiuterio užrašai, atmintis ir priminimai sinchronizuojami su debesimi (o jis – su kompiuteriu)
        val api = if (cloud) cloudApi() else JarvisApi(prefs.serverUrl, prefs.token)
        if (!cloud) {
            reportStatus(api)
            readObd()
            reportCar(api)
        }
        if (prefs.phoneAlerts) {
            try {
                PhoneAlerts.poll(this, prefs, api, cloud)
            } catch (e: Exception) {
                Log.w(TAG, "alerts", e)
            }
        }
        if (prefs.memoryAdd != "[]" || prefs.memoryForget != "[]") syncMemory(api)
        if (PhoneNotes.pendingCount(prefs) > 0 || System.currentTimeMillis() - notesSyncedAt > NOTES_SYNC_MS) {
            try {
                PhoneNotes.sync(prefs, api)
                notesSyncedAt = System.currentTimeMillis()
            } catch (e: Exception) {
                // Senas serveris be /notes ar laikina klaida: bandysime vėliau
                Log.w(TAG, "notes sync", e)
                notesSyncedAt = System.currentTimeMillis()
            }
        }
    }

    /** Baterija ir įkrovimas kompiuterio HUD: kas minutę arba iškart, kai prijungiamas ar atjungiamas kroviklis. */
    private fun reportStatus(api: JarvisApi) {
        val (battery, charging) = PhoneFinder.battery(this) ?: return
        val now = System.currentTimeMillis()
        if (charging == statusCharging && now - statusSentAt < STATUS_REPORT_MS) return
        try {
            api.phoneStatus(battery, charging, atHome)
            statusCharging = charging
        } catch (e: Exception) {
            // Senas serveris be /phone/status ar laikina klaida: bandysime po minutės
            Log.w(TAG, "phone status", e)
        }
        statusSentAt = now
    }

    /** Patikrina, ar kompiuterio serveris pasiekiamas, ir prireikus perjungia režimą. */
    private fun checkLaptop() {
        fun ping() = prefs.isConfigured && runCatching { JarvisApi(prefs.serverUrl, prefs.token).health() }.isSuccess
        var online = ping()
        if (!online && laptopOnline && prefs.isConfigured) {
            // Vienas nepavykęs kartas (užimtas Whisper, Wi-Fi trūkčiojimas) dar nereiškia, kad kompiuteris išjungtas:
            // anksčiau telefonas iškart pereidavo į „Hey Jarvis“ ir „Jarvis“ nebeveikdavo
            Thread.sleep(3_000)
            online = ping()
        }
        setLaptop(online)
        checkCloud(online)
        if (online && System.currentTimeMillis() - homeSyncedAt > HOME_SYNC_MS) syncHome()
    }

    /** Pasiima balso, siurblio ir televizoriaus nustatymus iš kompiuterio, kad jie veiktų ir be jo. */
    private fun syncHome() {
        syncVoice()
        syncMemory()
        try {
            HomeDevices.syncFrom(prefs, JarvisApi(prefs.serverUrl, prefs.token))
            homeSyncedAt = System.currentTimeMillis()
        } catch (e: Exception) {
            // Senas serveris be /home/devices ar laikina klaida: bandysime kitą kartą
            Log.w(TAG, "home sync", e)
            homeSyncedAt = System.currentTimeMillis() - HOME_SYNC_MS + 5 * 60_000L
        }
    }

    private fun cloudApi() = JarvisApi(prefs.cloudUrl, prefs.token)

    /** Kompiuteris išjungtas: ar pasiekiamas Jarvio serveris debesyje (tada į klausimus atsako jis). */
    private fun checkCloud(laptop: Boolean) {
        val online = !laptop && prefs.hasCloud && runCatching { cloudApi().health() }.isSuccess
        if (online == cloudOnline) return
        cloudOnline = online
        if (online || !laptop) {
            WakeLog.add(this, if (online) "Kompiuteris išjungtas: atsako Jarvis debesyje" else "Debesies serveris nepasiekiamas")
        }
        if (online) syncMemory(cloudApi())
    }

    /** Ką Jarvis įsiminė apie vartotoją: kopija telefono AI ir telefone įsiminti faktai kompiuteriui. */
    private fun syncMemory(api: JarvisApi = JarvisApi(prefs.serverUrl, prefs.token)) {
        try {
            PhoneMemory.sync(prefs, api)
        } catch (e: Exception) {
            Log.w(TAG, "memory sync", e) // senas serveris be /memory – bandysime kitą kartą
        }
    }

    /**
     * Pasiima kompiuterio Gemini balso nustatymus (raktą, balsą, modelį, stilių), kad be kompiuterio telefonas
     * kalbėtų lygiai tuo pačiu balsu, ir iš anksto įgarsina dažnas frazes – be kompiuterio jos skambės iškart.
     */
    private fun syncVoice() {
        val json = try {
            JarvisApi(prefs.serverUrl, prefs.token).phoneVoice()
        } catch (e: Exception) {
            Log.w(TAG, "voice sync", e) // senas serveris be /voice/phone – lieka telefono nustatymai
            return
        }
        val before = prefs.voiceConfig?.cacheId
        prefs.pcVoice = json
        val cfg = prefs.voiceConfig
        if (cfg?.cacheId != before) {
            WakeLog.add(this, if (cfg != null) "Balsas be kompiuterio: Gemini ${cfg.voice}"
                else "Kompiuteris kalba ne Gemini balsu: be jo kalbės telefono balsas")
        }
        if (cfg != null && prefs.speakReplies) {
            runCatching { thinking.post { speech().warm(OFFLINE_PHRASES) } }
        }
    }

    private fun setLaptop(online: Boolean) {
        val changed = laptopOnline != online
        laptopOnline = online
        if (prefs.laptopWasOnline != online) prefs.laptopWasOnline = online
        JarvisStatus.update { it.copy(laptop = online) }
        if (!changed) return
        Log.i(TAG, if (online) "Kompiuteris pasiekiamas" else "Kompiuteris nepasiekiamas: veikiu telefone")
        WakeLog.add(this, if (online) "Kompiuteris pasiekiamas" else "Kompiuteris nepasiekiamas: klausausi „Hey Jarvis“ telefone")
        if (online) {
            serverDownUntil = 0L
            reportedAt = 0L // kompiuteris vėl pasiekiamas: pranešime, ar esame namie
        }
        warmFillers(online)
        // Režime „Jarvis“ vardą atpažįsta kompiuteris, todėl be jo klausomasi „Hey Jarvis“ telefone
        if (prefs.wakeMode == Prefs.WAKE_NAME && running.get()) reload.set(true)
        if (running.get() && JarvisStatus.state.value.phase == Phase.WAITING) setPhase(Phase.WAITING)
    }

    /** Ar Android nutildė šį įrašymą (mikrofoną gavo kita programėlė arba Jarvis jo fone neturi). */
    private fun isSilenced(recorder: AudioRecord) =
        runCatching { recorder.activeRecordingConfiguration?.isClientSilenced }.getOrNull() == true

    private fun onMic(event: MicWatch.Event, recorder: AudioRecord) {
        when (event) {
            MicWatch.Event.NONE -> return
            MicWatch.Event.LOST -> {
                // Android neatskleidžia, kuri programėlė įrašinėja, tik kad tokia yra
                val other = runCatching {
                    getSystemService(AudioManager::class.java).activeRecordingConfigurations
                        .any { it.clientAudioSessionId != recorder.audioSessionId }
                }.getOrDefault(false)
                Log.w(TAG, "mikrofonas nutildytas, kita programėlė įrašinėja: $other")
                WakeLog.add(
                    this,
                    "Mikrofonas negauna garso: " +
                        if (other) "jį naudoja kita programėlė" else "Android jį nutildė, kitų įrašinėjančių programėlių nėra",
                )
                micSilent = true
                fail(if (other) MIC_TAKEN_ERROR else SILENT_MIC_ERROR)
                setPhase(Phase.WAITING) // pranešimas viršuje parodo, kad Jarvis negirdi
            }
            // Jei mikrofoną laikė kita foninė programėlė, garsą gauna ta, kuri įrašyti pradėjo vėliausiai
            MicWatch.Event.RETRY -> reload.set(true)
            MicWatch.Event.BACK -> {
                micSilent = false
                JarvisStatus.update { it.copy(error = "") }
                WakeLog.add(this, "Mikrofonas vėl girdi")
                setPhase(Phase.WAITING)
            }
        }
    }

    /** Užklausa kompiuteriui nepavyko: patikriname dar kartą fone, o ne iškart keičiame režimą. */
    private fun laptopMaybeLost() {
        runCatching { monitor.execute { checkLaptop() } }
    }

    private fun stopListening() {
        running.set(false)
        monitorTask?.cancel(false)
        monitorTask = null
        phoneSyncTask?.cancel(false)
        phoneSyncTask = null
        presenceTask?.cancel(false)
        presenceTask = null
        watchTask?.cancel(false)
        watchTask = null
        networkCallback?.let { cb ->
            runCatching { getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(cb) }
        }
        networkCallback = null
        carConnection?.type?.removeObserver(carObserver)
        carConnection = null
        // Mikrofonas atlaisvinamas iškart, net jei garso gija dar laukia kompiuterio atsakymo:
        // kitaip iš naujo įjungtas klausymas galėjo gauti tylą ir nieko nebegirdėti
        runCatching { activeRecorder?.stop() }
        audioThread?.join(2000)
        audioThread = null
        wakeLock?.takeIf { it.isHeld }?.release()
        wakeLock = null
        JarvisStatus.update { it.copy(phase = Phase.OFF, score = 0f) }
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    @SuppressLint("MissingPermission") // leidimas patikrinamas MainActivity prieš paleidžiant
    private fun audioLoop() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
        try {
            // Paskutinė žinoma būsena: režimas „Jarvis“ veikia iškart, jei kompiuteris ką tik buvo pasiekiamas
            laptopOnline = prefs.isConfigured && prefs.laptopWasOnline
            JarvisStatus.update { it.copy(laptop = laptopOnline) }
            var failures = 0
            while (running.get()) {
                reload.set(false)
                val started = SystemClock.elapsedRealtime()
                listenLoop()
                if (!running.get()) break
                if (reload.get()) continue
                // Mikrofono klaida (pvz. naktį persikrovė Android garso sistema): bandoma vėl, o ne išjungiama
                if (SystemClock.elapsedRealtime() - started > RETRY_LISTEN_MAX_MS) failures = 0
                val wait = retryDelay(failures++)
                if (failures == 1) {
                    WakeLog.add(this, "Klausymas nutrūko (${JarvisStatus.state.value.error.ifBlank { "nežinoma klaida" }}): bandau iš naujo")
                }
                val until = SystemClock.elapsedRealtime() + wait
                while (running.get() && !reload.get() && SystemClock.elapsedRealtime() < until) Thread.sleep(200)
            }
        } finally {
            // Jei garso gija nutrūko, išjungiama visa paslauga (pranešimas dingsta)
            if (running.get()) ContextCompat.getMainExecutor(this).execute { stopListening() }
        }
    }

    @SuppressLint("MissingPermission")
    private fun listenLoop() {
        val nameMode = prefs.wakeMode == Prefs.WAKE_NAME && laptopOnline
        val detector = if (nameMode) null else try {
            WakeWordDetector(this)
        } catch (e: Exception) {
            Log.e(TAG, "detector", e)
            fail("Nepavyko įkelti „Hey Jarvis“ modelio: ${e.message}")
            return
        }
        val wakeVoice = if (detector == null) null else WakeVoice.decode(prefs.wakeVoice)
        val wakeRepeat = WakeRepeat()
        val segmenter = PhraseSegmenter()
        val minBuf = AudioRecord.getMinBufferSize(
            WakeWordDetector.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
        )
        val recorder = AudioRecord(
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
            WakeWordDetector.SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            // ~2 s atsarga: kai ekrane kita programėlė, Jarvis gauna mažiau procesoriaus ir gali trumpam atsilikti
            max(minBuf, WakeWordDetector.CHUNK * 2 * BUFFER_CHUNKS),
        )
        if (recorder.state != AudioRecord.STATE_INITIALIZED) {
            fail("Nepavyko įjungti mikrofono")
            detector?.close()
            recorder.release()
            return
        }
        val tones = ToneGenerator(AudioManager.STREAM_MUSIC, 60)
        val chunk = ShortArray(WakeWordDetector.CHUNK)
        val gate = WakeGate()
        var n = 0
        var chunks = 0
        var silenced = false
        var slowMs = 0L
        var slowChunks = 0
        var nearMiss = 0f
        try {
            recorder.startRecording()
            activeRecorder = recorder
            busy.set(false)
            setPhase(Phase.WAITING)
            // Perkūrus nutildytą įrašymą klaida lieka, kol garsas tikrai grįžta
            JarvisStatus.update { it.copy(error = if (micSilent) it.error else "", score = 0f) }
            while (running.get() && !reload.get()) {
                if (!readChunk(recorder, chunk)) break
                if (++chunks % SILENCED_CHECK_CHUNKS == 0) silenced = isSilenced(recorder)
                onMic(micWatch.feed(chunk.all { it == 0.toShort() }, silenced, System.currentTimeMillis()), recorder)
                val lang = interpretLang
                if (lang != null) {
                    interpretLang = null
                    busy.set(true)
                    try {
                        interpretLoop(recorder, chunk, lang)
                    } finally {
                        busy.set(false)
                    }
                    detector?.reset()
                    wakeVoice?.reset()
                    wakeRepeat.reset()
                    gate.reset()
                    segmenter.reset()
                    continue
                }
                if (listenNow.getAndSet(false)) {
                    val followUp = followUpNext.getAndSet(false)
                    busy.set(true)
                    try {
                        handleCommand(recorder, chunk, if (nameMode) segmenter.noise else gate.noise, tones, followUp)
                    } finally {
                        busy.set(false)
                    }
                    detector?.reset()
                    wakeVoice?.reset()
                    wakeRepeat.reset()
                    gate.reset()
                    segmenter.reset()
                    continue
                }
                if ((announcements.isNotEmpty() || dueReminders.isNotEmpty()) && !busy.get()) {
                    busy.set(true)
                    try {
                        watchWhileSpeaking(recorder) { announceMessages() }
                    } finally {
                        busy.set(false)
                    }
                    if (takeBarge()) afterBarge(tones)
                    // Išmetamas garsas, susikaupęs kol kalbėjome (kad Jarvis neišgirstų savęs)
                    dropBuffered(recorder, chunk)
                    detector?.reset()
                    wakeVoice?.reset()
                    wakeRepeat.reset()
                    gate.reset()
                    segmenter.reset()
                    setPhase(Phase.WAITING)
                    continue
                }
                if (detector == null) {
                    // Režimas „Jarvis“
                    if (busy.get()) {
                        segmenter.reset()
                        bargeFeed(chunk) // atsakymas groja kitoje gijoje – čia klausomės pertraukimo
                        continue
                    }
                    val phrase = segmenter.feed(chunk) ?: continue
                    hearPhrase(phrase, tones)
                    continue
                }
                val started = SystemClock.elapsedRealtime()
                val score = detector.process(chunk)
                slowMs += SystemClock.elapsedRealtime() - started
                if (++slowChunks == SPEED_CHECK_CHUNKS) {
                    // Gabalas trunka 80 ms: jei modelis dirba beveik tiek pat, garsas pradingsta ir vardas neišgirstamas
                    val average = slowMs / slowChunks
                    if (average >= SLOW_MODEL_MS && SystemClock.elapsedRealtime() - slowLoggedAt > SLOW_LOG_EVERY_MS) {
                        slowLoggedAt = SystemClock.elapsedRealtime()
                        WakeLog.add(this, "Telefonas nespėja klausytis: $average ms vienam 80 ms gabalui")
                    }
                    slowMs = 0
                    slowChunks = 0
                }
                val ownVoice = wakeVoice?.feed(detector.lastEmbedding, score) == true
                val repeated = wakeRepeat.feed(detector.lastEmbedding, score)
                val woke = gate.feed(score, CommandRecorder.rms(chunk), prefs.threshold, ownVoice, repeated)
                // Žurnale matosi ir „beveik“ išgirsti „Hey Jarvis“ (tikimybė žemiau slenksčio): kitaip nežinotume,
                // ar modelis vardą girdi silpnai, ar visai negirdi
                if (score > nearMiss) nearMiss = score
                if (score < WakeGate.ATTEMPT_END && nearMiss > 0f) {
                    if (nearMiss >= WakeGate.NEAR_MISS_MIN && nearMiss < prefs.threshold) {
                        WakeLog.add(this, "„Hey Jarvis“ beveik: %.2f (slenkstis %.2f)".format(nearMiss, prefs.threshold))
                    }
                    nearMiss = 0f
                }
                if (++n % 6 == 0) JarvisStatus.update { it.copy(score = score) }
                gate.rejected?.let {
                    Log.i(TAG, "Hey Jarvis atmestas ($score): $it")
                    WakeLog.add(this, "„Hey Jarvis“ atmestas: %.2f, %s".format(score, it))
                }
                if (woke) {
                    nearMiss = 0f
                    Log.i(TAG, "Hey Jarvis ($score)")
                    val how = (if (ownVoice) " (tavo balso pavyzdys)" else if (gate.wokeOnRepeat) " (pakartojus)" else "") + (if (laptopOnline) "" else " (be kompiuterio)")
                    WakeLog.add(this, "„Hey Jarvis“ %.2f%s".format(score, how))
                    handleCommand(recorder, chunk, gate.noise, tones)
                    detector.reset()
                    wakeVoice?.reset()
                    wakeRepeat.reset()
                    gate.reset()
                }
            }
        } catch (e: Exception) {
            Log.e(TAG, "audio loop", e)
            // Paslauga jau sustabdyta (Android ją perkrovė): sena garso gija tyliai baigiasi, klaidos nerodo
            fail("Klausymas sustojo: ${e.message}")
        } finally {
            if (activeRecorder === recorder) activeRecorder = null
            runCatching { recorder.stop() }
            recorder.release()
            tones.release()
            detector?.close()
            bargeDetector?.close()
            bargeDetector = null
        }
    }

    /**
     * Režimas „Jarvis“: frazė siunčiama kompiuteriui atpažinti (atskirame sraute, kad mikrofonas
     * tuo metu toliau klausytųsi). Jei ji prasideda „Jarvis“, komanda vykdoma.
     */
    private fun hearPhrase(phrase: ShortArray, tones: ToneGenerator) {
        if (System.currentTimeMillis() < serverDownUntil) return
        // Jei serveris lėtas, eilė neauga (bet „Hei Jarvis“ po triukšmo frazės neišmetamas)
        if (pendingPhrases.incrementAndGet() > MAX_PENDING_PHRASES) {
            pendingPhrases.decrementAndGet()
            return
        }
        val wav = PhraseSegmenter.wav(phrase)
        hearing.post {
            try {
                if (!running.get() || busy.get()) return@post
                val api = JarvisApi(prefs.serverUrl, prefs.token)
                val heard = try {
                    api.hear(wav)
                } catch (e: Exception) {
                    Log.w(TAG, "hear", e)
                    // Serveris nepasiekiamas: kurį laiką nesiunčiame, kad neeikvotume baterijos
                    serverDownUntil = System.currentTimeMillis() + 15_000
                    if (isUnreachable(e)) laptopMaybeLost() else fail(e.message ?: e.toString())
                    return@post
                }
                if (JarvisStatus.state.value.error.isNotEmpty()) JarvisStatus.update { it.copy(error = "") }
                if (!heard.addressed || !running.get()) return@post
                Log.i(TAG, "Jarvis: ${heard.text}")
                WakeLog.add(this, "„Jarvis“ (kompiuteris išgirdo): ${heard.text}")
                if (heard.command.isBlank()) {
                    // Pasakyta tik „Jarvis“: pyptelėjimas ir laukiame komandos
                    listenNow.set(true)
                    return@post
                }
                busy.set(true)
                var more = false
                try {
                    tones.startTone(ToneGenerator.TONE_PROP_ACK, 80)
                    JarvisStatus.update { it.copy(heard = heard.text, reply = "") }
                    setPhase(Phase.THINKING)
                    try {
                        if (!handleOnPhone(heard.command, api)) more = respond(api, command(api, heard.command))
                    } catch (e: Exception) {
                        Log.e(TAG, "command", e)
                        if (isUnreachable(e)) {
                            // Kompiuteris dingo tarp atpažinimo ir komandos: atsako telefonas
                            laptopMaybeLost()
                            more = respondOnPhone(heard.command)
                        } else {
                            tones.startTone(ToneGenerator.TONE_PROP_NACK, 300)
                            JarvisStatus.update { it.copy(error = e.message ?: e.toString()) }
                            api.setState("idle")
                        }
                    }
                } finally {
                    if (running.get()) setPhase(Phase.WAITING)
                    busy.set(false)
                    if (takeBarge()) afterBarge(tones) else if (more) listenForFollowUp()
                }
            } finally {
                pendingPhrases.decrementAndGet()
            }
        }
    }

    /**
     * Parodo ir (jei įjungta) pasako atsakymą. Jei komandą jau įvykdė kompiuteris, jis ir atsakė.
     * @return true – galima klausytis pokalbio tęsinio be „Jarvis“.
     */
    private fun respond(api: JarvisApi, r: VoiceReply): Boolean {
        if (r.duplicate) {
            JarvisStatus.update { it.copy(reply = r.reply, error = "") }
            return false
        }
        JarvisStatus.update { it.copy(reply = r.reply, error = "") }
        if (prefs.speakReplies && r.reply.isNotBlank()) {
            setPhase(Phase.SPEAKING)
            playReply(api, r.reply, r.lang)
        }
        api.setState("idle")
        r.interpret?.let { lang ->
            if (lang != "off") interpretLang = lang
            return false
        }
        return prefs.followUp
    }

    /**
     * Komanda kompiuteriui. Jei atsakymo nėra per 1,5 s – „Minutėlę.“ (iš talpyklos, skamba iškart),
     * po 9 s – „Dar ieškau, minutėlę.“, kad būtų aišku, jog Jarvis girdėjo ir dirba.
     */
    private fun command(api: JarvisApi, text: String): VoiceReply {
        val started = System.currentTimeMillis()
        return withFiller(api) { api.command(text) }.also {
            WakeLog.add(this, "Atsakymas per %.1f s".format((System.currentTimeMillis() - started) / 1000.0))
        }
    }

    private fun <T> withFiller(api: JarvisApi?, work: () -> T): T {
        if (!prefs.speakReplies) return work()
        // Kompiuteris praneša, ką daro („Ieškau internete.“) – Jarvis tai ir pasako, ne visada „Minutėlę.“
        val activity: (() -> Thinking.Doing?)? = if (api != null && laptopOnline) ({ api.activity() }) else null
        return Thinking.withFiller(thinking, { text -> sayFiller(text, api) }, activity = activity, work = work)
    }

    /** „Minutėlę.“ kol galvojama: kompiuterio balsu (talpykloje), be kompiuterio – telefono balsu. */
    private fun sayFiller(text: String, api: JarvisApi?) {
        setPhase(Phase.SPEAKING)
        try {
            if (api != null && laptopOnline) ReplyPlayer(this).playBlocking(replyCache.get(text) { api.speak(it, thinking = true) })
            else speakOnPhone(text, thinking = true)
        } catch (e: Exception) {
            Log.w(TAG, "filler", e)
        } finally {
            setPhase(Phase.THINKING)
        }
    }

    /** „Minutėlę.“ ir kitos frazės įgarsinamos iš anksto, kad kalbant skambėtų iškart. */
    private fun warmFillers(online: Boolean) {
        if (!prefs.speakReplies) return
        runCatching {
            thinking.post {
                if (online && !fillersWarm && prefs.isConfigured) {
                    val api = JarvisApi(prefs.serverUrl, prefs.token)
                    fillersWarm = Thinking.ALL.all { p ->
                        runCatching { replyCache.get(p) { api.speak(it, thinking = true) } }.isSuccess
                    }
                } else if (!online) {
                    speech().warm(Thinking.ALL)
                }
            }
        }
    }

    /**
     * Atsakymas kompiuterio balsu. Ilgas – dalimis: pirmas sakinys groja, kol kompiuteris įgarsina likusį tekstą.
     * Kompiuterio balsas nepasiekiamas – kalba telefono balsas.
     */
    private fun playReply(api: JarvisApi, text: String, lang: String?) {
        val (first, rest) = Thinking.splitFirstSentence(text)
        val next = if (rest.isNotEmpty()) runCatching { thinking.submit(Callable { replyCache.get(rest, lang) { api.speak(it, lang) } }) }.getOrNull() else null
        val audio = try {
            replyCache.get(first, lang) { api.speak(it, lang) }
        } catch (e: Exception) {
            Log.w(TAG, "speak", e)
            next?.cancel(true)
            speakOnPhone(text, lang)
            return
        }
        ReplyPlayer(this).playBlocking(audio)
        if (next == null) return
        try {
            ReplyPlayer(this).playBlocking(next.get(2, TimeUnit.MINUTES))
        } catch (e: Exception) {
            Log.w(TAG, "speak rest", e)
            speakOnPhone(rest, lang)
        }
    }

    /** Po atsakymo: dar kelias sekundes klausomės tęsinio (garso gijoje). */
    private fun listenForFollowUp() {
        if (!prefs.followUp || !running.get()) return
        followUpNext.set(true)
        listenNow.set(true)
    }

    /**
     * Telefono valdymas (skambučiai, SMS, žinutės, žibintuvėlis...) vykdomas telefone ir tada, kai
     * kompiuteris įjungtas. @return false, jei komanda ne telefonui.
     */
    private fun handleOnPhone(command: String, api: JarvisApi?): Boolean {
        val r = try {
            phoneControl.answerPending(command)
                ?: extras.handle(command, laptopOnline)
                ?: phoneControl.handle(command, laptopOnline)
        } catch (e: Exception) {
            Log.e(TAG, "phone control", e)
            PhoneControl.Result("Nepavyko: ${e.message ?: "nežinoma klaida"}.")
        } ?: return false
        Log.i(TAG, "Telefonas: $command -> ${r.reply}")
        JarvisStatus.update { it.copy(reply = r.reply, error = "") }
        say(r.reply, api)
        r.afterSpeech?.let { action ->
            try {
                action()
            } catch (e: Exception) {
                Log.e(TAG, "phone action", e)
                fail("Nepavyko: ${e.message}")
            }
        }
        api?.let { background.post { it.setState("idle") } }
        // Jarvis paklausė „taip ar ne“: klausomės iškart, be pažadinimo žodžio
        if (r.expectsAnswer) {
            WakeLog.add(this, "Laukiu atsakymo „taip ar ne“")
            listenNow.set(true)
        }
        return true
    }

    /** Pasako tekstą: Leono balsu per kompiuterį, jei jis pasiekiamas, kitaip telefono balsu. */
    private fun say(text: String, api: JarvisApi?) {
        if (!prefs.speakReplies || text.isBlank()) return
        setPhase(Phase.SPEAKING)
        if (api != null && laptopOnline) {
            try {
                ReplyPlayer(this).playBlocking(replyCache.get(text) { api.speak(it) })
                return
            } catch (e: Exception) {
                Log.w(TAG, "speak", e)
            }
        }
        speakOnPhone(text)
    }

    /** Ką tik atėjusios žinutės perskaitomos balsu (jei tai įjungta nustatymuose). */
    private fun announceMessages() {
        val api = if (laptopOnline) JarvisApi(prefs.serverUrl, prefs.token) else null
        while (running.get()) {
            if (barged.get()) break
            val text = dueReminders.poll() ?: break
            WakeLog.add(this, "Priminimas: $text")
            JarvisStatus.update { it.copy(heard = "", reply = text) }
            say(text, api)
        }
        while (running.get()) {
            if (barged.get()) break
            val m = announcements.poll() ?: break
            MessageStore.markRead(m)
            WakeLog.add(this, "Skaitoma žinutė: ${m.sender} per ${m.app}")
            JarvisStatus.update { it.copy(heard = "", reply = m.spoken()) }
            say("Žinutė. ${m.spoken()}", api)
        }
    }

    /**
     * Telefono režimas: atsako Claude tiesiai iš telefono ir Android balsas.
     * @return true – galima klausytis pokalbio tęsinio.
     */
    private fun respondOnPhone(command: String): Boolean {
        setPhase(Phase.THINKING)
        // „Kaip angliškai ...“: verčia Google (nemokamai), taria tos kalbos telefono balsas
        PhoneTranslator.parse(command)?.let { req ->
            val out = runCatching { PhoneTranslator.translate(req.text, req.to) }
                .onFailure { Log.w(TAG, "translate", it) }.getOrNull()
            if (!out.isNullOrBlank()) {
                JarvisStatus.update { it.copy(reply = out, error = "") }
                if (prefs.speakReplies) {
                    setPhase(Phase.SPEAKING)
                    speakOnPhone(out, req.to)
                }
                return prefs.followUp
            }
        }
        // Siurblys ir televizorius tiesiai iš telefono (namų Wi-Fi), kai kompiuteris išjungtas.
        // Ne namie jų pasiekti negalima: pasakome kodėl, užuot laukę, kol baigsis ryšio bandymai.
        if (atHome == false && home.parse(command) != null) {
            JarvisStatus.update { it.copy(reply = HomeRemote.AWAY, error = "") }
            say(HomeRemote.AWAY, null)
            return prefs.followUp
        }
        home.handle(command)?.let { reply ->
            Log.i(TAG, "Namai: $command -> $reply")
            JarvisStatus.update { it.copy(reply = reply, error = "") }
            say(reply, null)
            return prefs.followUp
        }
        if (handleOnPhone(command, null)) return false
        val words = command.split(Regex("\\s+")).map(PhoneTranslator::plain).filter { it.isNotEmpty() }
        if (VERTIMAS.containsMatchIn(words.joinToString("_"))) {
            val text = "Gyvas vertimas veikia, kai kompiuteris įjungtas."
            JarvisStatus.update { it.copy(reply = text, error = "") }
            say(text, null)
            return false
        }
        // Užrašai ir pirkinių sąrašas: išsaugomi telefone ir nusiunčiami kompiuteriui, kai jis bus pasiekiamas
        PhoneNotes.handle(prefs, command)?.let { reply ->
            Log.i(TAG, "Užrašai: $command -> $reply")
            JarvisStatus.update { it.copy(reply = reply, error = "") }
            say(reply, null)
            return prefs.followUp
        }
        val reply = withFiller(null) { askCloud(command) ?: phoneBrain.answer(command) }
        JarvisStatus.update { it.copy(reply = reply, error = "") }
        if (prefs.speakReplies && reply.isNotBlank()) {
            setPhase(Phase.SPEAKING)
            speakOnPhone(reply)
        }
        return prefs.followUp
    }

    /**
     * Kompiuteris išjungtas, bet veikia Jarvis debesyje: jis atsako su Claude, atmintimi, užrašais ir priminimais.
     * null – debesies nėra ar jis neatsakė (tada atsako pats telefonas).
     */
    private fun askCloud(command: String): String? {
        if (!cloudOnline) return null
        return try {
            cloudApi().command(command).reply.takeIf { it.isNotBlank() }
        } catch (e: Exception) {
            Log.w(TAG, "cloud", e)
            if (isUnreachable(e)) cloudOnline = false
            null
        }
    }

    @Synchronized
    private fun speech(): PhoneSpeech = phoneSpeech ?: PhoneSpeech(this).also { phoneSpeech = it }

    private fun speakOnPhone(text: String, lang: String? = null, thinking: Boolean = false) {
        // Telefono atsakymas matosi pažadinimų žurnale (ekrane atsakymai nerodomi)
        WakeLog.add(this, "Atsakymas (telefonas): ${text.take(160)}")
        val tts = speech()
        val ok = if (lang == null || lang == "lt") tts.speakBlocking(text, thinking = thinking)
        else tts.speakBlocking(text, PhoneTranslator.locale(lang))
        if (!ok) {
            WakeLog.add(this, "Telefono balsas neveikia (Teksto į kalbą išvestis)")
            fail("Telefono balsas neveikia: patikrinkite Nustatymai → Teksto į kalbą išvestis")
        }
    }

    /**
     * Gyvas vertimas (kai kompiuteris įjungtas): kiekviena frazė siunčiama kompiuteriui, jis atpažįsta
     * kalbą (lietuvių ar `lang`), išverčia, o telefonas pasako vertimą. „Baik vertimą“ – pabaiga.
     */
    private fun interpretLoop(recorder: AudioRecord, chunk: ShortArray, lang: String) {
        if (!laptopOnline) {
            say("Gyvas vertimas veikia, kai kompiuteris įjungtas.", null)
            return
        }
        val api = JarvisApi(prefs.serverUrl, prefs.token)
        val segmenter = PhraseSegmenter()
        dropBuffered(recorder, chunk)
        setPhase(Phase.LISTENING)
        var idle = 0
        while (running.get() && !reload.get()) {
            if (!readChunk(recorder, chunk)) return
            val phrase = segmenter.feed(chunk)
            if (phrase == null) {
                if (++idle >= INTERPRET_IDLE_CHUNKS) {
                    say("Vertimą baigiu, nes niekas nekalba.", api)
                    break
                }
                continue
            }
            idle = 0
            setPhase(Phase.THINKING)
            val r = try {
                api.interpret(PhraseSegmenter.wav(phrase), lang)
            } catch (e: Exception) {
                Log.w(TAG, "interpret", e)
                if (isUnreachable(e)) {
                    laptopMaybeLost()
                    speakOnPhone("Kompiuteris nepasiekiamas, vertimą baigiu.")
                    break
                }
                setPhase(Phase.LISTENING)
                continue
            }
            if (r.heard.isNotBlank()) JarvisStatus.update { it.copy(heard = r.heard, reply = r.text, error = "") }
            if (r.stop) {
                say(r.text, api)
                break
            }
            if (r.text.isNotBlank() && prefs.speakReplies) {
                setPhase(Phase.SPEAKING)
                try {
                    ReplyPlayer(this).playBlocking(replyCache.get(r.text, r.lang) { api.speak(it, r.lang) })
                } catch (e: Exception) {
                    Log.w(TAG, "speak", e)
                    speakOnPhone(r.text, r.lang)
                }
            }
            // Išmetamas garsas, susikaupęs kol kalbėjome (kad neverstų savo paties balso)
            dropBuffered(recorder, chunk)
            segmenter.reset()
            setPhase(Phase.LISTENING)
        }
        background.post { api.setState("idle") }
        setPhase(Phase.WAITING)
    }

    /**
     * Komanda be kompiuterio: mikrofonas trumpam atiduodamas Android kalbos atpažinimui,
     * tada atsako Claude per Anthropic API ir Android balsas.
     */
    private fun handlePhoneCommand(recorder: AudioRecord, tones: ToneGenerator, followUp: Boolean = false): Boolean {
        if (!followUp) tones.startTone(ToneGenerator.TONE_PROP_BEEP, 120)
        JarvisStatus.update { it.copy(heard = "", reply = "", error = "") }
        setPhase(Phase.LISTENING)
        runCatching { recorder.stop() }
        val result = try {
            hearOnPhone(followUp, tones)
        } finally {
            if (running.get()) recorder.startRecording()
        }
        return when (result) {
            is PhoneRecognizer.Result.Text -> {
                val command = stripWakeWord(result.text)
                Log.i(TAG, "Telefonas išgirdo: ${result.text}")
                WakeLog.add(this, "${if (followUp) "Tęsinys" else "Komanda"} (telefonas): ${result.text}")
                JarvisStatus.update { it.copy(heard = result.text) }
                if (followUp && Conversation.isGoodbye(command)) return false
                tones.startTone(ToneGenerator.TONE_PROP_ACK, 80)
                if (command.isBlank()) {
                    JarvisStatus.update { it.copy(reply = "Nieko neišgirdau") }
                    false
                } else {
                    watchWhileSpeaking(recorder) { respondOnPhone(command) }
                }
            }
            PhoneRecognizer.Result.NothingHeard -> {
                // Tęsinio nebuvo – tyliai grįžtame laukti pažadinimo
                if (!followUp) {
                    WakeLog.add(this, "Komanda (telefonas): nieko neišgirdau")
                    tones.startTone(ToneGenerator.TONE_PROP_NACK, 150)
                    JarvisStatus.update { it.copy(heard = "", reply = "Nieko neišgirdau") }
                }
                false
            }
            is PhoneRecognizer.Result.Error -> {
                if (!followUp) {
                    tones.startTone(ToneGenerator.TONE_PROP_NACK, 300)
                    fail(result.message)
                    clearErrorLater(result.message)
                }
                false
            }
        }
    }

    /**
     * Android atpažinimas kartais pasiduoda po sekundės („nieko neišgirdau“), žmogui dar nepradėjus kalbėti.
     * Po pažadinimo tada klausomasi iš naujo; pokalbio tęsinyje tyla reiškia pabaigą.
     */
    private fun hearOnPhone(followUp: Boolean, tones: ToneGenerator): PhoneRecognizer.Result {
        val started = SystemClock.elapsedRealtime()
        var retries = 0
        while (true) {
            val result = phoneRecognizer.recognizeBlocking()
            val waited = SystemClock.elapsedRealtime() - started
            if (result is PhoneRecognizer.Result.Error) {
                val again = result.transient && retries < RECOGNIZER_RETRIES && running.get()
                WakeLog.add(this, "Komanda (telefonas): ${result.message}${if (again) ", bandau iš naujo" else ""}")
                if (!again) return result
                Thread.sleep(RECOGNIZER_RETRY_MS shl retries++)
                // Pasakyta komanda dingo kartu su atpažinimu: signalas reiškia, kad ją reikia pakartoti
                if (!followUp) tones.startTone(ToneGenerator.TONE_PROP_BEEP, 120)
                continue
            }
            if (followUp || !running.get() || result !is PhoneRecognizer.Result.NothingHeard ||
                waited >= PHONE_COMMAND_WAIT_MS
            ) return result
            WakeLog.add(this, "Komanda (telefonas): atpažinimas baigėsi po $waited ms, klausausi toliau")
        }
    }

    /**
     * Įrašo komandą po pažadinimo ir ją įvykdo.
     * @param followUp pokalbio tęsinys po atsakymo: be signalo, laukiama trumpiau, tyla – tiesiog pabaiga.
     */
    private fun handleCommand(
        recorder: AudioRecord, chunk: ShortArray, noise: Double, tones: ToneGenerator, followUp: Boolean = false,
    ) {
        var more = false
        if (!laptopOnline) {
            more = handlePhoneCommand(recorder, tones, followUp)
            dropBuffered(recorder, chunk)
            setPhase(Phase.WAITING)
            if (takeBarge()) afterBarge(tones) else if (more) listenForFollowUp()
            return
        }
        val api = JarvisApi(prefs.serverUrl, prefs.token)
        if (!followUp) tones.startTone(ToneGenerator.TONE_PROP_BEEP, 120)
        JarvisStatus.update { it.copy(heard = "", reply = "") }
        setPhase(Phase.LISTENING)
        background.post { api.setState("listening") }

        val command = CommandRecorder(noise, if (followUp) FOLLOW_UP_CHUNKS else CommandRecorder.NO_SPEECH_CHUNKS)
        var result: CommandRecorder.Result
        do {
            if (!readChunk(recorder, chunk)) return
            result = command.add(chunk)
        } while (result == CommandRecorder.Result.CONTINUE && running.get())

        if (result != CommandRecorder.Result.DONE) {
            if (!followUp) {
                WakeLog.add(this, "Komanda: nieko neišgirdau")
                tones.startTone(ToneGenerator.TONE_PROP_NACK, 150)
                JarvisStatus.update { it.copy(heard = "", reply = "Nieko neišgirdau") }
            }
            setPhase(Phase.WAITING)
            background.post { api.setState("idle") }
            return
        }

        setPhase(Phase.THINKING)
        watchWhileSpeaking(recorder) { try {
            // Kompiuteris tik atpažįsta tekstą; telefono komandas (skambučiai, SMS...) vykdo telefonas,
            // kitas – kompiuteris
            val heard = api.hear(command.wav(), followUp)
            val text = if (heard.addressed) heard.command else if (followUp) "" else heard.text.trim()
            WakeLog.add(
                this,
                "${if (followUp) "Tęsinys" else "Komanda"}: ${heard.text.ifBlank { "(tyla)" }}" +
                    if (heard.owner) "" else " – ne savininko balsas, ignoruoju",
            )
            if (!heard.owner) Log.i(TAG, "Ne savininko balsas, ignoruoju: ${heard.text}")
            else JarvisStatus.update { it.copy(heard = heard.text) }
            if (!heard.owner || (followUp && Conversation.isGoodbye(text))) {
                background.post { api.setState("idle") }
            } else if (text.isBlank()) {
                if (!followUp) {
                    tones.startTone(ToneGenerator.TONE_PROP_NACK, 150)
                    JarvisStatus.update { it.copy(reply = "Nieko neišgirdau") }
                }
                background.post { api.setState("idle") }
            } else if (!handleOnPhone(text, api)) {
                more = respond(api, command(api, text))
            }
        } catch (e: Exception) {
            Log.e(TAG, "command", e)
            tones.startTone(ToneGenerator.TONE_PROP_NACK, 300)
            if (isUnreachable(e)) {
                // Įrašas jau padarytas kompiuterio Whisper'iui, todėl paprašome pakartoti telefonui
                laptopMaybeLost()
                speakOnPhone("Kompiuteris nepasiekiamas. Pakartokite, atsakysiu iš telefono.")
            } else {
                JarvisStatus.update { it.copy(error = e.message ?: e.toString()) }
                background.post { api.setState("idle") }
            }
        } }
        // Išmetamas garsas, susikaupęs kol laukėme serverio ar kalbėjome
        dropBuffered(recorder, chunk)
        setPhase(Phase.WAITING)
        if (takeBarge()) afterBarge(tones) else if (more) listenForFollowUp()
    }

    /**
     * Vykdo [block] (atsakymą), o tuo metu atskira gija skaito mikrofoną ir klausosi „Hey Jarvis“:
     * garso gija tuo metu užimta, todėl mikrofonas kitaip nebūtų skaitomas. Išgirdus – Jarvis nutyla.
     */
    private fun <T> watchWhileSpeaking(recorder: AudioRecord, block: () -> T): T {
        if (!prefs.bargeIn || bargeBroken || !prefs.speakReplies) return block()
        val stop = AtomicBoolean(false)
        val watcher = Thread({
            val buf = ShortArray(WakeWordDetector.CHUNK)
            while (!stop.get() && running.get()) {
                var off = 0
                while (off < buf.size && !stop.get()) {
                    val n = recorder.read(buf, off, buf.size - off)
                    if (n <= 0) return@Thread
                    off += n
                }
                if (!stop.get()) bargeFeed(buf)
            }
        }, "jarvis-barge-in")
        watcher.start()
        try {
            return block()
        } finally {
            stop.set(true)
            watcher.join(1000)
        }
    }

    /** Vienas mikrofono gabalas, kol Jarvis kalba: ar tai „Hey Jarvis“ (pertraukimas)? */
    private fun bargeFeed(chunk: ShortArray) {
        if (!prefs.bargeIn || bargeBroken || barged.get()) return
        if (JarvisStatus.state.value.phase != Phase.SPEAKING) {
            bargeGate.reset()
            return
        }
        val det = bargeDetector ?: try {
            WakeWordDetector(this).also { bargeDetector = it }
        } catch (e: Exception) {
            Log.e(TAG, "barge detector", e)
            bargeBroken = true
            return
        }
        val score = det.process(chunk)
        // Jarvio balsas garsiakalbyje kelia triukšmo lygį: pertraukia tik aiškiai garsesnis „Hey Jarvis“
        if (bargeGate.feed(score, CommandRecorder.rms(chunk), max(prefs.threshold, BARGE_MIN_SCORE))) {
            Log.i(TAG, "Pertraukta kalbant ($score)")
            WakeLog.add(this, "Pertraukta kalbant: „Hey Jarvis“ %.2f".format(score))
            barged.set(true)
            ReplyPlayer.hush()
            phoneSpeech?.hush()
        }
    }

    /** Ar atsakymas buvo pertrauktas; kartu vėl leidžia groti garsą. */
    private fun takeBarge(): Boolean {
        val was = barged.getAndSet(false)
        ReplyPlayer.unhush()
        bargeGate.reset()
        bargeDetector?.reset()
        return was
    }

    /** Po pertraukimo: pyptelėjimas ir klausomės komandos be „Jarvis“ (tyla ar „užteks“ – pabaiga). */
    private fun afterBarge(tones: ToneGenerator) {
        if (!running.get()) return
        tones.startTone(ToneGenerator.TONE_PROP_ACK, 80)
        followUpNext.set(true)
        listenNow.set(true)
    }

    /** Išmeta visą sukauptą garsą (iki ~2 s), kad Jarvis neišgirstų savo paties atsakymo. */
    private fun dropBuffered(recorder: AudioRecord, chunk: ShortArray) {
        repeat(BUFFER_CHUNKS * 2) {
            if (recorder.read(chunk, 0, chunk.size, AudioRecord.READ_NON_BLOCKING) < chunk.size) return
        }
    }

    private fun readChunk(recorder: AudioRecord, chunk: ShortArray): Boolean {
        var off = 0
        val before = SystemClock.elapsedRealtime()
        while (off < chunk.size) {
            val n = recorder.read(chunk, off, chunk.size - off)
            // Klausymas išjungtas ar perkraunamas, mikrofonas sustabdytas
            if (n <= 0 && (!running.get() || reload.get())) return false
            if (n < 0) {
                fail("Mikrofono klaida ($n)")
                return false
            }
            off += n
        }
        val now = SystemClock.elapsedRealtime()
        if (now - before > MIC_STUCK_MS) {
            WakeLog.add(this, "Telefonas buvo užmigdęs klausymą ${(now - before) / 1000} s")
        }
        lastChunkAt = now
        return true
    }

    private fun setPhase(phase: Phase) {
        JarvisStatus.update { it.copy(phase = phase) }
        getSystemService(NotificationManager::class.java)
            .notify(NOTIFICATION_ID, buildNotification(if (phase == Phase.WAITING) waitingText() else phase.label))
    }

    private fun waitingText() = when {
        micSilent -> "Negirdžiu: mikrofonas užimtas. Palieskite, kad vėl klausyčiau"
        laptopOnline -> "Laukiu ${prefs.wakePhrase}"
        else -> "Laukiu „Hey Jarvis“ (be kompiuterio)"
    }

    private fun isUnreachable(e: Exception) =
        e is JarvisApiException && e.unreachable

    private fun stripWakeWord(text: String) =
        text.trim().replace(Regex("^(hey\\s+)?(d?žarvis|jarvis)[\\s,.!]*", RegexOption.IGNORE_CASE), "").trim()

    /** Praėjusios komandos klaida po kiek laiko dingsta: Jarvis vėl klausosi, o užrašas rodytų, kad sugedo. */
    private fun clearErrorLater(message: String) {
        runCatching {
            monitor.schedule({
                JarvisStatus.update { if (it.error == message) it.copy(error = "") else it }
            }, COMMAND_ERROR_S, TimeUnit.SECONDS)
        }
    }

    private fun fail(message: String) {
        // Sustabdytos paslaugos (sena garso gija) klaidos nerodomos: jos uždengdavo veikiantį klausymą
        if (!running.get() || destroyed) return
        JarvisStatus.update { it.copy(error = message) }
    }

    private fun buildNotification(text: String): Notification {
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val stop = PendingIntent.getService(
            this, 1, Intent(this, JarvisService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE,
        )
        val listen = PendingIntent.getService(
            this, 2, Intent(this, JarvisService::class.java).setAction(ACTION_LISTEN_NOW), PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle("Jarvis")
            .setContentText(text)
            .setOngoing(true)
            .setSilent(true)
            .setContentIntent(open)
            .addAction(0, "Kalbėti", listen)
            .addAction(0, "Išjungti", stop)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build()
    }

    /**
     * Užduotis fone. Jei vykdyklė jau išjungta (paslauga sunaikinta, kol garso gija dar baigė darbą),
     * užduotis praleidžiama: anksčiau RejectedExecutionException sustabdydavo visą klausymą
     * („Klausymas sustojo: Task … rejected from … Terminated“).
     */
    private fun ExecutorService.post(block: () -> Unit) {
        try {
            execute(block)
        } catch (e: RejectedExecutionException) {
            Log.w(TAG, "background task skipped", e)
        }
    }

    companion object {
        private const val TAG = "Jarvis"
        private const val CHANNEL_ID = "jarvis_listening"
        private const val NOTIFICATION_ID = 1
        private const val HOME_SYNC_MS = 30 * 60_000L
        // Pertraukimas kalbant: „Hey Jarvis“ tikimybė bent tokia (net jei pažadinimo slenkstis žemesnis)
        private const val BARGE_MIN_SCORE = 0.6f
        private const val MAX_PENDING_PHRASES = 4
        private const val LAPTOP_CHECK_S = 20L
        private const val STOPPED_NOTIFICATION_ID = 7200
        private const val BUFFER_CHUNKS = 25 // 25 × 80 ms = 2 s
        private const val SILENCED_CHECK_CHUNKS = 12 // ~1 s
        private const val SPEED_CHECK_CHUNKS = 750 // ~1 min.
        private const val SLOW_MODEL_MS = 60
        private const val WATCH_MIC_S = 20L
        private const val MIC_STUCK_MS = 30_000L
        private const val RETRY_LISTEN_MAX_MS = 60_000L

        /** Po kiek laiko vėl bandyti klausytis po [failures] nesėkmių iš eilės: 1, 2, 4 … 60 s. */
        internal fun retryDelay(failures: Int) = minOf(1_000L shl failures.coerceIn(0, 6), RETRY_LISTEN_MAX_MS)

        private const val SLOW_LOG_EVERY_MS = 10 * 60_000L
        // Tiek laiko po pažadinimo laukiama komandos telefone, net jei Android atpažinimas pasiduoda anksčiau
        private const val PHONE_COMMAND_WAIT_MS = 4_000L
        private const val RECOGNIZER_RETRIES = 2
        private const val RECOGNIZER_RETRY_MS = 400L // antrą kartą – dvigubai ilgiau
        private const val COMMAND_ERROR_S = 15L
        private const val MIC_TAKEN_ERROR = "Mikrofoną naudoja kita programėlė. Jarvis vėl girdės, kai ji jį atlaisvins."
        private const val SILENT_MIC_ERROR = "Mikrofonas negauna garso. Atidarykite Jarvis programėlę – klausymas atsinaujins."

        /** Mikrofonas nutildytas (žr. MicWatch): atidarius programėlę klausymas paleidžiamas iš naujo. */
        @Volatile var micSilent = false
            private set
        // Dažnos frazės be kompiuterio: įgarsinamos Gemini iš anksto, kol kompiuteris dar pasiekiamas
        private val OFFLINE_PHRASES: List<String>
            get() = Thinking.ALL + listOf("Laikmatis baigėsi.", HomeRemote.AWAY,
                "Gyvas vertimas veikia, kai kompiuteris įjungtas.")
        private const val NOTES_SYNC_MS = 2 * 60_000L
        private const val PRESENCE_CHECK_S = 60L
        private const val PRESENCE_REPORT_MS = 5 * 60_000L
        private const val STATUS_REPORT_MS = 60_000L
        private const val OBD_EVERY_MS = 60_000L
        // Pokalbio tęsinio laukiama ~6 s (gabalas = 80 ms); gyvas vertimas baigiasi po 5 min. tylos
        private const val FOLLOW_UP_CHUNKS = 75
        private const val INTERPRET_IDLE_CHUNKS = 5 * 60 * 1000 / 80
        private val VERTIMAS = Regex("(vertimo_rezim|vertejo_rezim|gyvas_vertim|busi_vertejas|buk_mano_vertejas)")
        const val ACTION_START = "lt.jarvis.android.START"
        const val ACTION_STOP = "lt.jarvis.android.STOP"
        const val ACTION_LISTEN_NOW = "lt.jarvis.android.LISTEN_NOW"
        const val ACTION_RELOAD = "lt.jarvis.android.RELOAD"

        fun start(context: Context, action: String = ACTION_START) {
            ContextCompat.startForegroundService(context, Intent(context, JarvisService::class.java).setAction(action))
        }

        /** Nustatymai pakeisti: jei klausomasi, perkrauna klausymą (paslauga jau veikia priekiniame plane). */
        fun reload(context: Context) {
            if (JarvisStatus.state.value.phase == Phase.OFF) return
            runCatching { context.startService(Intent(context, JarvisService::class.java).setAction(ACTION_RELOAD)) }
        }

        private fun createChannel(context: Context) {
            val channel = NotificationChannel(CHANNEL_ID, "Jarvis klausosi", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Rodoma, kol Jarvis laukia pažadinimo žodžio"
                setShowBadge(false)
            }
            context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }

        /** Android sustabdė klausymą ir fone jo grąžinti neleidžia: palietus pranešimą jis vėl įjungiamas. */
        fun notifyStopped(context: Context) {
            createChannel(context)
            val open = PendingIntent.getActivity(
                context, 3,
                Intent(context, MainActivity::class.java).putExtra(MainActivity.EXTRA_AUTO_START, true)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE,
            )
            context.getSystemService(NotificationManager::class.java).notify(
                STOPPED_NOTIFICATION_ID,
                NotificationCompat.Builder(context, CHANNEL_ID)
                    .setSmallIcon(R.drawable.ic_notification)
                    .setContentTitle("Jarvis nebesiklauso")
                    .setContentText("Android sustabdė klausymą. Palieskite, kad vėl įjungtumėte")
                    .setContentIntent(open)
                    .setAutoCancel(true)
                    .build(),
            )
        }

        private val announcements = ConcurrentLinkedQueue<Message>()
        private val dueReminders = ConcurrentLinkedQueue<String>()

        /** Priminimas ar laikmatis suskambo (Reminders): pasakomas balsu, jei Jarvis klausosi. */
        fun remind(text: String) {
            if (JarvisStatus.state.value.phase == Phase.OFF) return
            if (dueReminders.size < MAX_ANNOUNCEMENTS) dueReminders.add(text)
        }

        /** Nauja žinutė perskaitoma, kai Jarvis laisvas (tik jei klausymas įjungtas). */
        fun announce(m: Message) {
            if (JarvisStatus.state.value.phase == Phase.OFF) return
            if (announcements.size < MAX_ANNOUNCEMENTS) announcements.add(m)
        }

        private const val MAX_ANNOUNCEMENTS = 3

        fun stop(context: Context) {
            runCatching { context.startService(Intent(context, JarvisService::class.java).setAction(ACTION_STOP)) }
        }
    }
}
