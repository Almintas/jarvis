# Jarvis Android programėlė

Telefonas fone klausosi žodžio **„Jarvis“**, kaip ir kompiuteris: galima sakyti vienu ypu „Jarvis, paleisk Raid“ arba „Jarvis“, palaukti pyptelėjimo ir sakyti komandą. Atsakymą Jarvis pasako Leono balsu telefone. Pagrindinis ekranas – tas pats HUD kaip kompiuteryje (žiedai su būsenomis „pasiruošęs / klausausi / galvoju / kalbu“), nustatymai – po ⚙ mygtuku.

- **Režimas „Jarvis“ (numatytas).** Telefonas pagal garsumą išskiria frazes ir siunčia jas kompiuteriui (`POST /hear`), o kompiuterio Whisper nusprendžia, ar frazė prasideda „Jarvis“. Tyla ir triukšmas niekur nesiunčiami, bet kalba šalia telefono (ir televizorius) keliauja į jūsų kompiuterį per Tailscale. Kompiuteris turi būti įjungtas.
- **Režimas „Hey Jarvis“** (nustatymuose). Atpažįstama **pačiame telefone**, be interneto ir nemokamai (openWakeWord modeliai). Kol pažadinimo žodis neišgirstas, garsas niekur nesiunčiamas.
- Jei „Jarvis, …“ išgirsta ir telefonas, ir kompiuteris, komanda įvykdoma **vieną kartą**: serveris atpažįsta tą pačią komandą iš kito įrenginio per 8 s ir antrą kartą jos nevykdo, o antras įrenginys patyli.
- Kalbos atpažinimas (Whisper) ir balsas (Leonas) veikia jūsų kompiuterio Jarvis serveryje, per `POST /voice` ir `POST /speak`.
- Telefonas su kompiuteriu jungiasi per **Tailscale** (privatus užšifruotas tinklas). Serveris internete neatidaromas.

**Natūralus pokalbis** (plačiau – [pagrindiniame README](../README.md#natūralus-pokalbis)):

- Atsakęs Jarvis dar ~6 s klausosi, todėl galima tęsti nesakant „Jarvis“ („o poryt?“). „Ačiū“ ar „viskas“ pokalbį baigia. Išjungti: ⚙ → **Pokalbis be pažadinimo**.
- Jei kompiuteryje įrašytas jūsų balsas (`python -m jarvis.voice --enroll`), telefonas nereaguoja į televizorių ir kitus žmones (balsą tikrina kompiuteris).
- „Kaip angliškai labas rytas“ – vertimas tos kalbos balsu (veikia ir be kompiuterio). „Vertimo režimas“ – gyvas pokalbio vertimas (kai kompiuteris įjungtas), „baik vertimą“ – pabaiga.

## Be kompiuterio (telefono režimas)

Kai kompiuteris išjungtas ar nepasiekiamas, Jarvis **automatiškai** persijungia į telefono režimą:

- pažadinimas – **„Hey Jarvis“**, atpažįsta pats telefonas (žodį „Jarvis“ be „Hey“ atpažįsta tik kompiuteris);
- komandą atpažįsta **Android** (Google kalbos atpažinimas, lietuviškai, reikia interneto);
- atsako **pats telefonas**: paprastas komandas be jokio rakto, kitus klausimus – nemokamas **Gemini** (arba mokamas Claude, jei įvestas jo raktas);
- atsakymą pasako **telefono balsas** (Android „Teksto į kalbą“). Jei lietuviškai neskamba, telefone: *Nustatymai → Bendrasis valdymas → Teksto į kalbą → Google → įdiekite lietuvių balsą*.

**Siurblys ir LG televizorius** veikia ir be kompiuterio, kai telefonas prisijungęs prie namų Wi-Fi: „įjunk siurblį“, „siurbly, grįžk į bazę“, „išjunk televizorių“, „televizorius garsiau“ ir kt. Jų nustatymus (IP, tokeną, televizoriaus raktą) telefonas pats pasiima iš kompiuterio, kol šis įjungtas (kas 30 min.), todėl telefone nieko įvesti nereikia. Užtenka, kad kompiuteris su šiais nustatymais būtų bent kartą įjungtas.

Kiti kompiuterio veiksmai (Raid, Chrome, garsas, langai) šiame režime negalimi; Jarvis tai pasako. Kas 30 s telefonas patikrina kompiuterį ir, kai šis vėl pasiekiamas, grįžta prie įprasto režimo su Leono balsu.

Ką telefonas moka be kompiuterio:

| | Be rakto | Nemokamas Gemini raktas | Anthropic raktas (mokamas) |
|---|---|---|---|
| Laikas, data | ✓ | ✓ | ✓ |
| Orai (Open-Meteo) | ✓ jūsų miestas | ✓ bet kuris miestas | ✓ per paiešką |
| Laikmačiai ir priminimai („priminti po 20 min ...“) | ✓ | ✓ | ✓ |
| Bet kokie klausimai ir pokalbis | – | ✓ | ✓ |
| Naujienos, kainos, rezultatai (paieška internete) | – | ✓ Google paieška | ✓ |
| Priminimai konkrečiu laiku, kalendorius, muzika, navigacija, baterija, atmintis | ✓ | ✓ + laisva kalba | ✓ + laisva kalba |

**Nemokamas Gemini raktas:** [aistudio.google.com](https://aistudio.google.com) → prisijunkite Google paskyra → **Get API key** → **Create API key**. Kortelės nereikia. Įklijuokite nustatymuose ir spauskite **Išsaugoti ir patikrinti Gemini**. Nemokamame plane Google užklausas naudoja savo produktams tobulinti, o užklausų per dieną skaičius ribotas (asmeniniam naudojimui užtenka).

Laikmačius ir priminimus skaičiuoja Android (AlarmManager): jie suskamba pranešimu net išjungus klausymą ar perkrovus telefoną, o kai Jarvis klausosi, jis priminimą ir pasako balsu. Kad suskambėtų minutės tikslumu, nustatymuose paspauskite **Leisti tikslius priminimus ir laikmačius** (Android „Signalai ir priminimai“).

Su Gemini ar Claude raktu AI pats naudoja telefono veiksmus kaip įrankius, todėl supranta ir laisvą kalbą: „ar turiu ką nors rytoj po pietų?“, „primink kitą pirmadienį pasiimti siuntinį“, „įdėk į pirkinių sąrašą kiaušinių ir sviesto“, „paleisk ką nors raminančio per Spotify“. Gemini taip pat ieško Google (naujienos, kainos, rungtynių rezultatai) – nemokamai.

### Daugiau sugebėjimų be kompiuterio

| Pasakykite | Ką daro |
|---|---|
| „primink 18:30 paskambinti mamai“, „primink rytoj nupirkti pieno“, „primink penktadienį 8 ryto ...“ | priminimas konkrečiu laiku (be valandos – 9:00, „vakare“ – 19:00) |
| „kokie mano priminimai“, „atšauk laikmatį“, „atšauk visus priminimus“ | priminimų sąrašas ir atšaukimas |
| „kas šiandien kalendoriuje“, „kokie susitikimai rytoj“, „kas šią savaitę“, „kada kitas susitikimas“ | telefono kalendorius (Google, Samsung) |
| „labas rytas“ | data, orai, šiandienos kalendorius ir priminimai |
| „paleisk Believer per Spotify“, „YouTube lofi“, „paleisk dainą Queen“ | Spotify ar YouTube Music paleidžia patys, YouTube parodo paiešką |
| „pauzė“, „tęsk“, „kita daina“, „ankstesnė daina“ | muzika telefone (kaip ausinių mygtukai) |
| „nuvesk į Akropolį“, „kaip nuvažiuoti iki Kauno“ | Google Maps navigacija (veikia ir kai kompiuteris įjungtas) |
| „kiek baterijos“ | telefono baterija |
| „ištirk Claude programėlėje, kokį elektromobilį pirkti“, „paklausk Claude …“ | ilgam tyrimui atidaro Claude programėlę su įrašytu klausimu (jūsų Claude prenumerata, su Research ir šaltiniais); be programėlės – claude.ai naršyklėje. Klausimas dar nukopijuojamas. Veikia ir kai kompiuteris įjungtas |
| „prisimink, kad mėgstu Imagine Dragons“, „ką apie mane žinai“, „pamiršk ...“ | atmintis: telefonas žino, ką įsiminė kompiuteris, o telefone įsiminta nusiunčiama kompiuteriui |

Kai kompiuteris įjungtas, priminimus, kalendorių, muziką ir atmintį tvarko jis; telefone jie vykdomi pasakius „telefone“ („kiek telefono baterijos“, „paleisk telefone Spotify Queen“). Accessibility leidimo nereikia: muzika valdoma medijos mygtukais, programos atidaromos įprastai.

### Jarvis debesyje

Jei paleistas Jarvio serveris debesyje ([README „Serveris debesyje“](../README.md#serveris-debesyje-veikia-išjungus-kompiuterį)), nustatymuose įrašykite jo adresą laukelyje **Jarvis debesyje**. Kai kompiuteris išjungtas, į klausimus atsako debesis (Claude su ta pačia atmintimi), užrašai ir atmintis sinchronizuojami su juo, o jo priminimai ateina kaip pranešimai. Pažadinimas tada „Hey Jarvis“ telefone, kalbą atpažįsta telefonas. Siurblys, televizorius ir telefono komandos veikia kaip ir be kompiuterio. Debesiui neatsakius atsako pats telefonas (Gemini ar Claude raktas).

## Telefono valdymas balsu

Veikia ir kai kompiuteris įjungtas, ir be jo, nemokamai (be jokio AI rakto): komandas atpažįsta pats telefonas.

| Pasakykite | Ką daro |
|---|---|
| „paskambink mamai“, „skambink Jonui Petraičiui“, „surink 861234567“ | paklausia „Skambinti: Mama?“, po „taip“ skambina |
| „parašyk mamai, kad vėluosiu“, „nusiųsk žinutę Jonui: būsiu po 10 min“ | paklausia, po „taip“ siunčia SMS |
| „perskaityk žinutes“, „kas man rašė?“ | perskaito naujas Messenger, Discord, WhatsApp, SMS ir kt. žinutes |
| „atsakyk jam, kad būsiu po valandos“ | atsako į paskutinę perskaitytą žinutę (per pranešimo „Atsakyti“), paklausęs |
| „įjunk / išjunk žibintuvėlį“ | žibintuvėlis |
| „pažadink septintą“, „žadintuvas 6:30“, „pažadink pusę aštuonių“ | žadintuvas laikrodžio programoje |
| „atidaryk telefone Spotify“, „garsiau telefone“, „garsą 40 procentų“ | programos ir garsumas |

Kontaktų vardai atpažįstami ir naudininku („tėčiui“ → Tėtis, „Kęstučiui“ → Kęstutis). Į klausimą „Skambinti?“ atsakykite iš karto, be „Jarvis“: „taip“ arba „ne“.

Kai kompiuteris įjungtas, „atidaryk“, „paleisk“ ir garsumas be žodžio „telefone“ valdo kompiuterį (pvz. „paleisk Raid“), o skambučiai, SMS, žinutės, žibintuvėlis ir žadintuvas visada vykdomi telefone.

Naujas žinutes Jarvis gali perskaityti ir pats, vos jos ateina (nustatymuose „Naujas žinutes perskaityti balsu iš karto“).

**Kompiuterio pranešimai.** Kai siurblys baigia valyti, ateina naujas laiškas, baigiasi siuntimas ar ilgas darbas kompiuteryje, telefonas parodo pranešimą (kas 15 s klausia kompiuterio per Tailscale). Išjungiama nustatymuose „Rodyti kompiuterio pranešimus“.

**Siurblys ir televizorius iš bet kur.** Pagrindiniame ekrane yra mygtukai **Siurbti**, **Siurblys į bazę**, **TV įjungti** ir **TV išjungti**. Jie, kaip ir balso komandos, veikia ir ne namie: komandą įvykdo kompiuteris per Tailscale. Jei kompiuteris išjungtas, namie telefonas valdo pats, o ne namie pasako, kad be kompiuterio negali.

**Automatizacijos („kai išeinu iš namų, įjunk siurblį“).** Kol Jarvis klausosi, telefonas kas minutę tikrina, ar yra namų Wi-Fi tinkle (ar jame atsiliepia siurblys ar televizorius), ir praneša tai kompiuteriui. Vietos leidimo nereikia. Išjungti: nustatymuose „Pranešti kompiuteriui, kai išeinu iš namų ir grįžtu“. Jarvio klausimams („Gal įjungti nakties režimą?“) pranešime yra mygtukai **Taip** ir **Ne**. Plačiau – [pagrindiniame README](../README.md#automatizacijos).

**Valdymo skydelis.** Ženkliukas su keturiais kvadratėliais pagrindinio ekrano viršuje atidaro visą namų valdymą vienoje vietoje: siurblys (siurbti, pauzė, į bazę, būsena ir baterija), televizorius (įjungti, išjungti, garsiau, tyliau, nutildyti), kompiuterio būklė (apkrova, temperatūra, diskai, atnaujinimai) ir apsauga, visos automatizacijos su jungikliais ir mygtuku ▶ „paleisti dabar“, priminimai su ✕ atšaukti ir užrašų santrauka. Skydelis atsinaujina kas 20 s. Per kompiuterį (namie ar per Tailscale) veikia viskas. Kai kompiuteris išjungtas, o telefonas namų Wi-Fi, siurblys ir televizorius valdomi tiesiogiai, o kita rodoma iš paskutinės žinomos būsenos. Pagrindinis ekranas lieka tas pats HUD.

**Užrašai ir sąrašai.** Sąrašo ženkliukas pagrindinio ekrano viršuje atidaro tuos pačius užrašus ir pirkinių sąrašą kaip kompiuteryje. Palieskite dalyką, kad išbrauktumėte, ilgai palaikykite, kad ištrintumėte. Be ryšio sąrašas matomas, o pakeitimai nusiunčiami vėliau.

**Leidimai** (Nustatymai → „Telefono valdymas“):
1. **Leisti skambinti, matyti kontaktus ir kalendorių**.
2. **Leisti skaityti žinutes**: sąraše įjunkite „Jarvis žinutės“.
3. **Leisti atidaryti programas ir žadintuvą** („Rodyti virš kitų programų“). Be šio leidimo Jarvis parodo pranešimą, kurį palietus programa atsidaro.

Android 13+ ne iš Play parduotuvės įdiegtoms programoms 2 ir 3 leidimus gali rodyti kaip „Ribojamas nustatymas“. Tada: Nustatymai → Programos → Jarvis → ⋮ (viršuje dešinėje) → **Leisti ribojamus nustatymus**, ir bandykite dar kartą.

## Mašinoje (Android Auto)

Jarvis veikia ir mašinoje su Android Auto (pvz. Audi A6 2016 su MMI ir „Audi smartphone interface“):

- **Kompiuteris mato mašiną.** Kai telefonas prijungiamas prie mašinos, Jarvis programėlė tai pamato pati (mašinos ekrane Jarvio atidaryti nereikia) ir praneša kompiuteriui. Kompiuterio HUD atsiranda skydelis „Mašina“: važiuoja ar pastatyta, kuras, rida, kelionė ir vieta žemėlapyje, o kompiuteriui galima sakyti „kur mano mašina?“, „kur pastačiau mašiną?“, „kiek kuro?“, „kokia mano mašina?“.
- **Kur pastatyta.** Atsijungus nuo mašinos telefonas užfiksuoja savo vietą, o kompiuteris atsako su nuoroda į Google Maps. Tam nustatymuose paspauskite **Leisti vietą (kur pastatyta mašina)** ir pasirinkite „Kai naudojama programa“. Vieta imama tik atsijungimo momentu ir važiuojant kas minutę, siunčiama tik į jūsų kompiuterį.
- **Kuras ir rida.** Jarvis mašinos ekrane paprašo leidimo skaityti kurą ir ridą ir rodo juos, jei mašina juos per Android Auto teikia. Daug senesnių mašinų (ir 2016 m. MMI greičiausiai) jų neteikia: tada matysite tik modelį, važiavimą ir vietą.
- **Jarvis mašinos ekrane.** Mašinos ekrane yra Jarvio programėlė: būsena („klausausi“, „galvoju“), ką išgirdo, ką atsakė, mašinos duomenys ir didelis mygtukas **Kalbėti**. Balsas eina pro mašinos kolonėles, o „Jarvis“ girdimas kaip ir visada – telefono mikrofonu. Jei Jarvis telefone išjungtas, pirmiausia įjunkite jį telefone (Android neleidžia įjungti mikrofono iš fono).

### OBDeleven: daugiau mašinos duomenų

Jei turite OBDeleven adapterį (Gen2 ar Pro 3), Jarvis per Bluetooth skaito variklio bloką: kurą, ridą, variklio temperatūrą, akumuliatoriaus įtampą, lauko temperatūrą ir variklio klaidų skaičių. Tai tik skaitymas (standartinės OBD-II užklausos), nieko mašinoje nekeičia ir OBDeleven paskyros ar kreditų nereikia.

1. Įkiškite OBDeleven į OBD lizdą ir užveskite variklį.
2. **Uždarykite OBDeleven programėlę** (adapteris vienu metu kalba tik su viena programėle).
3. Jarvio nustatymuose paspauskite **Rasti OBDeleven ir patikrinti** ir leiskite Bluetooth („Netoliese esantys įrenginiai“). Po kelių sekundžių pamatysite nuskaitytas reikšmes.

Toliau Jarvis skaito adapterį pats, kas minutę, kai telefonas prijungtas prie mašinos per Android Auto, ir siunčia reikšmes kompiuteriui: HUD skydelyje atsiranda „Variklis“, „Akumuliat.“, „Lauke“ ir klaidų eilutė, o kompiuteriui galima sakyti „ar yra klaidų mašinoje?“, „kokia akumuliatoriaus įtampa?“.

### Kaip įjungti Jarvį mašinos ekrane

Jarvis įdiegtas ne iš Play parduotuvės, todėl Android Auto jį rodo tik įjungus kūrėjo režimą (vieną kartą):

1. Telefone: **Nustatymai → Prijungti įrenginiai → Android Auto** (Samsung: *Nustatymai → Prijungti įrenginiai → Android Auto*).
2. Apačioje 10 kartų paspauskite **Versija**, kol atsiras „Kūrėjo nustatymai įjungti“.
3. Viršuje dešinėje **⋮ → Kūrėjo nustatymai** ir pažymėkite **Nežinomi šaltiniai** (*Unknown sources*).
4. Grįžkite į Android Auto nustatymus → **Programų paleidimo priemonė** (*Customise launcher*) ir pažymėkite **Jarvis**.
5. Prijunkite telefoną prie mašinos: Jarvio piktograma atsiras mašinos ekrane.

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

**Atnaujinimai patys.** Programėlė kas 6 valandas (ir kaskart ją atidarius, ne dažniau) pažiūri, ar `android-latest` yra naujesnė versija, ir pati ją atsisiunčia bei įdiegia; nustatymai išlieka. Pirmą kartą Android paprašys dviejų dalykų: pranešime „Yra nauja Jarvis versija“ leisti Jarvis diegti programas, o tada pranešime „Jarvis atnaujinimas paruoštas“ paspausti **Įdiegti**. Vėliau (Android 12+) atnaujinimai įdiegiami be klausimų. Rankiniu būdu galima ir toliau: tuo pačiu būdu, ant senos versijos.

## 3. Pirmas paleidimas

1. Atidarykite **Jarvis**.
2. Įveskite **serverio adresą** (`https://jusu-kompiuteris.tail1234.ts.net`) ir **slaptažodį** (`JARVIS_TOKEN` iš `.env`). Spauskite **Išsaugoti ir patikrinti ryšį**. Turi parašyti „✓ Serveris pasiekiamas“.
3. Spauskite **Įjungti klausymą** ir leiskite mikrofoną bei pranešimus.
4. Spauskite **Leisti veikti fone** ir patvirtinkite. Dar geriau Samsung telefone: *Nustatymai → Programos → Jarvis → Baterija → Neribojama*. Be to Samsung po kurio laiko programėlę „užmigdo“.
5. Pasakykite **„Jarvis, paleisk Raid“**. Arba „Jarvis“, palaukite pyptelėjimo ir sakykite komandą.

Režime „Hey Jarvis“ nustatymuose matosi juosta, kiek Jarvis tikras, kad išgirdo „Hey Jarvis“. Jei dažnai nesuveikia, sumažinkite jautrumo slenkstį (pvz. 0,4); jei suveikia be reikalo, padidinkite.

Modelis išmokytas angliškai, todėl lietuviškai ištartą vardą kartais girdi silpnai. Tada nustatymuose spauskite **Įrašyti mano „Hey Jarvis“**: 4 kartus pasakykite vardą ir vieną sakinį. Telefone lieka tik garso požymiai, pats įrašas neišsaugomas ir niekur nesiunčiamas. Pavyzdžiai naudojami, kai klausosi pats telefonas (režimas „Hey Jarvis“ arba išjungtas kompiuteris).

## Ką reikia žinoti

- **Žalias mikrofono taškas ir pranešimas** visada matosi, kol Jarvis klausosi. Android to reikalauja kiekvienai programai, kuri klausosi fone, to išjungti negalima.
- **Baterija.** Mikrofonas lieka įjungtas. Režime „Jarvis“ telefonas tik matuoja garsumą, o kiekvieną išgirstą frazę išsiunčia kompiuteriui (keli šimtai KB), tad triukšmingoje vietoje ar prie televizoriaus siunčiama daugiau. Režime „Hey Jarvis“ kas 80 ms veikia trys maži modeliai, bet niekas nesiunčiama. Tikslių skaičių nežinau; pažiūrėkite *Nustatymai → Baterija* po pirmos dienos. Jei kompiuteris nepasiekiamas, telefonas 15 s nieko nesiunčia ir bando vėl. Kai nereikia, išjunkite: pranešime **Išjungti** arba greitųjų nustatymų mygtukas **Jarvis** (nuleiskite viršutinę juostą → pieštukas → pridėkite Jarvis).
- **Po telefono perkrovimo ar programėlės atnaujinimo** pasirodo pranešimas „Jarvis nebesiklauso“: palieskite jį arba tiesiog atidarykite programėlę, ir klausymas grįš pats. Iš fono mikrofono įjungti Android 14+ neleidžia. Žurnale „Paskutiniai pažadinimai“ parašoma, nuo kada Jarvis nesiklausė ir kodėl.
- **Be Tailscale neveikia** už namų tinklo ribų: Tailscale telefone turi būti įjungtas.
- Kol skambinate ar kita programa naudoja mikrofoną, Jarvis negirdi.
- Mygtukas **Kalbėti dabar**, HUD vidurio palietimas arba pranešimo mygtukas **Kalbėti** leidžia duoti komandą be pažadinimo žodžio.
- Trumpi atsakymai (pvz. „Paleidžiu Raid.“) po pirmo karto įrašomi telefone ir pasakomi iškart, nelaukiant kompiuterio balso.
- Pirma komanda po serverio paleidimo gali užtrukti iki kelių minučių: serveris krauna Whisper modelį.

## Kūrėjams

```
app/src/main/java/lt/jarvis/android/
  PhraseSegmenter.kt    režimas „Jarvis“: frazių išskyrimas pagal garsumą (siunčiama į /hear)
  WakeWordDetector.kt   režimas „Hey Jarvis“: openWakeWord srautinis atpažinimas (mel → embedding → hey_jarvis)
  WakeVoice.kt          savininko „Hey Jarvis“ pavyzdžiai: panašumas pagal garso požymius (įrašo WakeEnroller, WakeEnrollment)
  JarvisService.kt      fono paslauga: mikrofonas, pažadinimas, komanda, atsakymas
  CommandRecorder.kt    komandos įrašymas iki tylos, WAV
  JarvisApi.kt          /hear, /command, /voice, /speak, /state, /health su Bearer slaptažodžiu
  PhoneBrain.kt         telefono režimas: komandos be rakto -> Claude (jei raktas) -> Gemini (jei raktas)
  HomeCommands.kt       siurblio ir televizoriaus komandų atpažinimas (be AI)
  HomeDevices.kt        siurblys (Miio.kt, UDP) ir LG televizorius (webOS WebSocket, NetCast, Wake-on-LAN) be kompiuterio
  HomePresence.kt       ar telefonas namie (namų Wi-Fi + atsiliepia siurblys ar TV), praneša /presence
  DashboardActivity.kt  valdymo skydelis (GET /panel; be kompiuterio – tiesiogiai namų Wi-Fi)
  PanelFormat.kt        skydelio tekstai (laikai, diskai, ryšio būsena)
  HomeRemote.kt         siurblio ir TV mygtukai: per kompiuterį (/home/...) arba tiesiogiai namie
  OfferReceiver.kt      „Taip“ / „Ne“ automatizacijos pranešime (/automations/offers/...)
  PhoneTools.kt         telefono režimas be rakto: laikas, orai (Open-Meteo), laikmačiai ir priminimai
  GeminiBrain.kt        telefono režimas: nemokamas Gemini API su įrankiais (orai, laikmatis)
  PhoneCommands.kt      telefono valdymo komandų atpažinimas (grynas Kotlin, testai src/test)
  PhoneControl.kt       skambučiai, SMS, programos, žibintuvėlis, žadintuvas, garsumas, patvirtinimas
  MessageNotifications.kt  Messenger/Discord/SMS pranešimų skaitymas ir atsakymas (NotificationListenerService)
  PhoneRecognizer.kt    telefono režimas: Android SpeechRecognizer (lt-LT)
  PhoneSpeech.kt        telefono režimas: Android TextToSpeech
  MainActivity.kt       HUD ekranas (jarvis/static/hud.html, įdedamas surinkimo metu)
  SettingsActivity.kt   nustatymai
  JarvisTileService.kt  greitųjų nustatymų mygtukas
```

APK surenka GitHub Actions (`.github/workflows/android.yml`): kiekvienam PR jis prisegamas kaip artefaktas, o po sujungimo į `main` paskelbiamas leidime `android-latest`. Vietoje: Android Studio arba `./gradlew assembleRelease` (`android/` aplanke, reikia Android SDK ir JDK 17). Modeliai atsisiunčiami surinkimo metu ir patikrinami pagal SHA-256.

Komandų atpažinimo testai: `./gradlew testReleaseUnitTest` (paleidžia ir CI).

`WakeWordDetector` rezultatai sutikrinti su originaliu `openwakeword` Python paketu: tikimybės sutampa.

Modelių licencijos: openWakeWord kodas ir bendri modeliai – Apache 2.0, `hey_jarvis` – CC BY-NC-SA 4.0 (tinka asmeniniam naudojimui).
