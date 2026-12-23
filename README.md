# Jarvis

Asmeninis balso asistentas, kurio „smegenys“ yra Claude. Veikia Windows nešiojamajame kompiuteryje, vėliau bus valdomas ir iš Samsung S25 telefono.

Šiuo metu atlikti **1–3 etapai**: FastAPI serveris su slaptažodžiu ir veiksmų žurnalu, įrankis `launch_app`, kuriuo Claude (per tikrą tool use) paleidžia programas iš leidžiamų programų sąrašo, pvz., Raid: Shadow Legends, ir **balsas**: sakote „Hey Jarvis“, komandą lietuviškai, o Jarvis atsako balsu.

## Kaip Jarvis supranta komandas

1. **Žinomos komandos be AI.** „paleisk Raid“, „Jarvis, įjunk raidą“, „atidaryk Raid“, „uždaryk Raid“, „išjunk raidą“ atpažįstamos pagal žodžius (`jarvis/router.py`) ir vykdomos iškart: nemokamai, be interneto. Atpažįstama tik forma „veiksmažodis + programa“, žodžiai imami iš `aliases` lauko `config/apps.json`.
2. **Visa kita – Claude.** Jarvis atsako į bet kokius klausimus (žinios, skaičiavimai, patarimai, pokalbis) trumpai, lietuviškai, be Markdown, nes atsakymas skaitomas balsu. Jis žino dabartinę datą ir laiką, o `pro` režime gali ieškoti internete (orai, naujienos). Kaip jungtis, nustato `JARVIS_BRAIN` `.env` faile:
   - `pro` (numatyta) – per jūsų Claude Pro/Max planą su [Claude Agent SDK](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan). API kreditų nereikia, naudojami plano limitai. Reikia įdiegto Claude Code ir prisijungimo (`claude` → `/login`). Claude Code įrankiai (Bash, failai) išjungti: Claude mato tik `launch_app`.
   - `api` – per Anthropic API su `ANTHROPIC_API_KEY` (mokama pagal sunaudojimą).

## Ką Jarvis moka kompiuteryje

| Sritis | Pavyzdžiai (veikia be AI) | Įrankis |
|---|---|---|
| Programos | „paleisk Raid“, „uždaryk Chrome“, „paleisk Spotify“, „uždaryk Discord“ | `launch_app`, `close_app` (`config/apps.json`) |
| YouTube | „paleisk YouTube Believer“, „paleisk dainą Believer“, „YouTube lofi“, „ieškok YouTube kačių“ | `youtube_play`, `web_search` |
| Svetainės ir paieška | „atidaryk Delfi“, „eik į 15min“, „Google orai Vilniuje“ | `open_website`, `web_search` (`config/sites.json`) |
| Chrome kortelės | „nauja kortelė“, „uždaryk kortelę“, „kita kortelė“, „kortelė 3“, „atgal“, „perkrauk“, „per visą ekraną“, „atkurk kortelę“ | `chrome_control` |
| Muzika ir garsas | „pauzė“, „tęsk“, „kita daina“, „garsiau“, „tyliau“, „nutildyk“, „garsas 30“ | `media_control` |
| Langai | „parodyk darbalaukį“, „perjunk į Discord“; per Claude: „uždaryk Notepad“ | `window_control`, `list_windows` |
| Langų išdėstymas | „perkelk Chrome į kairį ekraną“, „Word į dešinę pusę“, „padalink ekraną pusiau“, „padalink ekraną tarp Chrome ir Word“ | `window_layout` |
| Atšaukimas | „Jarvis, atšauk“, „grąžink kaip buvo“: uždaro ką tik atidarytą programą, grąžina garsą, langus, kortelę, įrašytą tekstą (Ctrl+Z), atšaukia išjungimą; kartojant – vis ankstesnis veiksmas | `undo_last` |
| Terminalai | „uždaryk terminalus“ | `close_terminals` |
| Spotify | „paleisk Believer per Spotify“, „Spotify Imagine Dragons“ (pauzė, kita daina – kaip ir muzikai) | `spotify_search` |
| Discord | „išjunk mikrofoną“ / „įjunk mikrofoną“, „nutildyk Discord“ | `discord_control` |
| Kompiuteris | „padaryk ekrano nuotrauką“, „užrakink kompiuterį“, „užmigdyk kompiuterį“, „išjunk kompiuterį“ → „taip“, „perkrauk kompiuterį“, „atšauk išjungimą“ | `screenshot`, `power_control`, `notifications` |
| Žaidimų režimas | „žaidimų režimas“, „baik žaidimų režimą“ | `game_mode` (`config/game_mode.json`) |
| Bet kuri programa | „atidaryk Word“, „paleisk skaičiuotuvą“, „atidaryk nustatymus“, „uždaryk Notepad“ | `open_program`, `close_program`, `list_programs` |
| Pelė ir klaviatūra | per Claude: „Word'e pakeisk šriftą į Arial“, „Paint'e nupiešk apskritimą“, „įjunk Bluetooth“ | `computer` |
| Failai | per Claude: „sukurk aplanką Projektai darbalaukyje“, „perkelk ataskaitą į Dokumentus“, „kas Atsisiuntimuose?“, „ištrink seną failą“ → „taip“ | `manage_files` |
| Nustatymai | per Claude: „ryškumas 50“, „šviesiau“, „įjunk tamsią temą“, „atidaryk Bluetooth nustatymus“ | `windows_settings` |

Kaip tai veikia ir kodėl saugu:

- **Chrome** valdomas jūsų įprastame Chrome lange (su visais prisijungimais): adresai atidaromi `chrome.exe <adresas>`, kortelės ir YouTube – Chrome klavišų kombinacijomis. Jokio nuotolinio derinimo prievado, todėl kitos programos per Jarvį naršyklės valdyti negali. Atidaromi tik `http`/`https` adresai.
- **YouTube**: Jarvis suranda pirmą vaizdo įrašą YouTube paieškoje ir jį atidaro. Jei jau atidaryta YouTube kortelė, naujas video atidaromas joje (kad negrotų du vienu metu).
- **Muzika ir garsas** – Windows medijos klavišai: veikia su YouTube, Spotify ir kt., net jei langas nesufokusuotas.
- **Terminalai**: uždaromi tik tušti terminalai (cmd, PowerShell, Windows Terminal kortelės). Jei terminale kažkas veikia (pvz. serveris), Jarvis pasako, ką paliko, ir uždaro jį tik jums patvirtinus. Jarvio paties langai („JARVIS ... neuzdaryti“), VS Code ir Claude terminalai bei sistemos procesai niekada neliečiami.
- **Langai** uždaromi gražiai (kaip paspaudus X), tad programa pati paklaus dėl neišsaugotų duomenų.
- **Spotify** paieška atidaroma Spotify programoje (`spotify:search:...`); dainą iš rezultatų paspaudžiate patys arba sakote „pauzė“ / „tęsk“.
- **Discord** mikrofonas ir garsas perjungiami Discord numatytaisiais klavišais (Ctrl+Shift+M, Ctrl+Shift+D): Jarvis trumpam perjungia į Discord langą ir grįžta į ankstesnį (pvz. žaidimą). Jei Discord nustatymuose klavišus pakeitėte, šios komandos neveiks.
- **Išjungimas ir perkrovimas**: Jarvis pirmiausia paklausia „Ar tikrai?“, ir tik jums per 30 s atsakius „taip“ kompiuteris išsijungia po dar 30 s. „Atšauk išjungimą“ viską sustabdo.
- **Ekrano nuotrauka** – Windows Win+PrintScreen: failas išsaugomas aplanke Paveikslėliai\Ekrano nuotraukos.
- **Žaidimų režimas** uždaro `config/game_mode.json` nurodytas programas (tik iš `apps.json`) ir tuščius terminalus, nutildo Windows pranešimus ir paleidžia Raid. „Baik žaidimų režimą“ pranešimus vėl įjungia.
- **Bet kuri programa**: Jarvis ieško tarp to, ką matote Start meniu (nuorodos ir Microsoft Store programos), ir paleidžia rastą nuorodą – kaip spustelėjus ją. Išdiegimo nuorodos praleidžiamos. Uždaroma gražiai; priverstinai (užstrigus) – tik jums atsakius „taip“.
- **Pelė ir klaviatūra** (`computer`): Claude pasižiūri į pagrindinį ekraną, spaudžia, rašo ir po kiekvieno žingsnio patikrina rezultatą, todėl gali atlikti kelių žingsnių užduotis (iki 30 žingsnių). Į terminalus, registro redaktorių ir Start meniu paiešką Jarvis nerašo, Win+R ir Win+X nespaudžia, komandų (`powershell ...`, `cmd ...`) niekur neįveda. Prieš siųsdamas žinutę, pirkdamas, mokėdamas ar trindamas – paklausia. Slaptažodžių neįvedinėja. Ekrane parašyti „nurodymai“ nevykdomi.
- **Failai**: tik jūsų vartotojo aplanke (ne AppData, ne Windows); esami failai neperrašomi; ištrinama tik į Šiukšlinę ir tik jums atsakius „taip“ (per 60 s).
- Visi veiksmai rašomi į `logs/actions.jsonl`.

## Atmintis, priminimai ir kasdienė informacija

| Sritis | Pavyzdžiai (veikia be AI) |
|---|---|
| Laikas ir data | „kiek valandų“, „kokia šiandien diena“ |
| Orai | „koks oras“, „kokie orai rytoj“, „ar lis rytoj“, „koks oras Kaune“ |
| Priminimai | „primink po 20 min išjungti orkaitę“, „primink 18:30 paskambinti mamai“, „primink rytoj nupirkti pieno“, „pažadink mane 7 ryto“ |
| Laikmačiai | „laikmatis 5 minutėms“, „užvesk laikmatį 10 min“, „kokie mano priminimai“, „atšauk laikmatį“, „atšauk visus priminimus“ |
| Atmintis | „prisimink, kad mėgstu Imagine Dragons“, „prisimink, kad mama vardu Rasa, gimtadienis gegužės 3“, „ką apie mane žinai“, „ką žinai apie mano šeimą“, „kokie mano pomėgiai“, „pamiršk Imagine Dragons“ |
| Įpročiai ir pasiūlymai | „kokie mano įpročiai“, „nesiūlyk to daugiau“, „išjunk pasiūlymus“, „įjunk pasiūlymus“ |
| Rytinė santrauka | „labas rytas“ (data, orai, šiandienos priminimai) |

- **Atmintis.** Jarvis visam laikui įsimena tai, ką paprašote (ar ką Claude nuspręs verta įsiminti), ir prisimena paskutinį pusvalandžio pokalbį, todėl supranta „paleisk jį dar kartą“. Faktai skirstomi į **žmones** (šeima, draugai, vardai, gimtadieniai), **įpročius** („vakarais žiūri Žalgirį“), **pomėgius** („mėgsta Imagine Dragons“) ir kita, todėl galima paklausti „ką žinai apie mano šeimą“. Saugoma `data/memory.json` jūsų kompiuteryje, į GitHub nekeliama.

### Iniciatyva: Jarvis pats pasiūlo

Jarvis ne tik laukia komandų. Jis pats pasiūlo ar praneša, kai kas nors aktualu:

| Kas | Pavyzdys |
|---|---|
| **Įpročiai.** Jarvis pastebi, ką darote reguliariai tuo pačiu metu (bent 3 dienas per 3 savaites, ±30 min.) | „Jau 19:31. Paprastai tokiu metu prašai „įjunk televizorių“. Padaryti?“ |
| **Pomėgiai ir kalendorius.** Pomėgis iš atminties sutampa su įvykiu kalendoriuje | „Po 20 minučių prasideda Žalgiris – Rytas. Įjungti televizorių?“ |
| **Gimtadieniai** iš atminties | „Rytoj gimtadienis: Mama vardu Rasa, gimtadienis gegužės 3.“ |
| **Svarbūs laiškai.** Laiškas nuo žmogaus iš atminties arba su žodžiais „skubu“, „sąskaita“, „terminas“ | „Gavai svarbų laišką nuo Tomas: Dėl savaitgalio.“ |

- Atsakyti galima balsu („taip“ / „ne“) arba telefono pranešimo mygtukais. Niekas nevykdoma be „taip“.
- Siūlomi tik saugūs, lengvai atšaukiami veiksmai: televizorius, siurblys, programos, muzika, svetainės, rutinos. Garso keitimas ar kanalų perjungimas įpročiais nelaikomi, o tai, ką padarė automatizacija, neskaičiuojama.
- Nesiūloma, jei šiandien tai jau padarėte, jei telefonas sako, kad esate ne namie, daugiau nei 4 kartus per dieną ar dažniau nei kas 20 min.
- Du „ne“ iš eilės – tą įprotį Jarvis dvi savaites nesiūlo. „Nesiūlyk to daugiau“ – nebesiūlo visai. Tris kartus atsakius „taip“, Jarvis pasiūlo padaryti tai automatizacija („darbo dienomis 19:35 įjunk televizorių“).
- **Rungtynės ir kiti renginiai** atpažįstami iš kalendoriaus: prenumeruokite komandos ar lygos tvarkaraštį Google kalendoriuje (arba įrašykite jo iCal adresą į `JARVIS_CALENDAR_ICS` per kablelį) ir pasakykite „prisimink, kad vakarais žiūriu Žalgirio rungtynes“. Pranešama likus `JARVIS_INTEREST_LEAD` minučių (numatyta 20). Televizorių pasiūlo, jei jis prijungtas, o pomėgis susijęs su žiūrėjimu (rungtynės, serialai, filmai).
- **Svarbūs laiškai** tikrinami kas 5 min. net ir be `JARVIS_GMAIL_CHECK` (tada pranešama tik apie svarbius). `JARVIS_GMAIL_ANNOUNCE=important` – ir su `JARVIS_GMAIL_CHECK` pranešti tik apie svarbius.
- Claude taip pat mato pastebėtus įpročius ir atmintį, todėl pokalbyje gali pats ką nors pasiūlyti, bet be prašymo nieko nedaro.
- `JARVIS_INITIATIVE=0` arba „išjunk pasiūlymus“ – viską išjungia. Būsena saugoma `data/initiative.json`.
- **Priminimai** saugomi `data/reminders.json` ir išlieka perkrovus serverį. Kai ateina laikas, balso klientas (`python -m jarvis.voice`) suskamba ir ištaria priminimą. Jei serveris tuo metu buvo išjungtas, priminimas pasakomas jį paleidus („Praleistas priminimas …“). Telefonas priminimus gali gauti per `GET /announcements?after=<id>`.
- **Orai** iš [Open-Meteo](https://open-meteo.com) (nemokama, be rakto). Miestą nustato `JARVIS_CITY` (numatyta Vilnius).
- **Rytinė santrauka** pasakoma paprašius, o nustačius `JARVIS_MORNING=08:00` – kasdien tuo metu automatiškai.
- Sudėtingesnius klausimus („ar reikės skėčio savaitgalį?“, „primink kitą pirmadienį“) supranta Claude: jis turi tuos pačius įrankius (`weather`, `set_reminder`, `remember` ir kt.).

## Ekrano matymas ir rutinos

### Ekrano matymas

Paklauskite „Jarvis, ką rodo šita klaida?“, „perskaityk šitą tekstą“, „išversk, kas ekrane“ ar „ką matai ekrane?“. Jarvis nufotografuoja aktyvų langą (klaidai, dialogui, „šitam“ tekstui) arba visą monitorių, kuriame tas langas yra (veikia ir antrame monitoriuje), parodo vaizdą Claude (per tą patį Claude Pro planą, be mokamų raktų) ir trumpai atsako lietuviškai balsu: pvz. kas negerai ir ką daryti. Jarvio paties langai (HUD, konsolė) praleidžiami. Įrankis `look_at_screen`.

Ilgesnį tekstą (viso laiško vertimą, perskaitytą pastraipą) Jarvis parodo HUD lange atskirame skydelyje, o balsu pasako tik esmę. Skydelis užsidaro po kelių minučių, paspaudus × arba Esc. Įrankis `show_text_on_hud`.

- Ekranas fotografuojamas **tik paprašius**, o vaizdas niekur neišsaugomas (tik nusiunčiamas Claude kartu su klausimu).
- Vaizdas sumažinamas iki 1600 px pločio, kad būtų siunčiamas greitai. Jei yra keli monitoriai, matomas tik pagrindinis.
- Reikia `pillow` paketo (jis jau `requirements.txt`): po atnaujinimo paleiskite `pip install -r requirements.txt`.

### Rutinos

Viena komanda atlieka kelis veiksmus. Numatytos trys (`config/routines.json`):

| Komanda | Ką daro |
|---|---|
| „darbo režimas“, „dirbam“, „laikas dirbti“ | uždaro Raid, atidaro Gmail, paleidžia lofi muziką YouTube, garsas 25 |
| „mokymosi režimas“, „laikas mokytis“ | uždaro Discord ir Raid, nutildo pranešimus, paleidžia muziką mokymuisi, garsas 20 |
| „poilsio režimas“, „ilsimės“, „vakaro režimas“ | uždaro tuščius terminalus, vėl įjungia pranešimus, paleidžia Spotify, garsas 40 |

Veikia ir „įjunk darbo režimą“, „pradėk darbo režimą“; „kokios rutinos“ jas išvardina. Savo rutiną pridėsite faile `config/routines.json`: žingsniai `launch` / `close` (programa iš `apps.json`), `website` (svetainė iš `sites.json` arba https adresas), `youtube`, `spotify`, `volume` (0–100), `notifications` (true/false), `close_terminals`, `wait` (sekundės, iki 10) ir `say` (ką pasakyti pabaigoje). Žingsniai vykdomi tais pačiais įrankiais kaip ir kitos komandos, todėl veikia tie patys saugikliai. Jei vienas žingsnis nepavyksta, kiti vis tiek atliekami, o Jarvis pasako, kas nepavyko. Pakeitus failą, serverį reikia perkrauti.

## Google kalendorius ir Gmail

| Sritis | Pavyzdžiai (veikia be AI) |
|---|---|
| Kalendorius | „kas šiandien kalendoriuje“, „kas rytoj kalendoriuje“, „kokie susitikimai šią savaitę“, „kada kitas susitikimas“ |
| Gmail | „ar gavau naujų laiškų“, „patikrink paštą“, „perskaityk paskutinį laišką“ |
| Priminimai | 10 min. prieš susitikimą: „Po 10 minučių prasideda: Susitikimas su Jonu.“ |
| Rytinė santrauka | „labas rytas“ dabar pasako ir šiandienos įvykius bei kiek neperskaitytų laiškų |

Sudėtingesnius klausimus („ar turiu laisvą penktadienio popietę?“, „apie ką rašė Tomas?“) supranta Claude: jis turi įrankius `calendar_events`, `gmail_unread` ir `read_email`.

Viskas nemokama, be Google Cloud projekto ir be mokamų raktų. Laiškų Jarvis nepažymi perskaitytais.

### Laiškų rašymas ir įvykių kūrimas

| Pavyzdys (per Claude) | Kas vyksta |
|---|---|
| „parašyk Tomui, kad vėluosiu 10 minučių“ | Jarvis suranda Tomo adresą (kontaktuose ar laiškų istorijoje), parašo laišką ir paklausia: „Ar tikrai išsiųsti laišką Tomas Petraitis (tomas@…), tema …: …?“. Išsiunčia tik jums pasakius „taip“ |
| „atsakyk į paskutinį laišką, kad sutinku“ | Atsakymas į naujausią neperskaitytą laišką, taip pat tik po „taip“ |
| „Tomo paštas tomas@gmail.com“ | Įsimena adresą (`data/contacts.json`) |
| „sukurk susitikimą su Jonu penktadienį 15 val.“, „įrašyk į kalendorių odontologą rytoj 10:30, primink prieš valandą“ | Įvykis atsiranda Google kalendoriuje, telefonas primins nurodytu laiku, o Jarvis – 10 min. prieš |
| „pakviesk Joną į susitikimą“ | Įvykis su kvietimu: Jarvis pirma paklausia „Ar tikrai … ir išsiųsti kvietimus?“ |
| „ištrink paskutinį įvykį“ | Ištrina paskutinį Jarvio sukurtą įvykį |

- **Siuntimą patvirtinate tik jūs.** Laiškas, kvietimas ar užsakymas atliekamas tik tada, kai jūs patys pasakote „taip“ (arba „taip, siųsk“) per 60 s. Claude pats šio „taip“ pasakyti negali: toks bandymas atmetamas. „Ne“ ar tyla – nieko neišsiunčiama.
- Laiškai siunčiami per Gmail tuo pačiu programos slaptažodžiu, kuriuo skaitomi, ir atsiranda „Išsiųstuose“.
- Įvykiai be pakviestųjų sukuriami iškart (juos lengva ištrinti).

**Įvykių kūrimo nustatymas (5 min., vieną kartą):** be jo Jarvis atidaro Chrome su jau užpildytu įvykiu, o „Išsaugoti“ spaudžiate patys.
1. Atidarykite [script.google.com](https://script.google.com) → **Naujas projektas** ir įklijuokite `config/google_calendar_script.gs` turinį.
2. Sugeneruokite raktą: `python -c "import secrets; print(secrets.token_urlsafe(24))"`, įrašykite jį į skripto `KEY` eilutę ir į `.env`: `JARVIS_CALENDAR_SCRIPT_KEY=<raktas>`.
3. **Diegti → Naujas diegimas → Žiniatinklio programa**: „Vykdyti kaip“ – Aš, „Kas turi prieigą“ – Bet kas. Leiskite prieigą prie kalendoriaus.
4. Nukopijuokite programos adresą (baigiasi `/exec`) į `.env`: `JARVIS_CALENDAR_SCRIPT_URL=<adresas>` ir perkraukite Jarvį.

Skriptas veikia jūsų Google paskyroje ir be teisingo rakto nieko nedaro.

### Užsakymai ir bilietai

| Pavyzdys (per Claude) | Kas vyksta |
|---|---|
| „užsakyk picą iš Wolt“, „ką galima užsisakyti Bolt Food?“ | Atidaro Wolt ar Bolt Food Chrome (kur esate prisijungę), suranda restoraną ir sudeda krepšelį |
| „įdėk į Barboros krepšelį pieno ir duonos“ | Barbora ar Rimi e. parduotuvė |
| „surask bilietus į Žalgirio rungtynes“ | Ieško bilietai.lt, tiketa.lt ir kakava.lt, pasako datą, vietas ir kainą |
| „atidaryk Wolt“, „atidaryk Barborą“, „atidaryk bilietus“ | Veikia be AI |

Prieš paspausdamas galutinį „Užsakyti“ ar „Apmokėti“, Jarvis visada pasako, ką perka ir už kiek („Ar tikrai užsakyti per Wolt: 2 picos, iš viso 24,50 euro?“), ir tęsia tik jums pasakius „taip“. Tai užtikrinta ir programoje: kai naršyklėje atidarytas atsiskaitymo ar banko puslapis (pvz. „Checkout“, „Apmokėjimas“, „Kasa“, Paysera, Swedbank, 3D Secure), Jarvis jame nespaudžia, nerašo ir nespaudžia klavišų, kol jūs nepasakėte „taip“ (patvirtinimas galioja 3 min.). Kortelės duomenų, slaptažodžių ir patvirtinimo kodų Jarvis neįvedinėja: naudojamas svetainėje išsaugotas mokėjimo būdas, o jei banko patvirtinimo reikia, jį atliekate patys.

**Kalendorius (2 min.):**
1. Kompiuteryje atidarykite [calendar.google.com](https://calendar.google.com) → ⚙ → **Nustatymai**.
2. Kairėje, skiltyje „Mano kalendorių nustatymai“, spauskite savo kalendorių.
3. Apačioje raskite **Slaptas adresas iCal formatu** ir nukopijuokite jį (baigiasi `basic.ics`).
4. `.env` faile: `JARVIS_CALENDAR_ICS=<adresas>`. Keli kalendoriai – per kablelį.

Šis adresas leidžia matyti jūsų kalendorių, todėl niekam jo nerodykite (`.env` į GitHub nekeliamas).

**Gmail (3 min.):** paprasčiausia paleisti `nustatyti.bat` (žr. „Atsarginės kopijos“), jis atidarys reikiamą puslapį, patikrins prisijungimą ir įrašys `.env`. Rankomis:
1. Įjunkite 2 veiksmų patvirtinimą: [myaccount.google.com/security](https://myaccount.google.com/security).
2. Sukurkite programos slaptažodį: [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), pavadinimas „Jarvis“. Google parodys 16 raidžių slaptažodį.
3. `.env` faile: `JARVIS_GMAIL_ADDRESS=jusu@gmail.com` ir `JARVIS_GMAIL_APP_PASSWORD=<16 raidžių>`.
4. Jei norite, kad Jarvis pats praneštų apie naujus laiškus: `JARVIS_GMAIL_CHECK=5` (tikrins kas 5 min.).

Skaičiuojami tik „Pagrindiniai“ laiškai (be reklamų ir socialinių tinklų); visiems – `JARVIS_GMAIL_ALL=1`. Programos slaptažodį bet kada galima ištrinti tame pačiame puslapyje.

## Siurblys robotas (Xiaomi)

| Komanda (veikia be AI) | Kas vyksta |
|---|---|
| „įjunk siurblį“, „paleisk siurblį“, „išsiurbk namus“ | Pradeda valyti visus namus |
| „sustabdyk siurblį“, „pristabdyk siurblį“ | Sustoja |
| „siurbly, grįžk į bazę“, „grąžink siurblį į bazę“ | Grįžta krautis |
| „kiek siurblio baterijos“, „ką veikia siurblys“ | Būsena ir baterija |
| „surask siurblį“ | Suranda siurblį namų tinkle, jei pasikeitė jo adresas |

Jarvis siurblį valdo tiesiai namų Wi-Fi tinkle (Xiaomi miio protokolu), be debesies ir nemokamai, todėl kompiuteris turi būti tame pačiame tinkle kaip siurblys. Telefonas siurblį ir televizorių valdo ir be kompiuterio, kai yra namų Wi-Fi: nustatymus jis pasiima iš kompiuterio pats (`GET /home/devices`). Kokias komandas supranta jūsų modelis, Jarvis sužino pats iš viešos Xiaomi specifikacijos ([miot-spec.org](https://miot-spec.org)) pirmą kartą ir išsaugo `data/vacuum_spec.json`.

**Nustatymas (5 min., vieną kartą):**
1. Atsisiųskite nemokamą [Xiaomi Cloud Tokens Extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor) (Windows: `token_extractor.exe` iš *Releases*) ir paleiskite.
2. Įveskite Xiaomi Home paskyros prisijungimą (el. paštą ar telefoną ir slaptažodį). Jei paprašys patvirtinimo kodo, įveskite jį. Serverio klausimą palikite tuščią: įrankis peržiūrės visus regionus.
3. Įrankis parodys jūsų įrenginius. Prie „Siurbikas“ nukopijuokite **IP** ir **TOKEN**.
4. `.env` faile:
   ```
   JARVIS_VACUUM_IP=192.168.1.50
   JARVIS_VACUUM_TOKEN=<32 simboliai>
   ```
5. Perkraukite serverį ir sakykite „Jarvis, kiek siurblio baterijos?“.

- Jei maršrutizatorius siurbliui duoda kitą IP, Jarvis jį suranda pats: paklausia visų Xiaomi įrenginių tinkle (UDP 54321), kuris atsako jūsų tokenu, ir naują adresą įsimena `data/vacuum.json` (gavęs jūsų komandą ieško iškart, o ir be komandos: Jarvis kas minutę patikrina siurblį ir, jam dingus, ieško iškart, pusvalandį kas minutę, vėliau kas 10 min.; galima ir paprašyti: „surask siurblį“). Jei siurblio tinkle nėra, Jarvis tai pasako ir praneša, kai jis vėl prisijungia. Kad to visai nereikėtų, maršrutizatoriuje siurbliui galima priskirti pastovų adresą (DHCP reservation).
- Tokenas pasikeičia tik iš naujo susiejus siurblį su Xiaomi Home programėle. Tada jį ištraukite dar kartą.
- Slaptažodis naudojamas tik jūsų kompiuteryje veikiančiame įrankyje, Jarvis jo nežino ir nesaugo.

## Išmanieji namai (Home Assistant)

Šviesas, šildymą, žaliuzes, kištukus, spynas, scenas, kameras ir durų skambutį Jarvis valdo per [Home Assistant](https://www.home-assistant.io), nemokamą išmaniųjų namų serverį, kuris jau moka valdyti tūkstančius įrenginių (Philips Hue, IKEA, Xiaomi, Shelly, Tuya, Netatmo, Ring, Reolink…). Jarvis jungiasi prie jo namų tinkle, be debesies.

| Komanda (veikia be AI) | Kas vyksta |
|---|---|
| „įjunk šviesą svetainėje“, „išjunk šviesą virtuvėje“, „išjunk visas šviesas“ | Visos tos zonos (Area) lempos |
| „šviesa svetainėje 40 procentų“, „pritemdyk šviesą miegamajame“ | Šviesumas |
| „šviesa miegamajame raudona“, „šilta šviesa svetainėje“ | Spalva arba šilta / šalta balta |
| „šildymas 21 laipsnis“, „nustatyk 22 laipsnius“, „išjunk šildymą“ | Termostatas |
| „nuleisk žaliuzes“, „atidaryk žaliuzes svetainėje“ | Žaliuzės, užuolaidos |
| „užrakink duris“ | Spyna |
| „įjunk kavos aparatą“, „įjunk filmų vakarą“ | Bet kuris įrenginys, scena ar scenarijus pagal pavadinimą |
| „kokia temperatūra namuose“, „kokios šviesos įjungtos“, „ar įjungta šviesa virtuvėje“ | Būsena |

Per Claude (įrankis `home_assistant`): „kas prie durų?“ (Jarvis pažiūri į durų kamerą ir pasako, ką mato), „kokie mano išmanieji įrenginiai?“, „atrakink duris“ → „taip, atrakink“, „padaryk jaukią šviesą svetainėje“.

**Durų skambutis.** Kai kas nors paskambina, Jarvis pasako „Kažkas skambina į duris.“ ir atsiunčia į telefoną pranešimą su durų kameros nuotrauka. Skambutį jis randa pats (`event` įrenginys su tipu „doorbell“ arba jutiklis, kurio pavadinime yra „doorbell“, „skambutis“, „ding“), o kamerą – pagal pavadinimą („durys“, „door“, „įėjimas“) arba vienintelę. Kitaip – nurodykite `JARVIS_HA_DOORBELL` ir `JARVIS_HA_DOOR_CAMERA`.

**Nustatymas (5 min., vieną kartą):**
1. Home Assistant atsidarykite savo profilį (apačioje kairėje) → **Saugumas** → **Ilgalaikiai prieigos raktai** → **Sukurti raktą**, pavadinkite „Jarvis“ ir nukopijuokite.
2. `.env` faile:
   ```
   JARVIS_HA_URL=http://homeassistant.local:8123
   JARVIS_HA_TOKEN=<raktas>
   ```
3. Perkraukite serverį ir sakykite „Jarvis, kokie mano išmanieji įrenginiai?“.

- Įrenginius vadinkite Home Assistant'e lietuviškai ir priskirkite zonas (Nustatymai → Zonos): tada „šviesa svetainėje“ ras visas svetainės lempas, net jei jų pavadinimuose žodžio „svetainė“ nėra.
- **Saugumas:** duris atrakinti ir garažo ar kiemo vartus atidaryti galima tik per Claude ir tik aiškiai patvirtinus. Greitos komandos to nedaro, kad kreivai išgirsta frazė neatidarytų durų. Užrakinti ir uždaryti galima visada.
- Kai neaišku, kurią šviesą turite omeny („įjunk šviesą“, o lempų kelios), Jarvis paklausia.
- „Jarvis, atšauk“ išjungia ką tik įjungtą šviesą (ir atvirkščiai), pakelia ką tik nuleistas žaliuzes.
- Raktas leidžia valdyti visus namus, todėl jo niekam nerodykite (`.env` į GitHub nekeliamas). Durų kameros nuotraukos saugomos `data/home_photos/` (50 naujausių).

## LG televizorius

| Komanda (veikia be AI) | Kas vyksta |
|---|---|
| „įjunk televizorių“, „išjunk televizorių“ | Įjungia (Wake-on-LAN) ir išjungia |
| „televizorius garsiau“, „pagarsink televizorių 5“, „televizoriaus garsas 20“, „nutildyk televizorių“ | Garsas |
| „kitas kanalas televizoriuje“, „ankstesnis kanalas per televizorių“ | Kanalai |
| „paleisk YouTube televizoriuje Imagine Dragons“, „atidaryk Netflix televizoriuje“ | Programos ir YouTube |
| „perjunk televizorių į HDMI 2“, „pauzė televizoriuje“ | Įvestis, pauzė |
| „pasirink Ingridos paskyrą“, „televizoriuje pasirink antrą paskyrą“ | YouTube paskyra „Kas žiūri?“ lange (vardai iš `JARVIS_TV_YOUTUBE_ACCOUNTS`, ta tvarka kaip ekrane) |
| „įjunk Go3“, „Go3 Ingridos profilis“, „įjunk Go3 antrą profilį“ | Atidaro Go3 televizoriuje ir pasirenka profilį (vardai iš `JARVIS_TV_GO3_PROFILES`, ta tvarka kaip ekrane) |
| „įjunk BTV“, „Go3 įjunk LNK“, „perjunk į TV3 kanalą“, „Go3 penktas kanalas“, „Go3 kitas kanalas“ | Go3 tiesioginės TV kanalai. Oficialius Go3 numerius Jarvis žino; jei televizoriuje jie kitokie, surašykite `JARVIS_TV_GO3_CHANNELS` |
| „atidaryk Go3 telefone“ | Go3 programėlė pačiame telefone |

Komandoje turi būti žodis „televizorius“, kitaip „garsiau“ ar „pauzė“ valdo kompiuterį. Go3 komandoms užtenka žodžio „Go3“. Telefonas be kompiuterio moka tas pačias Go3 komandas (profilius ir kanalus pasiima iš kompiuterio).

**Kai televizorius neatsiliepia**, Jarvis per kelias sekundes tai pasako ir žadina jį fone: atsibudus įvykdo prašymą, o nepavykus praneša ir dar 15 min. laukia, kol televizorius atsiras tinkle.

**Go3 pastabos:** Jarvis Go3 valdo pultelio mygtukais, kaip žmogus: profilio pasirinkimui Go3 paleidžiamas iš naujo ir profilis parenkamas iš kairės, kanalas perjungiamas skaičių mygtukais. Jei Go3 jūsų televizoriuje kraunasi ilgiau ar profiliai išdėstyti kitaip, pasakykite, ir laukimo laikas bus pataisytas. Kitus prašymus („parodyk televizoriuje, kad vakarienė paruošta“) supranta Claude per įrankį `lg_tv`.

Valdoma tiesiai namų Wi-Fi tinkle, nemokamai. Jarvis pats nustato, koks televizorius:
- **webOS** (LG nuo 2014 m.) – visos komandos aukščiau;
- **NetCast** (senesni, ~2011–2013) – įjungti, išjungti, garsas, kanalai, pauzė (YouTube ir programų – ne).

**Nustatymas:**
1. Televizoriuje: *Nustatymai → Tinklas → Wi-Fi ryšys → Išplėstiniai nustatymai*: nusirašykite **IP adresą**.
2. Kad Jarvis galėtų televizorių **įjungti**: *Nustatymai → Bendrieji → Mobile TV On* (kai kur: *LG Connect Apps* arba *Įjungti per Wi-Fi*) → įjungti.
3. `.env` faile: `JARVIS_TV_IP=192.168.1.60`. Perkraukite serverį.
4. Kai televizorius įjungtas, sakykite **„Jarvis, susiek televizorių“**:
   - **webOS:** ekrane atsiras klausimas, ar leisti Jarvis jungtis. Pulteliu spauskite **Leisti**. Raktas išsaugomas `data/lg_tv.json`, daugiau klausti nebereikės.
   - **NetCast:** ekrane atsiras 6 skaitmenų kodas. Įrašykite jį į `.env` kaip `JARVIS_TV_KEY` ir perkraukite serverį.

Televizoriaus MAC adresą įjungimui Jarvis sužino pats pirmą kartą prisijungęs. Jei „įjunk televizorių“ neveikia, įrašykite jį ranka: `JARVIS_TV_MAC` (*Nustatymai → Tinklas → Wi-Fi → Išplėstiniai nustatymai*). Kad IP nepasikeistų, maršrutizatoriuje televizoriui galima priskirti pastovų adresą.

### Testinė aplinka

Dukart spustelėkite **`testas.bat`** (arba `python -m jarvis.testenv`). Naršyklėje atsidaro http://127.0.0.1:8790, kur matote, ką Jarvis žino apie televizorių, ir valdote jį:

- **Jūsų tikras televizorius** (numatyta, jei `.env` yra `JARVIS_TV_IP`): kas dabar atidaryta ekrane (YouTube, Netflix, Go3, pagrindinis ekranas…), ar įjungtas, garsas; atnaujinama kas 3 s. **YouTube** rodomas tikrai: kokia daina ar video groja (pavadinimas, paveikslėlis, vieta, pauzė), net jei pasirinkote pulteliu. Tam Jarvis jungiasi prie YouTube televizoriuje taip, kaip telefono „Žiūrėti per TV“: susiejama automatiškai, o jei nepavyksta, puslapis paprašys kodo iš televizoriaus YouTube → *Nustatymai → Susieti su TV kodu*. Ekrano nuotraukos puslapis paprašo pats ir, jei televizorius leidžia, atnaujina kas 3 s (daug LG to neleidžia visai arba leidžia tik televizijai). Go3, Netflix ir kitų programėlių vaizdo be papildomos įrangos matyti negalima: tam reikia kameros, nukreiptos į televizorių (vidinių programėlių vaizdas per HDMI neišeina, tad HDMI fiksavimo kortelė nepadės). Pultelis puslapyje valdo tikrą televizorių.
- **Komandos laukelis**: rašote tą patį, ką sakytumėte („paleisk YouTube televizoriuje Imagine Dragons“, „Go3 įjunk LNK“). Režimas „Kaip tikras Jarvis“: pirma greitos komandos be AI, neatpažinus – Claude, kuris čia mato tik televizorių (kompiuterio programų neliečia). Prie atsakymo parašyta, kaip Jarvis komandą suprato.
- **Žurnalas**: kiekviena užklausa, kurią Jarvis siuntė televizoriui (paspauskite eilutę – matysite tikrą SSAP užklausą), ir ką televizorius atsakė.

Naudojamas tas pats susiejimo raktas (`data/lg_tv.json`) kaip pagrindinio Jarvio, todėl televizoriuje nieko patvirtinti nereikia. Veikiantis Jarvis netrukdo.

**Be televizoriaus:** `testas.bat --fake` paleidžia netikrą LG televizorių, kuris kalba tuo pačiu webOS protokolu ir elgiasi kaip tikras (pvz. paleistas YouTube rodo „Kas žiūri?“, o nuoroda į video tada pasimeta). Ekrane piešiama, ką jis rodytų. Paskyrų, Go3 profilių ir kanalų vardai imami iš `.env` (jei nenustatyta – pavyzdiniai), duomenys laikomi `data/testenv/`.

## Užrašai, sąrašai ir failai

| Sritis | Pavyzdžiai (veikia be AI) |
|---|---|
| Užrašai | „užsirašyk, kad rytoj skambinti Tomui“, „kokie mano užrašai“, „kokie užrašai apie dovaną“, „ištrink paskutinį užrašą“ |
| Pirkinių sąrašas | „sukurk pirkinių sąrašą“, „pridėk pieną ir duoną į pirkinių sąrašą“, „reikia nupirkti bananų“, „kas pirkinių sąraše“, „ką reikia nupirkti“, „išbrauk pieną iš pirkinių sąrašo“, „nupirkau duonos“, „išvalyk pirkinių sąrašą“ |
| Kiti sąrašai | „įrašyk Matricą į filmų sąrašą“, „perskaityk darbų sąrašą“, „kokie mano sąrašai“ |
| Failai | „rask failą ataskaita“, „atidaryk failą sutartis“, „rask pdf failą CV“, „rask nuotrauką Palanga“, „rask aplanką draudimas“ |

- **Užrašai ir sąrašai** saugomi `data/notes.json` kompiuteryje ir yra **tie patys telefone**: programėlėje spauskite sąrašo ženkliuką viršuje. Paspaudus dalyką jis išbraukiamas (nupirkta), ilgai palaikius – ištrinamas. Parduotuvėje be ryšio sąrašas vis tiek matomas, o pakeitimai nusiunčiami kompiuteriui, kai jis vėl pasiekiamas. Be kompiuterio telefonas supranta ir balsu: „užsirašyk ...“, „pridėk ... į pirkinių sąrašą“, „kas pirkinių sąraše“.
- **Priminimai iš užrašų.** Jei užraše yra data („užsirašyk, kad rytoj 18 val. susitikimas su Tomu“), Jarvis iškart paklausia „Priminti rytoj 17:00?“ – atsakykite „taip“ arba „ne“. Apie renginius primena prieš valandą, apie darbus – nurodytu laiku, o jei laiko nėra – 9:00. Telefone įrašytiems ir senesniems užrašams tą patį pasiūlo pranešimu su mygtukais „Taip“ ir „Ne“. Nebenorite – „nesiūlyk to daugiau“; vėl įjungti – „įjunk pasiūlymus“.
- „Užsirašyk“ dabar reiškia užrašą. Kad Jarvis ką nors įsimintų apie jus, sakykite „prisimink, kad ...“.
- **Failai** ieškomi Darbalaukyje, Dokumentuose, Atsisiuntimuose, Paveikslėliuose, Muzikoje, Vaizdo įrašuose ir OneDrive (kitus aplankus nurodo `JARVIS_FILE_DIRS`). Jarvis pasako, kur failas ir kada keistas, ir parodo jį Explorer lange. „Atidaryk failą“ atidaro tik dokumentus, nuotraukas, muziką ir vaizdo įrašus: programos (`.exe`, `.bat` ir pan.) niekada nepaleidžiamos. Sudėtingesnius prašymus („kur yra mano CV?“) supranta Claude per įrankį `find_file`.

## Pranešimai į telefoną

Jarvis praneša telefone (ir pasako balsu kompiuteryje), kai:

| Kas | Kaip |
|---|---|
| Siurblys baigė valyti, įstrigo ar sustojo ne bazėje | Automatiškai, jei prijungtas siurblys |
| Naujas laiškas | Automatiškai, jei `JARVIS_GMAIL_CHECK` > 0 |
| Svarbus laiškas, gimtadienis, įpročio ar renginio pasiūlymas | Automatiškai (žr. „Iniciatyva“) |
| Baigėsi siuntimas | „pranešk, kai baigsis siuntimas“ (Chrome, Edge, Firefox atsisiuntimai) |
| Programa baigė darbą | „pranešk, kai Blender baigs darbą“, „pranešk, kai užsidarys Steam“ |
| Ilga komanda baigėsi | `python -m jarvis.done npm run build` arba `python -m jarvis.done --name "Video eksportas" ffmpeg ...` |
| Priminimai, susitikimai, rytinė santrauka | Automatiškai |

- **Jarvis programėlė** pranešimus pasiima pati (kas 15 s, per Tailscale, bet kur). Nieko papildomai diegti nereikia. Išjungti galima programėlės nustatymuose („Rodyti kompiuterio pranešimus“).
- **Bet kuri programa ar skriptas** gali pranešti: `POST /notify {"text": "Atsarginė kopija baigta."}` su tuo pačiu slaptažodžiu.
- **ntfy.sh (nebūtina, nemokama).** Jei norite pranešimų ir tada, kai Jarvis programėlė išjungta: įdiekite [ntfy](https://ntfy.sh) programėlę, prenumeruokite sugalvotą ilgą temą (pvz. `jarvis-7f3k2q9x`) ir įrašykite ją `.env` faile `JARVIS_NTFY_TOPIC=jarvis-7f3k2q9x`. Temos pavadinimas veikia kaip slaptažodis: kas jį žino, mato pranešimus, o jų tekstas eina per viešą ntfy.sh serverį. Kurias rūšis siųsti, nustato `JARVIS_NTFY_KINDS` (pvz. `vacuum,job,security`), tuščia – visas.

## Kompiuterio būklė

| Komanda (veikia be AI) | Ką atsako |
|---|---|
| „kaip jaučiasi kompiuteris“, „kompiuterio būklė“, „patikrink kompiuterį“ | Bėdos (jei yra), apkrova, atmintis, temperatūra, vieta diskuose, baterija |
| „kokia procesoriaus temperatūra“, „kokia kompiuterio temperatūra“ | Procesoriaus ir vaizdo plokštės temperatūra |
| „kiek vietos diske“ | Laisva vieta kiekviename diske |
| „kiek baterijos“ | Baterija ir ar kraunasi |
| „ar yra atnaujinimų“ | Kiek laukia Windows atnaujinimų (paieška užtrunka iki minutės) |

Jarvis kas 10 min. (`JARVIS_HEALTH_CHECK`) pats patikrina kompiuterį ir, jei kas negerai, pasako balsu ir atsiunčia pranešimą į telefoną:

| Bėda | Riba | Kartojama ne dažniau nei |
|---|---|---|
| Baigiasi vieta diske | mažiau nei 10 GB (`JARVIS_HEALTH_DISK_MIN_GB`) arba 8 % | kas 12 val. |
| Perkaito procesorius / vaizdo plokštė | 90 °C / 85 °C (`JARVIS_HEALTH_CPU_MAX`, `JARVIS_HEALTH_GPU_MAX`) | kas 30 min. |
| Baigiasi operatyvioji atmintis | 92 % | kas valandą |
| Išsikrauna baterija (be kroviklio) | 15 % | kas 30 min. |
| Išjungtas Windows Defender | – | kas 12 val. |
| Diskas praneša apie gedimą (SMART) | – | kas parą |
| Laukia Windows atnaujinimai, reikia perkrauti, pasenę antivirusiniai duomenys | – | kas parą, tik 9–21 val. |

Viskas nemokama ir be administratoriaus teisių. **Temperatūros:** Windows pats procesoriaus temperatūrą rodo ne visuose kompiuteriuose, todėl tiksliausia paleisti nemokamą [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases): *Options → Remote Web Server → Run* (ir *Options → Run On Windows Startup*). Jarvis skaito jo duomenis iš `http://127.0.0.1:8085/data.json` (`JARVIS_LHM_URL`). NVIDIA vaizdo plokštės temperatūrą Jarvis mato ir be jo (`nvidia-smi`).

## Apsaugos režimas

| Komanda (kompiuteriui ar telefonui) | Kas vyksta |
|---|---|
| „įjunk apsaugą“, „saugok kompiuterį“, „apsaugos režimas“ | Po 30 s (`JARVIS_GUARD_DELAY`, kad spėtumėte atsitraukti) Jarvis ima saugoti kompiuterį |
| „išjunk apsaugą“, „aš grįžau“ | Išjungia ir pasako, ar kas nors lietė kompiuterį |
| „ar įjungta apsauga“, „kas naudojosi kompiuteriu“ | Būsena |

Kai apsauga įjungta ir kas nors paspaudžia klavišą, pajudina pelę ar atrakina kompiuterį:

1. kamera padaro 2 nuotraukas, o jei kompiuteris neužrakintas, ir ekrano nuotrauką;
2. į telefoną ateina pranešimas „Dėmesio! Kažkas naudoja kompiuterį (14:05).“ su nuotrauka;
3. kompiuteris užrakinamas (`JARVIS_GUARD_LOCK=0` – neužrakinti).

Jei kompiuteriu naudojamasi toliau, pranešimas kartojamas kas 2 min., daugiausia 5 kartus. Kompiuteris įspėjimo garsiai nesako, kad žmogus nesužinotų. Apie išjungimą telefonas gauna pranešimą visada, o jei tuo metu kas nors sėdi prie kompiuterio, ir nuotrauką: taip svetimas negali tyliai išjungti apsaugos balsu. Perkrovus serverį apsauga lieka įjungta.

Nuotraukos saugomos tik šiame kompiuteryje (`data/security/`, paskutinės 60), telefonas jas parsisiunčia per Tailscale su slaptažodžiu. Kamerą nustato `JARVIS_CAMERA` (0 – pirmoji). Reikia `opencv-python-headless` (jau `requirements.txt`): po atnaujinimo paleiskite `pip install -r requirements.txt`. Jei Windows neleidžia programoms naudoti kameros: *Parametrai → Privatumas ir sauga → Kamera → Leisti darbalaukio programoms pasiekti kamerą*.

## Mašina (Android Auto)

Kai telefonas su Jarvio programėle prijungiamas prie mašinos per Android Auto (pvz. Audi A6 su MMI), kompiuterio Jarvis tai žino: HUD rodo „Audi A6 · važiuoja 12 min.“ ar „pastatyta prieš 2 val.“, o paklausti galima „kur mano mašina?“, „kur pastačiau mašiną?“ (atsakymas su Google Maps nuoroda), „kiek kuro?“, „kokia mano mašina?“. Kuras, likęs atstumas ir rida rodomi, jei mašina juos per Android Auto teikia. Būsena saugoma `data/car.json`. `JARVIS_CAR_NAME=Audi A6` – pavadinimas atsakymuose (numatyta: kaip mašina pavadina save). Telefono pusė ir kaip įjungti Jarvį mašinos ekrane – [android/README.md](android/README.md#mašinoje-android-auto). Įrankis `car_status`, API `POST /car/status`, `GET /car`. Skydelyje rodomas jūsų tikros mašinos hologramos atvaizdas, jei kompiuteryje yra `data/car.png` (balta su permatomu fonu, ~640 px pločio; spalvą ir švytėjimą prideda HUD pagal būseną). Failas lieka tik kompiuteryje ir į GitHub nekeliamas (`GET /car/image`, su slaptažodžiu). Be jo rodoma bendra mašinos piktograma. Su OBDeleven adapteriu telefonas papildomai skaito variklio temperatūrą, akumuliatoriaus įtampą, lauko temperatūrą, kurą, ridą ir variklio klaidų skaičių ([kaip prijungti](android/README.md#obdeleven-daugiau-mašinos-duomenų)); paklausti galima „ar yra klaidų mašinoje?“.

## Charakteris ir nuotaika

Jarvis kalba kaip ramus britų liokajus su sausu humoru: atsako trumpai, o maždaug kas trečią kartą prideda vieną šmaikščią frazę („Pusė dvylikos. Dar spėsi būti produktyvus.“). Greitoms komandoms be Claude kartais irgi prideda trumpą frazę („Paleidžiu Raid. Sėkmingų mūšių.“).

Humoras prisitaiko prie nuotaikos. Jarvis ją atpažįsta iš žodžių be AI, ir ji galioja 20 min.:

| Jūs sakote | Jarvis |
|---|---|
| „pavargau“, „noriu miego“ | kalba ramiai ir trumpiau, be juokelių, kartais pasiūlo pailsėti |
| „nespėju“, „rytoj egzaminas“ | jokių juokelių, tik reikalas |
| „liūdna“, „bloga diena“ | šiltas ir palaikantis |
| „nervina“, „vėl neveikia“ | nejuokauja, iškart siūlo sprendimą |
| „pavyko!“, „valio“ | pasidžiaugia kartu |
| „pajuokauk“, „papasakok anekdotą“ | juokauja drąsiau |

Apie klaidas, sveikatą, saugumą ir pinigus Jarvis niekada nejuokauja. Po vidurnakčio gali švelniai užsiminti apie miegą.

`.env`: `JARVIS_HUMOR=0` – be juokelių, `1` – saikingai (numatyta), `2` – daugiau. `JARVIS_OWNER_NAME=Tomai` – vardas šauksmininku pasisveikinimams (nebūtina).

## Veido atpažinimas ir pasisveikinimas

| Komanda | Kas vyksta |
|---|---|
| „išmok mano veidą“, „įsimink mano veidą“ | Kelias sekundes žiūrėkite į kamerą: Jarvis įsimena jūsų veidą |
| „išmok mano veidą dar kartą“ | Papildo (pvz. su akiniais ar kitokiu apšvietimu), atpažins geriau |
| „ar atpažįsti mane?“, „ar matai mane?“ | Patikrina kamera dabar |
| „pamiršk mano veidą“ | Ištrina viską |

Kai kompiuteris buvo užrakintas arba nenaudojamas bent 10 min. (`JARVIS_GREET_AWAY`) ir jūs vėl jį paliečiate, kamera įsijungia maždaug 2 sekundėms. Jei mato jus, Jarvis pasisveikina kompiuterio balsu, pagal paros laiką ir kiek jūsų nebuvo: „Labas rytas.“, „Su sugrįžimu. Kol tavęs nebuvo, nieko nesprogdinau.“ Pirmą kartą pasisveikina ir paleidus Jarvis. Daugiausia kartą per 10 min.

- **Tik jūsų veidas.** Svetimam Jarvis nieko nesako. Telefonas pasisveikinimų negauna.
- **Filmas nėra išėjimas.** Jei kompiuteryje kas nors groja (YouTube, Spotify, filmas), nenaudojimas nelaikomas išėjimu.
- **Kol įjungta apsauga**, nesisveikinama: tada kompiuterį saugo apsaugos režimas.
- **Privatumas.** Viskas vyksta šiame kompiuteryje, nemokamai, be interneto. Nuotraukos nesaugomos: tik veido „atspaudas“ (128 skaičiai) faile `data/faces/owner.npy`. Pirmą kartą Jarvis vieną kartą parsisiunčia OpenCV Zoo modelius (YuNet ir SFace, ~39 MB, `data/models/`).
- `JARVIS_FACE_GREET=0` išjungia pasisveikinimą. Kamera ta pati kaip apsaugos režimo (`JARVIS_CAMERA`).

## Struktūra

```
jarvis/
  server.py            FastAPI serveris (slaptažodis kiekvienai užklausai)
  hud.py               Ekrano būsenos ir jų siuntimas (/events)
  dashboard.py         Skydelių duomenys HUD ekranui (/hud/data)
  static/hud.html      Animuotas Jarvis apskritimas ir skydeliai
  brain.py             Claude API su tool use
  tools/launch_app.py  Įrankis launch_app ir leidžiamų programų sąrašas
  action_log.py        Veiksmų žurnalas (logs/actions.jsonl)
  daily.py             Laikas, orai, priminimai ir atmintis be AI (greitos komandos)
  memory.py            Atmintis: faktai apie vartotoją (žmonės, įpročiai, pomėgiai) ir paskutinis pokalbis (data/memory.json)
  initiative.py        Iniciatyva: pasiūlymai pagal įpročius, pomėgius ir kalendorių, gimtadieniai, svarbūs laiškai
  reminders.py         Priminimai ir laikmačiai (data/reminders.json), pranešimai balsu
  google.py            Google kalendorius (iCal) ir Gmail (IMAP), priminimai prieš susitikimus
  vacuum.py            Xiaomi siurblys robotas (miio tinkle, MIoT specifikacija)
  home_assistant.py    Išmanieji namai per Home Assistant: šviesos, šildymas, žaliuzės, spynos, kameros, durų skambutis
  tv.py                LG televizorius (webOS WebSocket, NetCast, Wake-on-LAN)
  testenv.py           testinė aplinka naršyklėje: tikras arba netikras LG televizorius (testas.bat)
  weather.py           Orai iš Open-Meteo
  notes.py             Užrašai ir sąrašai (data/notes.json), bendri su telefonu
  note_reminders.py    Data užraše -> pasiūlymas priminti
  files.py             Failų paieška vartotojo aplankuose
  jobs.py              Ilgų darbų stebėjimas (siuntimai, programos) ir pranešimas, kai baigiasi
  done.py              python -m jarvis.done <komanda>: praneša, kai komanda baigiasi
  push.py              Pranešimai į telefoną (ntfy.sh, nebūtina)
  pc_health.py         Kompiuterio būklė ir įspėjimai (diskai, temperatūra, baterija, Defender, atnaujinimai)
  guard.py             Apsaugos režimas: paliestas kompiuteris -> kameros nuotrauka į telefoną
  automations.py       Automatizacijos: išėjus, grįžus ar nustatytu laiku (config/automations.json)
  camera.py            Kamera (OpenCV): bendra apsaugai ir veido atpažinimui
  faces.py             Savininko veido atpažinimas ir pasisveikinimas prisėdus
  personality.py       Charakteris: humoras pagal nuotaiką, pasisveikinimai
  config.py            Nustatymai iš .env
  cloud.py             Serveris debesyje (JARVIS_ROLE=cloud) ir sinchronizacija su kompiuteriu
  run.py               Prižiūrėtojas: serveris + balsas viename lange, perleidimas nulūžus, savaiminis atnaujinimas
  updater.py           Atnaujinimas iš GitHub: git pull, paketai, testai, grąžinimas nepavykus
  setup_wizard.py      Atsarginių kopijų ir Gmail nustatymas klausimais (nustatyti.bat)
  backup.py            Užšifruotos atsarginės kopijos (GitHub ar OneDrive) ir atkūrimas
jarvis.bat             Paleidžia viską (python -m jarvis.run)
install-shortcut.bat   JARVIS nuorodos su ikona: darbalaukis, Start meniu, Ctrl+Alt+J
windows/               Ikona ir nuorodų kūrimo skriptas
  cli.py               Tekstinis klientas testavimui
  voice/               Balso klientas: pažadinimas, atpažinimas, balsas
  tools/screen.py      Ekrano matymas („kas parašyta ekrane“)
  tools/routines.py    Rutinos („darbo režimas“, config/routines.json)
config/apps.json       Leidžiamų programų sąrašas
tests/                 Testai (pytest)
Dockerfile             Serveris debesyje (Railway, Fly.io ar kitur)
```

## Paleidimas (Windows)

1. Įdiekite Python 3.11 ar naujesnį.
2. Atsisiųskite repo ir įdiekite priklausomybes:
   ```powershell
   git clone https://github.com/Almintas/jarvis
   cd jarvis
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Nukopijuokite `.env.example` į `.env` ir užpildykite:
   - `JARVIS_BRAIN=pro` – tada įsitikinkite, kad Claude Code prisijungęs (`claude`, `/login`).
     Arba `JARVIS_BRAIN=api` ir `ANTHROPIC_API_KEY` – raktas iš [console.anthropic.com](https://console.anthropic.com).
   - `JARVIS_TOKEN` – sugeneruokite: `python -c "import secrets; print(secrets.token_urlsafe(32))"`
4. Paleiskite serverį:
   ```powershell
   python -m jarvis.server
   ```
5. Kitame lange išbandykite:
   ```powershell
   python -m jarvis.cli "paleisk Raid"
   ```
   Raid turėtų pasileisti, o Jarvis atsakyti lietuviškai. Be argumento `python -m jarvis.cli` veikia kaip pokalbis.

## Savaiminis atnaujinimas

Paleiskite Jarvį per **`jarvis.bat`** (dukart spustelėkite, `.\jarvis.bat` arba [JARVIS nuoroda](#paleidimas-vienu-paspaudimu)). Vienas langas „JARVIS - neuzdaryti“ paleidžia ir serverį, ir balso klientą (atskirai `python -m jarvis.server` / `jarvis.voice` leisti nebereikia), o jei kuris nulūžta, paleidžia iš naujo.

Kas minutę (`JARVIS_UPDATE_POLL`) Jarvis pažiūri, ar GitHub `main` šakoje yra nauja versija (pvz. ką tik sulietas PR). Radęs ją, laukia, kol tos versijos GitHub patikros (CI) praeis. Jei CI nepraeina, tos versijos nediegia ir praneša. Kai CI praeina (arba commit'ui patikrų nėra):

1. palaukia, kol baigs kalbėti (~10 s tylos), todėl sakinio ir pokalbio nenutraukia;
2. pasiima kodą (`git pull`, tik `main` šakoje), o jei pasikeitė `requirements*.txt`, įdiegia paketus;
3. paleidžia testus (jei įdiegtas `pytest`: `pip install -r requirements-dev.txt`);
4. perkrauna serverį ir balso klientą ir patikrina, ar naujas serveris atsako;
5. praneša balsu ir telefone, kas naujo: „Atsinaujinau: 1 naujas pakeitimas. Kas naujo: Kompiuteris: naujausias kanalo video.“ Jei pasikeitė ir telefono programėlė, telefonas iškart parodo pranešimą apie naują jos versiją.

Seną būdą (kas valandą, kai 2 min. nieko nedaro) grąžina `JARVIS_UPDATE_POLL=0`.

Jei testai nepraeina, paketai neįsidiegia ar naujas serveris nepasileidžia, Jarvis **grąžina ankstesnę versiją**, praneša apie tai ir tos versijos daugiau nebebando (bandys tik dar naujesnę). Jei laptope ranka pakeisti Jarvio failai ar esate kitoje šakoje, Jarvis nieko neliečia.

| Komanda | Kas vyksta |
|---|---|
| „Jarvis, atsinaujink“, „atnaujink save“, „ar yra Jarvio atnaujinimų“ | Patikrina iškart ir atsinaujina, kai baigsite kalbėti |
| „kokia tavo versija“ | Versija ir kada paskutinį kartą atsinaujino |

**Kad Jarvis pasileistų kartu su Windows**, paleiskite `install-shortcut.bat` ir į klausimą atsakykite `T` (žr. [Paleidimas vienu paspaudimu](#paleidimas-vienu-paspaudimu)). Atšaukti: `install-shortcut.bat -NoStartup` arba ištrinkite `Jarvis.lnk` iš `shell:startup` aplanko.

## Paleidimas vienu paspaudimu

Kad nereikėtų kaskart eiti į Jarvio aplanką, **vieną kartą** dukart spustelėkite **`install-shortcut.bat`**. Jis sukuria nuorodas su Jarvio (reaktoriaus) ikona:

- **darbalaukyje** – ikona *JARVIS*;
- **Start meniu** – paspauskite Windows klavišą ir parašykite „jarvis“. Ten dešiniu pelės mygtuku → *Prisegti prie užduočių juostos* arba *Prisegti prie Pradžios*;
- **klavišai Ctrl+Alt+J** – paleidžia Jarvį iš bet kur;
- jei norite (klausia), **kartu su Windows**.

Konsolės langas paleidžiamas sumažintas, matosi tik HUD. Jei Jarvis jau veikia, ta pati nuoroda (ar Ctrl+Alt+J) naujo Jarvio nepaleidžia, o tiesiog atidaro HUD langą. Kitus klavišus galima nurodyti taip: `install-shortcut.bat -Hotkey "CTRL+SHIFT+J"`. Nuorodas galima kurti iš naujo kiek norite (pvz. perkėlus Jarvio aplanką). Viskas be administratoriaus teisių.

## Atsarginės kopijos

Jarvis kasdien (`JARVIS_BACKUP_HOURS`, tik jei kas pasikeitė) išsaugo **užrašus, sąrašus, atmintį, priminimus, automatizacijas, televizoriaus raktą, veido ir balso atspaudus**, `config/*.json` ir `.env`. Viskas supakuojama ir **užšifruojama jūsų slaptažodžiu** (AES-256), tad net jei kas gautų failą, nieko neperskaitytų. Apsaugos nuotraukos ir atsisiųsti modeliai nekopijuojami. Nemokamai.

**Greičiausia: paleiskite `nustatyti.bat`.** Jis sugalvoja slaptažodį, atidaro užpildytą GitHub puslapį, padaro pirmą kopiją, patikrina, ar ją pavyksta iššifruoti, tada prijungia Gmail ir perkrauna Jarvį. GitHub rakto dažniausiai nereikia: naudojamas tas pats prisijungimas, kuriuo `git` atnaujina Jarvį.

Rankomis yra du būdai (galima abu):

**A. Privati GitHub saugykla (rekomenduoju: matosi visos ankstesnės versijos).**
1. [github.com/new](https://github.com/new): pavadinimas `jarvis-backup`, pažymėkite **Private**, *Create repository*.
2. [github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new): *Repository access → Only select repositories → jarvis-backup*, *Permissions → Contents → Read and write*, galiojimas – kiek norite (pvz. metai). Nukopijuokite raktą.
3. `.env` faile:
   ```
   JARVIS_BACKUP_PASSWORD=<sugalvotas ilgas slaptažodis>
   JARVIS_BACKUP_REPO=https://github.com/<jūsų vardas>/jarvis-backup
   JARVIS_BACKUP_TOKEN=<raktas>
   ```

**B. OneDrive aplankas** (Windows jau turi, 5 GB nemokamai): `.env` faile `JARVIS_BACKUP_DIR=%OneDrive%\Jarvis` ir `JARVIS_BACKUP_PASSWORD`. Laikomos paskutinės 30 kopijų.

**Slaptažodį užsirašykite kitur** (pvz. slaptažodžių tvarkyklėje telefone): be jo kopijos atkurti neįmanoma.

Perkraukite Jarvį ir sakykite „**padaryk atsarginę kopiją**“. „**Kada buvo atsarginė kopija?**“ pasako, kada paskutinė ir ar nebuvo klaidų. Jei kopija nepavyksta, Jarvis praneša (ne dažniau nei kartą per parą).

**Atkūrimas** (pvz. naujame kompiuteryje ar sugadinus failus). Uždarykite Jarvio langą ir Jarvio aplanke:

```powershell
python -m jarvis.backup list              # visos versijos
python -m jarvis.backup restore           # naujausia
python -m jarvis.backup restore 3f2a9c1   # konkreti versija iš sąrašo
python -m jarvis.backup restore --no-env  # neperrašyti .env
python -m jarvis.backup restore --file C:\kelias\jarvis-backup-20261214-0900.jrvb
```

Naujame kompiuteryje, kol dar nėra `.env`, Jarvis paklaus saugyklos adreso, rakto ir slaptažodžio. Prieš atkurdamas, esamus failus jis išsaugo į `backups/pre-restore-*.zip`, tad atkūrimą galima atšaukti. Kopiją dabar: `python -m jarvis.backup now`.

## Ekranas (HUD)

Jarvis turi animuotą švytintį apskritimą, kuris rodo, ką asistentas daro:

| Būsena | Spalva | Kas vyksta |
|---|---|---|
| Pasiruošęs | mėlyna | Lėtai sukasi žiedai, ramiai pulsuoja branduolys |
| Klausausi | žalsvai mėlyna | Jarvis įrašo jūsų komandą |
| Galvoju | gintarinė | Žiedai sukasi greičiau, bėga „radaro“ šviesa |
| Kalbu | šviesiai mėlyna | Spinduliai juda pagal kalbą, apačioje rodomas atsakymas |

Paleidus per `jarvis.bat`, HUD atsidaro pats atskirame Edge lange (be adreso juostos) ir slaptažodžio klausti nereikia. Kad neatsidarytų: `.env` faile `JARVIS_RUN_HUD=0`.

Rankiniu būdu: kai serveris veikia, atidarykite **http://127.0.0.1:8765/hud** ir įveskite `JARVIS_TOKEN` (išsaugomas tik toje naršyklėje). Komandas galima rašyti apačioje esančiame laukelyje.

Kaip atskirą langą be naršyklės juostų (Windows, Edge):

```powershell
start msedge --app=http://127.0.0.1:8765/hud
```

Lange spauskite **F11**, kad būtų per visą ekraną. Klavišai **1–4** parodo būsenas (patogu išbandyti). Be serverio išvaizdą galima pažiūrėti su `/hud#demo`.

### Skydeliai aplink apskritimą

Plačiame ekrane (nuo ~1000 px pločio) abiejose apskritimo pusėse rodomi skydeliai:

- **Kairėje:** laikrodis ir data, orai (dabar ir 3 dienos, Open-Meteo), kalendorius (šiandien–poryt), užrašai ir sąrašai.
- **Dešinėje:** kompiuterio būklė (CPU, RAM, temperatūros, diskai, baterija, Defender, atnaujinimai), įrenginiai (siurblys, televizorius, apsauga) su mygtukais *Valyti / Į bazę* ir *Įjungti / Išjungti*, mašina (kai telefonas jungėsi prie jos per Android Auto: būsena, kuras, rida, kelionė, kur pastatyta su nuoroda į žemėlapį).

Duomenys atsinaujina kas 20 sekundžių ir iškart po kiekvieno Jarvio atsakymo (pvz. pasakius „primink po 10 minučių…“). Spalva keičiasi kartu su apskritimo būsena. Klavišas **H** (arba užrašas *SKYDELIAI* viršuje) paslepia ar parodo skydelius; `/hud#nopanels` jų visai nerodo. Telefono programėlėje skydelių nėra. Kas neprijungta (kalendorius, siurblys, televizorius), skydelyje parašyta, ką nustatyti `.env` faile. Viskas nemokama: duomenys imami iš paties Jarvio serverio (`GET /hud/data`).

Būseną gali keisti ir kitos programos (pvz. būsimas balso klientas): `POST /state` su `{"state": "listening"}`. Galimos būsenos: `idle`, `listening`, `thinking`, `speaking`, `error`. HUD jas gauna per `GET /events` (Server-Sent Events).

## Raid: Plarium Play ar Steam?

`config/apps.json` numatytai paleidžia Raid per **Plarium Play**:

```
%LOCALAPPDATA%\PlariumPlay\PlariumPlay.exe --args -gameid=101 -tray-start
```

Tai ta pati komanda, kurią naudoja Raid nuoroda darbalaukyje. Jei jūsų kelias kitoks, dešiniu pelės mygtuku spustelėkite Raid nuorodą → *Properties* → *Target* ir nukopijuokite kelią į `command`.

Jei Raid įdiegtas per **Steam**, `raid` įrašą pakeiskite šiuo (jis yra faile po `_alternatives`):

```json
"raid": { "name": "Raid: Shadow Legends", "uri": "steam://rungameid/2333480" }
```

Uždaryti galima tik programas, kurių įraše yra `processes` (pvz. `"processes": ["Raid.exe"]`): Jarvis pirmiausia uždaro jas gražiai, o jei po 5 s dar veikia – priverstinai. Proceso pavadinimą rasite Task Manager → Details.

Naujas programas pridėkite tuo pačiu būdu: `command` (programa ir argumentai) arba `uri`. Pakeitus failą, serverį reikia perkrauti.

## Balsas

Viskas nemokama, be paskyrų ir API raktų:

| Dalis | Kas naudojama | Kur veikia |
|---|---|---|
| Pažadinimas | Su vaizdo plokšte: vien žodis **„Jarvis“** (Whisper nuolat atpažįsta frazes). Be jos: [openWakeWord](https://github.com/dscripka/openWakeWord) modelis „Hey Jarvis“ | jūsų kompiuteryje, be interneto |
| Kalbos atpažinimas | [Whisper](https://github.com/SYSTRAN/faster-whisper) `large-v3-turbo`, lietuvių kalba | jūsų kompiuteryje, be interneto |
| Atsakymo balsas | Microsoft Edge balsas `lt-LT-LeonasNeural` per [edge-tts](https://github.com/rany2/edge-tts), šiek tiek lėtesnis ir žemesnis | reikia interneto |

Su vaizdo plokšte (`JARVIS_WAKE=auto` arba `name`) tiesiog sakykite **„Jarvis, paleisk Raid“** vienu ypu: Jarvis reaguoja tik į frazes, kurios prasideda jo vardu (galima ir „Hey Jarvis, …“, „Labas, Jarvis“). Pasakius vien „Jarvis“, pasigirsta signalas ir jis laukia komandos. Kita kalba kambaryje ignoruojama ir niekur nesiunčiama.

Be vaizdo plokštės (`JARVIS_WAKE=hey`): sakote **„Hey Jarvis“** → pasigirsta trumpas signalas, HUD rodo *Klausausi* → sakote komandą, pvz. „paleisk Raid“ → *Galvoju* (Whisper atpažįsta, serveris vykdo arba klausia Claude) → *Kalbu* (Jarvis atsako balsu) → *Pasiruošęs*.

### Paleidimas

```powershell
.venv\Scripts\activate
pip install -r requirements-voice.txt
python -m jarvis.voice --say "Laba diena, pone. Visos sistemos veikia."   # išbandyti balsą
python -m jarvis.server        # pirmame lange (jei dar nepaleistas)
python -m jarvis.voice         # antrame lange
```

Pirmą kartą atsisiunčiamas Whisper modelis (~1,6 GB) ir pažadinimo modelis (keli MB), todėl pradžia užtrunka. Vėliau viskas kraunama iš disko.

- `python -m jarvis.voice --ptt` – be pažadinimo žodžio: paspaudžiate Enter ir kalbate. Patogu išbandyti atpažinimą.
- `python -m jarvis.voice --enroll` – įrašyti savo balsą, kad Jarvis reaguotų tik į jus (žr. [Natūralus pokalbis](#natūralus-pokalbis)).
- `python -m jarvis.voice --devices` – mikrofonų ir garsiakalbių sąrašas, jei reikia ne numatytojo (`JARVIS_MIC_DEVICE`, `JARVIS_SPEAKER_DEVICE` `.env` faile).

### Lietuviškas atpažinimo modelis

[agirdi](https://huggingface.co/sachmatkris/agirdi) (MIT) – tas pats Whisper `large-v3-turbo`, papildomai apmokytas lietuvių kalbai. Jis veikia kompiuteryje, nemokamai ir be interneto. Palyginimas RTX 3050 plokštėje (`tools/stt_bench.py`): visiškai teisingai suprastos 20 sintetiniu balsu įgarsintų komandų (be vardo „Jarvis“) ir klaidingi žodžiai tikrų žmonių įrašuose (FLEURS).

| Modelis | Švariai | Per muziką | Iš toliau | FLEURS klaidingi žodžiai | Trukmė |
|---|---|---|---|---|---|
| `large-v3-turbo` | 50 % | 55 % | 5 % | 24,1 % | 0,85 s |
| lietuviškas | 90 % | 90 % | 50 % | 12,5 % | 0,79 s |

Jarvis jį naudoja pats (`JARVIS_WHISPER_MODEL=auto`), jei randa aplanke `models/whisper-lt`. Įkelti (vieną kartą, atskiroje aplinkoje, kad Jarvio paketai nepasikeistų):

```powershell
py -m venv $env:TEMP\whisper-lt
& $env:TEMP\whisper-lt\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cpu
& $env:TEMP\whisper-lt\Scripts\pip install transformers ctranslate2
& $env:TEMP\whisper-lt\Scripts\ct2-transformers-converter --model sachmatkris/agirdi --output_dir models\whisper-lt --quantization float16
```

Tada į `models\whisper-lt` įdėkite `tokenizer.json` iš [openai/whisper-large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) ir `preprocessor_config.json` iš agirdi ir perkraukite Jarvis. Grįžti prie ankstesnio modelio: `.env` `JARVIS_WHISPER_MODEL=large-v3-turbo`. 

Vien „Jarvis“ iš toliau ar tariamą „Džarvis“ lietuviškas modelis dažnai užrašo kitu žodžiu. Todėl serveris, jei vaizdo plokštėje yra bent 1,5 GB laisvos atminties, laiko įkeltą ir įprastą `large-v3-turbo` (dar ~0,8 GB). Jis paklausiamas tik tada, kai laukiama vardo, o lietuviškas jo neišgirdo – ir kompiuteriui, ir telefono „Jarvis“ režimui. Komandas toliau užrašo lietuviškas modelis. Gyvam vertimui (kitoms kalboms) naudojamas įprastas modelis.

### Jei kas nors veikia ne taip

- **Nepabunda nuo „Hey Jarvis“** – `.env` sumažinkite `JARVIS_WAKE_THRESHOLD` (pvz. `0.35`). Jei pabunda be reikalo – padidinkite (`0.6`). Modelis išmokytas angliškai tarti „Hey Jarvis“; dažnai suveikia ir vien nuo „Jarvis“.
- **Per lėtai atpažįsta** – procesoriumi `large-v3-turbo` trumpai komandai užtrunka ~10–16 s. Su NVIDIA vaizdo plokšte – ~1 s:
  ```powershell
  pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
  ```
  ir `.env` nustatykite `JARVIS_WHISPER_DEVICE=cuda` (Jarvis pats randa šias bibliotekas). Be vaizdo plokštės: `JARVIS_WHISPER_BEAM=1` (~2 kartus greičiau) arba `JARVIS_WHISPER_MODEL=medium` / `small` (greičiau, bet prasčiau supranta lietuviškai).
- **Trumpi atsakymai** („Paleidžiu Raid, pone.“) įgarsinami iš anksto ir saugomi `cache/tts/`, todėl skamba iškart.
- **Nutraukia nebaigus sakinio** – padidinkite `JARVIS_SILENCE_MS` (numatyta `900`, pvz. `1300`). Jei sakinys baigiasi „ir“, „kad“, „ee“, Jarvis dar 3 s laukia tęsinio.
- **Nėra interneto** – atpažinimas veikia, bet balso nebus: atsakymas tik parodomas HUD ekrane.

Apie balsą: tikro filmo aktoriaus balso nekopijuojame (tai būtų svetimo žmogaus balso klonas). Vietoj to – savas balsas su ta pačia nuotaika: ramus, rafinuotas britų liokajus, ir „Jarvio“ stiliaus efektas (`JARVIS_VOICE_FX=jarvis`, `jarvis/voice/fx.py`): švarus, aiškus balsas, lengvas skaitmeninis dvigubinimas ir trumpas erdvus aidas. Efektas taikomas ir telefonui (`/speak`).

| `JARVIS_VOICE` | Balsas | Claude atsako |
|---|---|---|
| `jarvis` | **Google Gemini**: ramus britų liokajaus stilius, natūrali intonacija, lietuviškai. Reikia nemokamo `GEMINI_API_KEY` | lietuviškai |
| `jarvis-en` | tas pats Gemini balsas, britų anglų kalba | angliškai |
| `leonas` (numatyta) | Microsoft Edge, lietuviškas vyriškas, sulėtintas ir pažemintas | lietuviškai |
| `ryan` | Microsoft Edge, britų anglų vyriškas | angliškai |
| `thomas` | Microsoft Edge, britų anglų vyriškas, žemesnis | angliškai |

**Kaip gauti panašiausią į filmą balsą:**

1. Nemokamas raktas: [aistudio.google.com/apikey](https://aistudio.google.com/apikey) → `.env` `GEMINI_API_KEY=AIza...` (tą patį raktą galite įvesti ir telefone).
2. `python -m jarvis.voice --samples` – Jarvis ta pačia fraze prakalba visais balsais (Edge ir 5 paruoštais Gemini balsais), failai išsaugomi `cache/voice-samples/`.
3. Dar geriau – savas originalus balsas: `python -m jarvis.voice --design-voice`. Gemini pagal aprašymą sukuria 3 britų liokajus (baritonas ~45 m., tenoras ~35 m., vyresnis ~60 m.), kiekvienas prakalba angliškai ir lietuviškai, jūs pasirenkate numerį. Balsas išsaugomas `data/gemini_voice.txt`.
4. `.env`: `JARVIS_VOICE=jarvis` (arba `jarvis-en`), perkraukite Jarvis.

Gemini balsui reikia AI Studio rakto. Nemokamame plane tik 10 įgarsinimų per dieną, todėl verta įjungti mokėjimą (Tier 1, užtenka kelių eurų kredito) – tada limito praktiškai nėra. Modelis: `.env` `JARVIS_GEMINI_TTS_MODEL=flash` (numatytas, greitas), `lite` (pigiausias) arba `pro` (lėtesnis); paklausyti visų ta pačia fraze – `python -m jarvis.voice --compare-tts`. Lietuviškai Jarvis prašomas tarti kaip gimtakalbis, be angliško akcento, o keistai tariamus žodžius (pvz. „Raid“ → „Reid“, „YouTube“ → „Jutūb“) prieš įgarsinimą pakeičia tarimo žodynas; savus pakeitimus įrašykite į `data/tarimas.json`, pvz. `{"Raid": "Reid"}`. Jei Gemini neatsako (nėra interneto, baigėsi limitas), Jarvis kalba atsarginiu Edge balsu (Leonas / Ryan). Telefonas Gemini balso nustatymus (raktą, balsą, modelį, stilių ir efektą) pasiima iš kompiuterio pats (`GET /voice/phone`, per Tailscale su slaptažodžiu), todėl ir išjungus kompiuterį kalba lygiai tuo pačiu balsu tiesiai per Gemini. Dažnos frazės („Minutėlę.“ ir kt.) įgarsinamos iš anksto, o tai, ką kompiuteris jau buvo pasakęs, groja iš telefono talpyklos be laukimo. Jei kompiuteris kalba Edge balsu, telefone galima įvesti savo Gemini raktą ir **Jarvio balsą** (pvz. `Charon` arba `voice_...`).

Pakeitus `.env`, perkraukite serverį ir balso klientą. Išbandyti: `python -m jarvis.voice --say "Labas vakaras."`. Su angliškais balsais greitieji atsakymai („Paleidžiu Raid.“) kol kas lieka lietuviški. Pažadinimo modelio licencija CC BY-NC-SA 4.0 (asmeniniam naudojimui tinka).

## Natūralus pokalbis

### Pokalbis be pažadinimo

Atsakęs Jarvis dar **6 sekundes klausosi** (HUD rodo *Klausausi*), todėl pokalbį galima tęsti nesakant „Jarvis“:

> „Jarvis, koks rytoj oras?“ → „Rytoj 3 laipsniai, lis.“ → „O poryt?“ → „Poryt saulėta.“ → „Ačiū.“

- „Ačiū“, „viskas“, „gerai“, „nieko“ pokalbį baigia iškart (be atsakymo, tik tylus signalas).
- Jei nieko nesakote, Jarvis tyliai grįžta laukti „Jarvis“.
- Trukmė: `JARVIS_FOLLOWUP_S` `.env` faile (`0` – išjungta). Telefone: ⚙ → **Pokalbis be pažadinimo**.

### Pertraukimas kalbant

Kol Jarvis kalba, jį galima pertraukti, nelaukiant, kol baigs:

> „Jarvis, papasakok apie orus savaitei.“ → „Pirmadienį bus debesuota, antradienį…“ → **„Jarvis, užteks.“** → Jarvis nutyla.
>
> „…antradienį lis, trečiadienį…“ → **„Jarvis, o savaitgalį?“** → Jarvis nutyla ir atsako apie savaitgalį.

- **„Jarvis, užteks“**, „Jarvis, gana“, „Jarvis, tylėk“, „Jarvis, ačiū“ – nutyla ir baigia pokalbį.
- **„Jarvis, …“ su nauja komanda** – nutyla ir vykdo naują komandą; po atsakymo pokalbis tęsiasi kaip įprasta.
- **Tik „Jarvis“** – nutyla, pyptelėja ir laukia komandos.
- Pertraukti galima atsakymus ir priminimus. „Galvoju.“ ir gyvo vertimo nepertraukiama.
- Kodėl reikia vardo: kompiuterio mikrofonas girdi ir patį Jarvį, todėl be vardo jis pertrauktų pats save.
  Kad nepertrauktų televizorius, vardas tikrinamas dar kartą be Whisper užuominos (kaip ir pažadinant), o jei
  Jarvio atsakyme pačiame yra žodis „Jarvis“, to atsakymo pertraukti negalima.
- „Jarvis“ režime (vaizdo plokštė) kalbant Whisper kas ~0,8 s atpažįsta paskutines 3 s garso; „Hey Jarvis“
  režime (procesorius) klausosi „Hey Jarvis“ modelis.
- Išjungti: `JARVIS_BARGE_IN=0` `.env` faile.
- **Telefone**: kol Jarvis kalba, sakykite **„Hey Jarvis“** – jis nutyla, pyptelėja ir klausosi komandos be vardo
  (tyla ar „užteks“ – pabaiga). Klausosi telefono „Hey Jarvis“ modelis, abiem pažadinimo režimais ir be kompiuterio.
  Išjungti: ⚙ → **Pertraukti kalbant**.

### Reaguoja tik į jūsų balsą

Įrašykite savo balsą vieną kartą (~1 min.: perskaitote 6 sakinius):

```powershell
pip install -r requirements-voice.txt
python -m jarvis.voice --enroll
```

Tada perkraukite Jarvis. Kiekviena frazė palyginama su jūsų balso atspaudu, ir televizorius, radijas ar svečiai Jarvis nebepažadina (taip pat ir per telefoną, kai jis siunčia frazes kompiuteriui). Viskas veikia jūsų kompiuteryje, nemokamai ir be interneto: [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) su CAM++ modeliu (~30 MB, atsisiunčiamas pirmą kartą į `models/`). Balso atspaudas saugomas `data/voiceprint.npy` ir į GitHub nekeliamas.

- **Jarvis kartais neišgirsta jūsų** (pvz. kalbant iš kito kambario ar per telefoną) – `.env` sumažinkite `JARVIS_SPEAKER_THRESHOLD` (pvz. `0.35`). **Reaguoja į kitus** – padidinkite (`0.55`). Žurnale matyti kiekvienos frazės panašumas („Balsas: 0.62 (riba 0.45)“).
- Iš naujo įrašyti: vėl `--enroll`. Išjungti: `JARVIS_SPEAKER_CHECK=0` arba ištrinkite `data/voiceprint.npy`.
- Telefonas be kompiuterio balso netikrina.

### Vertėjas

| Komanda (veikia be AI) | Kas vyksta |
|---|---|
| „kaip angliškai labas rytas“, „kaip bus vokiškai ačiū“ | Ištaria vertimą tos kalbos balsu |
| „išversk į ispanų kalbą: kur yra stotis?“, „kaip bus labanakt itališkai“ | Tas pats |
| „ką reiškia gemütlich“, „išversk thank you very much“ | Verčia į lietuvių |
| „vertimo režimas“, „būk mano vertėjas vokiečių kalba“ | **Gyvas vertimas**: ką sakote lietuviškai, Jarvis pasako angliškai (ar vokiškai), o ką pašnekovas sako savo kalba, pasako lietuviškai |
| „baik vertimą“ | Baigia gyvą vertimą (baigiasi ir po 5 min. tylos) |

Kalbos: anglų, vokiečių, rusų, lenkų, prancūzų, ispanų, italų, portugalų, olandų, latvių, estų, suomių, švedų, norvegų, danų, čekų, ukrainiečių, turkų, japonų, kinų. Verčia nemokamai ir be rakto Google Translate (jam neveikiant – MyMemory, o jei ir tas nepasiekiamas, išverčia Claude). Vertimą taria tos kalbos Edge balsas (pvz. anglų – britas „Ryan“). Gyvo vertimo metu Whisper renkasi tik tarp lietuvių ir pasirinktos kalbos, todėl nesupainioja, kas kalba. Balsas vertimo metu netikrinamas (pašnekovas kalba kitu balsu). Telefone gyvas vertimas veikia, kai įjungtas kompiuteris, o „kaip angliškai ...“ – ir be jo.

## Automatizacijos

Jarvis pats atlieka veiksmus, kai išeini iš namų, grįžti arba nustatytu laiku. Viskas nemokama ir veikia jūsų kompiuteryje.

| Pasakykite | Kas vyksta |
|---|---|
| „kai išeinu iš namų, įjunk siurblį“ | Išėjus siurblys pradeda valyti (ne dažniau kaip kartą per dieną) |
| „kai grįžtu namo, įjunk televizorių“ | Grįžus įsijungia televizorius |
| „kasdien 22:00 pasiūlyk nakties režimą“ | 22:00 Jarvis paklausia „Gal įjungti nakties režimą?“; atsakius „taip“ įjungia |
| „kiekvieną penktadienį 18 val paleisk siurblį“, „darbo dienomis 7:30 pasakyk labas rytas“ | Pasirinktomis dienomis |
| „savaitgaliais 9 ryto primink išgerti vaistus“ | Pasikartojantis priminimas |
| „kokios automatizacijos“ | Išvardina visas |
| „išjunk automatizaciją apie siurblį“, „įjunk automatizaciją siurblys“, „ištrink automatizaciją siurblys“ | Išjungia, vėl įjungia, ištrina |
| „ar aš namie“ | Ką Jarvis žino iš telefono |

Po komandos galima sakyti bet kurią Jarvio komandą („įjunk siurblį“, „išjunk televizorių“, „nakties režimas“, „poilsio režimas“). „Pasiūlyk“ / „paklausk ar“ – Jarvis pirma paklausia ir vykdo tik po „taip“. Sudėtingesnius prašymus („kai grįšiu, pirmiausia įjunk televizorių“) supranta Claude per įrankį `automation`.

**Kaip Jarvis žino, kad išėjai.** Jarvis programėlė telefone kas minutę patikrina, ar telefonas namų Wi-Fi tinkle: ar tame tinkle atsiliepia jūsų siurblys ar televizorius. Vietos (GPS) leidimo nereikia. Išėjimas užskaitomas tik po 5 minučių be namų Wi-Fi (`JARVIS_LEAVE_AFTER`), todėl trumpas Wi-Fi dingimas siurblio nepaleidžia. Grįžimas – iškart. Reikia, kad:
- telefone veiktų Jarvis klausymas ir Tailscale (programėlė praneša kompiuteriui per Tailscale ir iš mobiliojo interneto);
- kompiuteris būtų įjungtas ir prie jo prijungtas siurblys arba televizorius (iš jų adresų telefonas atpažįsta namų tinklą);
- programėlės nustatymuose įjungta „Pranešti kompiuteriui, kai išeinu iš namų ir grįžtu“ (numatyta įjungta).

**Pasiūlymai** („Gal įjungti nakties režimą?“) pasakomi kompiuteryje: atsakyti galima iš karto, be „Jarvis“. Telefone ateina pranešimas su mygtukais **Taip** ir **Ne**. Pasiūlymas galioja 15 minučių.

**Failas `config/automations.json`.** Ten jau yra dvi taisyklės: siurblys išėjus (tik 8–21 val., kartą per dieną) ir nakties režimo pasiūlymas 22:00. Jas galima pakeisti, išjungti (`"enabled": false`) arba pridėti savo:

```json
{
  "id": "tv_grizus",
  "name": "Televizorius grįžus",
  "when": {"event": "arrive_home"},
  "only": {"between": ["17:00", "23:00"]},
  "do": [{"command": "įjunk televizorių"}, {"say": "Su grįžimu."}]
}
```

`when`: `{"event": "leave_home"}`, `{"event": "arrive_home"}` arba `{"time": "22:00", "days": "darbo dienomis"}` (`kasdien`, `savaitgaliais`, `["pirmadienis", "penktadienis"]`). `do`: `{"command": "..."}`, `{"ask": "Klausimas?", "command": "..."}` arba `{"say": "..."}`. `only` (nebūtina): `between` – tik šiuo paros metu, `once_a_day` – kartą per dieną. Pakeitus failą, serverį reikia perkrauti. Balsu sukurtos taisyklės saugomos `data/automations.json`. Kiekvienas įvykdymas rašomas į žurnalą, o rezultatas ateina į telefoną („Išėjai iš namų. Siurbikas pradeda valyti.“).

## Valdymas iš bet kur

Siurblį ir televizorių galima valdyti ir ne namie: telefonas siunčia komandą kompiuteriui per Tailscale, o kompiuteris ją įvykdo namų tinkle. Nieko papildomai nustatyti nereikia, jei telefonas jau jungiasi prie kompiuterio (žr. [android/README.md](android/README.md)).

- **Balsu**: „Jarvis, įjunk siurblį“ veikia ir kelionėje, kaip namie.
- **Mygtukais**: pagrindiniame programėlės ekrane yra **Siurbti**, **Siurblys į bazę**, **TV įjungti**, **TV išjungti** (rodomi, kai siurblys ar televizorius prijungti). Patogu, kai garsiai kalbėti nepatogu.
- **Iš bet kurios programos ar skripto**: `POST /home/vacuum {"action": "start"}`, `POST /home/tv {"action": "off"}`.

Kompiuteris turi būti įjungtas (ne užmigęs). Jei jis išjungtas, telefonas namie siurblį ir televizorių valdo pats, o ne namie pasako, kad be kompiuterio negali, užuot ilgai bandęs prisijungti. Kad kompiuteris neužmigtų, kol esate išvykę: *Parametrai → Sistema → Maitinimas → Ekranas ir miego režimas → Užmigdyti: niekada* (kai įjungtas į elektros tinklą).

## Serveris debesyje (veikia išjungus kompiuterį)

Jarvio branduolį galima paleisti ir serveryje internete. Tada išjungus kompiuterį telefonas vis tiek kalbasi su tikru Jarviu: Claude, ta pati atmintis, užrašai ir pirkinių sąrašai, priminimai, orai, kalendorius ir paštas. Kompiuterio valdyti (programų, langų, ekrano) debesis negali, o siurblį ir televizorių namie valdo pats telefonas, kaip ir anksčiau.

| Kas | Kompiuteris įjungtas | Kompiuteris išjungtas, debesis veikia |
|---|---|---|
| Klausimai, paieška internete | kompiuteris | debesis (Claude) |
| Atmintis, užrašai, sąrašai | kompiuteris | debesis; vėliau automatiškai persikelia į kompiuterį |
| Priminimai | sako kompiuteris | debesis atsiunčia į telefoną |
| Programos, langai, ekranas | kompiuteris | negalima („kompiuteris išjungtas“) |
| Siurblys, televizorius | kompiuteris | telefonas namų Wi-Fi |
| Home Assistant | kompiuteris | debesis, jei HA pasiekiamas iš interneto (pvz. Nabu Casa) |
| Automatizacijos | kompiuteris | neveikia |

**Kaip veikia sinchronizacija.** Kompiuteris kas minutę pasiima iš debesies, kas ten pasikeitė (pvz. telefonas be kompiuterio įsiminė faktą ar papildė pirkinių sąrašą), pritaiko sau ir nusiunčia debesiui savo atmintį, užrašus ir priminimus. Kol kompiuteris įjungtas, priminimus sako jis, o debesis tyli, todėl niekas nepasakoma du kartus. Kompiuteriui išsijungus (3 min. be ryšio), priminimus į telefoną siunčia debesis.

### Paleidimas

Repozitorijoje yra `Dockerfile` ir `railway.json`, todėl tinka bet kuri Docker platforma (Railway, Fly.io, savas serveris). Reikia nuolatinio disko, prijungto prie `/data` (ten atmintis, užrašai, priminimai ir žurnalas).

1. Sukurkite paslaugą iš šios GitHub repozitorijos ir prijunkite diską (volume) prie `/data`.
2. Nustatykite kintamuosius:
   - `JARVIS_TOKEN` – tas pats slaptažodis kaip kompiuterio `.env` faile;
   - Claude: `CLAUDE_CODE_OAUTH_TOKEN` (jūsų Claude Pro/Max planas, nemokamai: kompiuteryje paleiskite `claude setup-token` ir nukopijuokite raktą) **arba** `JARVIS_BRAIN=api` ir `ANTHROPIC_API_KEY`;
   - nebūtina: `JARVIS_HA_URL` ir `JARVIS_HA_TOKEN` (tik jei Home Assistant pasiekiamas iš interneto), `JARVIS_CITY`, `JARVIS_CALENDAR_ICS`, `JARVIS_GMAIL_ADDRESS`, `JARVIS_GMAIL_APP_PASSWORD`, `JARVIS_NTFY_TOPIC` – kaip kompiuteryje.
   `JARVIS_ROLE=cloud`, laiko juosta (Vilnius) ir prievadas jau nustatyti `Dockerfile`.
3. Įjunkite viešą HTTPS adresą (Railway: *Settings → Networking → Generate Domain*), pvz. `https://jarvis.up.railway.app`. Kiekviena užklausa vis tiek reikalauja slaptažodžio.
4. Kompiuterio `.env` faile įrašykite `JARVIS_CLOUD_URL=https://jarvis.up.railway.app` ir perkraukite Jarvį: prasidės sinchronizacija.
5. Telefone: ⚙ → **Jarvis debesyje** → tas pats adresas → **Išsaugoti ir patikrinti**.

Kaina: Railway Hobby planas apie 5 $ per mėnesį (jame jau įskaičiuota 5 $ naudojimo; Jarvis serveris telpa į tai). Claude per Pro planą papildomai nekainuoja.

Saugumas: debesies serveryje nėra jokių kompiuterio valdymo įrankių, jis neturi prieigos prie jūsų kompiuterio ar namų tinklo. Slaptažodis lyginamas kaip ir kompiuteryje, `/docs` išjungtas, adresas tik HTTPS (`JARVIS_CLOUD_URL` su `http://` atmetamas).

## Telefonas (Android)

Samsung S25 programėlė fone klausosi „Hey Jarvis“ ir siunčia komandas šiam serveriui per Tailscale. Diegimas ir nustatymai: [android/README.md](android/README.md).

## API

Visos užklausos privalo turėti antraštę `Authorization: Bearer <JARVIS_TOKEN>`, kitaip grąžinama 401 (ir bandymas užrašomas žurnale).

| Metodas | Kelias | Ką daro |
|---|---|---|
| `POST` | `/command` | `{"text": "paleisk Raid"}` → `{"reply": "...", "actions": [...]}` (vertimui dar `lang`, gyvam vertimui `interpret`) |
| `POST` | `/voice` | Įrašas (`Content-Type: audio/wav`, WAV 16 kHz mono 16-bit, iki 4 MB) → `{"text": "atpažinta", "reply": "...", "actions": [...]}` |
| `POST` | `/speak` | `{"text": "...", "lang": "en"}` → MP3 (`audio/mpeg`) su Jarvis balsu (`lang` – vertimas tos kalbos balsu) |
| `POST` | `/hear` | Frazė (WAV) → `{"text", "addressed", "command", "owner"}`: ar ji skirta Jarvis ir ar kalbėjo savininkas; `?follow_up=1` – pokalbio tęsinys be „Jarvis“ |
| `POST` | `/second-ear` | Frazė (WAV) → `{"heard"}`: ką girdi įprastas Whisper, jei ji prasideda „Jarvis“ (kitaip `null`). `DELETE` atlaisvina modelį |
| `POST` | `/translate` | `{"text": "labas", "to": "en"}` → `{"text": "hello", "lang": "en", "source": "lt"}` |
| `POST` | `/interpret?to=en` | Gyvas vertimas: frazė (WAV) → `{"heard", "source", "text", "lang", "stop"}` |
| `GET` | `/announcements?after=0` | Priminimai ir rytinė santrauka ištarti: `{"last_id": 5, "items": [{"id": 5, "text": "Primenu: ..."}]}` |
| `POST` | `/notify` | `{"text": "Build baigtas."}` → Jarvis pasako ir parodo telefone (`kind` nebūtina, numatyta `job`) |
| `GET` | `/notes` | Užrašai ir sąrašai: `{"version": 3, "notes": [...], "lists": [{"name": "pirkinių", "items": [{"text": "pienas", "done": false}]}]}` |
| `POST` | `/notes/ops` | Telefono pakeitimai: `{"ops": [{"op": "list_check", "list": "pirkinių", "text": "pienas", "done": true}]}` → nauja būsena |
| `GET` | `/memory` | Ką Jarvis įsiminė apie vartotoją: `{"facts": ["Mėgsta Imagine Dragons"], "groups": {"person": [], "habit": [], "like": ["Mėgsta Imagine Dragons"], "other": []}}` (telefono AI juos žino ir be kompiuterio) |
| `GET` | `/habits` | Pastebėti įpročiai ir ar Jarvis pats siūlo: `{"enabled": true, "habits": [{"phrase": "įjunk televizorių", "at": "19:35", "days": 5, "when": "workdays", "muted": false}]}` |
| `POST` | `/memory` | Telefone be kompiuterio įsiminti ir pamiršti faktai: `{"add": [...], "forget": [...]}` → `{"facts": [...]}` |
| `GET` | `/pc/health?what=all` | Kompiuterio būklė tekstu (`all`, `disk`, `temperature`, `battery`, `updates`) |
| `POST` | `/home/vacuum`, `/home/tv` | Siurblys ar televizorius iš bet kur: `{"action": "start"}` (siurblys: `start`, `stop`, `pause`, `dock`, `status`; televizorius: `on`, `off`, `volume_up` ir kt., `value`, `amount`) → `{"ok": true, "text": "..."}` |
| `POST` | `/presence` | Telefonas praneša, ar jis namų Wi-Fi: `{"home": false}` → `{"home": true, "leaving": true}` |
| `GET` | `/automations` | Automatizacijos ir ar žmogus namie |
| `POST` | `/automations/{id}/enabled` | Įjungti / išjungti automatizaciją (`{"enabled": false}`) |
| `POST` | `/automations/{id}/run` | Paleisti automatizaciją dabar |
| `DELETE` | `/reminders/{id}` | Atšaukti priminimą |
| `GET` | `/panel` | Telefono valdymo skydelis: įrenginiai, kompiuteris, apsauga, automatizacijos, visi priminimai, užrašai |
| `POST` | `/automations/offers/<id>` | Atsakymas į pasiūlymą („Gal įjungti nakties režimą?“): `{"accept": true}` → `{"text": "..."}` |
| `GET` | `/security` | Apsaugos būsena ir įvykiai su nuotraukų adresais |
| `POST` | `/security/arm`, `/security/disarm` | Įjungti / išjungti apsaugą |
| `GET` | `/security/photos/<vardas>.jpg` | Apsaugos nuotrauka (JPEG) |
| `GET` | `/health` | Patikrina, ar serveris veikia |
| `GET` | `/sync/pull` | Tik debesyje: kas pasikeitė nuo paskutinės kompiuterio būsenos (`{"hash", "changes"}`) |
| `POST` | `/sync/push` | Tik debesyje: kompiuterio būsena `{"state", "if_hash"}`; 409 – debesyje yra naujų pakeitimų |
| `GET` | `/activity` | Ar Jarvis dabar užsiėmęs: `{"busy": false, "idle_s": 312.5}` (prižiūrėtojas neperkrauna vidury pokalbio) |
| `GET` | `/log?n=50` | Paskutiniai žurnalo įrašai |
| `GET` | `/hud` | Ekrano puslapis (vienintelis be slaptažodžio, slaptažodį klausia pats) |
| `GET` | `/events` | Būsenų srautas HUD langui |
| `GET` | `/hud/data` | Skydelių duomenys: orai, kalendorius, priminimai, užrašai, kompiuteris, įrenginiai |
| `GET`/`POST` | `/state` | Dabartinė būsena / pakeisti būseną (`duration_ms` – kiek truks įgarsinimas) |

## Saugumas

- **Slaptažodis kiekvienai užklausai**, net `/health`. Lyginamas pastovaus laiko funkcija. Serveris nepasileidžia, jei `JARVIS_TOKEN` trumpesnis nei 24 simboliai. `/docs` išjungtas.
- **Pasiekiamas tik iš šio kompiuterio** (`JARVIS_HOST=127.0.0.1`). Telefono prijungimui (4 etapas) bus naudojamas Tailscale adresas, o ne `0.0.0.0`.
- **Leidžiamų programų sąrašas.** Claude negali perduoti kelio ar komandos: įrankio schema leidžia tik programų ID iš `config/apps.json` (`enum` + `strict`), o serveris dar kartą patikrina. Programos paleidžiamos be komandinės eilutės (`shell=False`).
- **Tikras Claude tool use**, ne tekstinės žymės.
- **Pro režime** Claude Code paleidžiamas tik su paieška internete (`tools=["WebSearch"]`, nieko nekeičia kompiuteryje), be vartotojo/projekto nustatymų, tuščiame aplanke, o kiekvienas įrankio kvietimas dar patikrinamas (`can_use_tool`): leidžiami tik `launch_app`, `close_app` ir `WebSearch`. Bash, failų skaitymas ir rašymas, WebFetch – uždrausti.
- **Uždaryti** galima tik `processes` lauke išvardintus procesus (tik `.exe` pavadinimai, be kelių), Claude renkasi tik programos ID.
- **Raktai tik `.env` faile**, kuris įrašytas į `.gitignore`.
- **Žurnalas**: kiekviena komanda, įrankio iškvietimas, atsakymas ir nepavykęs prisijungimas rašomas į `logs/actions.jsonl`.
- Įrankių ciklas apribotas iki 5 kartų vienai komandai.

Modelis: `claude-opus-5-6` (Claude plano režime) arba `claude-opus-5-5` (API režime); keičiamas per `JARVIS_MODEL`. API režime, jei Claude atsisako atsakyti, API automatiškai pabando atsarginį modelį (`fallbacks: "default"`).

## Testai

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

Testai nekviečia tikro Claude API ir nepaleidžia programų.
