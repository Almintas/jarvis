# Jarvis Android programėlė

Telefonas fone klausosi **„Hey Jarvis“**. Išgirdęs pypteli, įrašo jūsų komandą iki nutylėsite ir siunčia ją Jarvis serveriui kompiuteryje. Atsakymą Jarvis pasako Leono balsu telefone, o kompiuterio ekrane (HUD) matosi, ką jis daro.

- „Hey Jarvis“ atpažįstamas **pačiame telefone**, be interneto ir nemokamai (openWakeWord modeliai). Kol pažadinimo žodis neišgirstas, garsas niekur nesiunčiamas.
- Kalbos atpažinimas (Whisper) ir balsas (Leonas) veikia jūsų kompiuterio Jarvis serveryje, per `POST /voice` ir `POST /speak`.
- Telefonas su kompiuteriu jungiasi per **Tailscale** (privatus užšifruotas tinklas). Serveris internete neatidaromas.

## 1. Kompiuteris: leisti telefonui pasiekti serverį

1. Įdiekite [Tailscale](https://tailscale.com/download) kompiuteryje ir telefone (Play parduotuvėje „Tailscale“), abiejuose prisijunkite ta pačia paskyra. Nemokama.
2. Paleiskite Jarvis serverį kaip įprastai (`python -m jarvis.server`). `JARVIS_HOST` palikite `127.0.0.1`.
3. Kompiuteryje, PowerShell lange:
   ```powershell
   tailscale serve --bg 8765
   ```
   Tailscale parodys adresą, pvz. `https://jusu-kompiuteris.tail1234.ts.net`. Jis veikia **tik jūsų Tailscale įrenginiams**, ne visam internetui. Jei pirmą kartą paprašys įjungti HTTPS, paspauskite jo pateiktą nuorodą ir patvirtinkite.

   Tai padaryti reikia vieną kartą: Tailscale tai prisimena ir po perkrovimo.

## 2. Telefonas: įdiegti programėlę

1. Telefone atidarykite **https://github.com/Almintas/jarvis/releases/tag/android-latest** ir paspauskite `jarvis.apk`.
2. Kai telefonas paklaus, leiskite naršyklei diegti nežinomas programas (*Nustatymai → Programos → Chrome / Samsung Internet → Diegti nežinomas programas*).
3. Jei Play Protect perspės, kad programa nežinoma, spauskite **Vis tiek įdiegti**. Taip yra todėl, kad ji ne iš Play parduotuvės.

Naujas versijas diegiate tuo pačiu būdu, ant senos, nustatymai išlieka.

## 3. Pirmas paleidimas

1. Atidarykite **Jarvis**.
2. Įveskite **serverio adresą** (`https://jusu-kompiuteris.tail1234.ts.net`) ir **slaptažodį** (`JARVIS_TOKEN` iš `.env`). Spauskite **Išsaugoti ir patikrinti ryšį**. Turi parašyti „✓ Serveris pasiekiamas“.
3. Spauskite **Įjungti klausymą** ir leiskite mikrofoną bei pranešimus.
4. Spauskite **Leisti veikti fone** ir patvirtinkite. Dar geriau Samsung telefone: *Nustatymai → Programos → Jarvis → Baterija → Neribojama*. Be to Samsung po kurio laiko programėlę „užmigdo“.
5. Pasakykite **„Hey Jarvis“** (angliškai), palaukite pyptelėjimo ir sakykite komandą, pvz. „paleisk Raid“.

Ekrano juosta po būsena rodo, kiek tikras Jarvis, kad išgirdo „Hey Jarvis“. Jei dažnai nesuveikia, sumažinkite jautrumo slenkstį (pvz. 0,4); jei suveikia be reikalo, padidinkite.

## Ką reikia žinoti

- **Žalias mikrofono taškas ir pranešimas** visada matosi, kol Jarvis klausosi. Android to reikalauja kiekvienai programai, kuri klausosi fone, to išjungti negalima.
- **Baterija.** Kas 80 ms telefone veikia trys maži modeliai ir mikrofonas lieka įjungtas. Tikslaus skaičiaus nežinau, tikėtina apie keli procentai per valandą; pažiūrėkite *Nustatymai → Baterija* po pirmos dienos. Kai nereikia, išjunkite: pranešime **Išjungti** arba greitųjų nustatymų mygtukas **Jarvis** (nuleiskite viršutinę juostą → pieštukas → pridėkite Jarvis).
- **Po telefono perkrovimo** atidarykite programėlę ir įjunkite klausymą patys: Android 14+ draudžia programoms pačioms įjungti mikrofoną paleidžiant telefoną.
- **Be Tailscale neveikia** už namų tinklo ribų: Tailscale telefone turi būti įjungtas.
- Kol skambinate ar kita programa naudoja mikrofoną, Jarvis negirdi.
- Mygtukas **Kalbėti dabar** arba pranešimo mygtukas **Kalbėti** leidžia duoti komandą be „Hey Jarvis“.
- Pirma komanda po serverio paleidimo gali užtrukti iki kelių minučių: serveris krauna Whisper modelį.

## Kūrėjams

```
app/src/main/java/lt/jarvis/android/
  WakeWordDetector.kt   openWakeWord srautinis atpažinimas (mel → embedding → hey_jarvis)
  JarvisService.kt      fono paslauga: mikrofonas, pažadinimas, komanda, atsakymas
  CommandRecorder.kt    komandos įrašymas iki tylos, WAV
  JarvisApi.kt          /voice, /speak, /state, /health su Bearer slaptažodžiu
  MainActivity.kt       ekranas ir nustatymai
  JarvisTileService.kt  greitųjų nustatymų mygtukas
```

APK surenka GitHub Actions (`.github/workflows/android.yml`): kiekvienam PR jis prisegamas kaip artefaktas, o po sujungimo į `main` paskelbiamas leidime `android-latest`. Vietoje: Android Studio arba `./gradlew assembleRelease` (`android/` aplanke, reikia Android SDK ir JDK 17). Modeliai atsisiunčiami surinkimo metu ir patikrinami pagal SHA-256.

`WakeWordDetector` rezultatai sutikrinti su originaliu `openwakeword` Python paketu: tikimybės sutampa.

Modelių licencijos: openWakeWord kodas ir bendri modeliai – Apache 2.0, `hey_jarvis` – CC BY-NC-SA 4.0 (tinka asmeniniam naudojimui).
