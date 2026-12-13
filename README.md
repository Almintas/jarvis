# Jarvis

Asmeninis balso asistentas, kurio „smegenys“ yra Claude. Veikia Windows nešiojamajame kompiuteryje, vėliau bus valdomas ir iš Samsung S25 telefono.

Šiuo metu atlikti **1 ir 2 etapai**: FastAPI serveris su slaptažodžiu ir veiksmų žurnalu, bei pirmas įrankis `launch_app`, kuriuo Claude (per tikrą tool use) paleidžia programas iš leidžiamų programų sąrašo, pvz., Raid: Shadow Legends.

## Kaip Jarvis supranta komandas

1. **Žinomos komandos be AI.** „paleisk Raid“, „Jarvis, įjunk raidą“, „atidaryk Raid“ atpažįstamos pagal žodžius (`jarvis/router.py`) ir vykdomos iškart: nemokamai, be interneto. Atpažįstama tik forma „veiksmažodis + programa“, žodžiai imami iš `aliases` lauko `config/apps.json`.
2. **Visa kita – Claude.** Kaip jungtis, nustato `JARVIS_BRAIN` `.env` faile:
   - `pro` (numatyta) – per jūsų Claude Pro/Max planą su [Claude Agent SDK](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan). API kreditų nereikia, naudojami plano limitai. Reikia įdiegto Claude Code ir prisijungimo (`claude` → `/login`). Claude Code įrankiai (Bash, failai) išjungti: Claude mato tik `launch_app`.
   - `api` – per Anthropic API su `ANTHROPIC_API_KEY` (mokama pagal sunaudojimą).

## Struktūra

```
jarvis/
  server.py            FastAPI serveris (slaptažodis kiekvienai užklausai)
  hud.py               Ekrano būsenos ir jų siuntimas (/events)
  static/hud.html      Animuotas Jarvis apskritimas
  brain.py             Claude API su tool use
  tools/launch_app.py  Įrankis launch_app ir leidžiamų programų sąrašas
  action_log.py        Veiksmų žurnalas (logs/actions.jsonl)
  config.py            Nustatymai iš .env
  cli.py               Tekstinis klientas testavimui
config/apps.json       Leidžiamų programų sąrašas
tests/                 Testai (pytest)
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

## Ekranas (HUD)

Jarvis turi animuotą švytintį apskritimą, kuris rodo, ką asistentas daro:

| Būsena | Spalva | Kas vyksta |
|---|---|---|
| Pasiruošęs | mėlyna | Lėtai sukasi žiedai, ramiai pulsuoja branduolys |
| Klausausi | žalsvai mėlyna | Spinduliai reaguoja į balsą (bus su balso etapu) |
| Galvoju | gintarinė | Žiedai sukasi greičiau, bėga „radaro“ šviesa |
| Kalbu | šviesiai mėlyna | Spinduliai juda pagal kalbą, apačioje rodomas atsakymas |

Kai serveris veikia, atidarykite **http://127.0.0.1:8765/hud** ir įveskite `JARVIS_TOKEN` (išsaugomas tik toje naršyklėje). Komandas galima rašyti apačioje esančiame laukelyje.

Kaip atskirą langą be naršyklės juostų (Windows, Edge):

```powershell
start msedge --app=http://127.0.0.1:8765/hud
```

Lange spauskite **F11**, kad būtų per visą ekraną. Klavišai **1–4** parodo būsenas (patogu išbandyti). Be serverio išvaizdą galima pažiūrėti su `/hud#demo`.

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

Naujas programas pridėkite tuo pačiu būdu: `command` (programa ir argumentai) arba `uri`. Pakeitus failą, serverį reikia perkrauti.

## API

Visos užklausos privalo turėti antraštę `Authorization: Bearer <JARVIS_TOKEN>`, kitaip grąžinama 401 (ir bandymas užrašomas žurnale).

| Metodas | Kelias | Ką daro |
|---|---|---|
| `POST` | `/command` | `{"text": "paleisk Raid"}` → `{"reply": "...", "actions": [...]}` |
| `GET` | `/health` | Patikrina, ar serveris veikia |
| `GET` | `/log?n=50` | Paskutiniai žurnalo įrašai |
| `GET` | `/hud` | Ekrano puslapis (vienintelis be slaptažodžio, slaptažodį klausia pats) |
| `GET` | `/events` | Būsenų srautas HUD langui |
| `GET`/`POST` | `/state` | Dabartinė būsena / pakeisti būseną |

## Saugumas

- **Slaptažodis kiekvienai užklausai**, net `/health`. Lyginamas pastovaus laiko funkcija. Serveris nepasileidžia, jei `JARVIS_TOKEN` trumpesnis nei 24 simboliai. `/docs` išjungtas.
- **Pasiekiamas tik iš šio kompiuterio** (`JARVIS_HOST=127.0.0.1`). Telefono prijungimui (4 etapas) bus naudojamas Tailscale adresas, o ne `0.0.0.0`.
- **Leidžiamų programų sąrašas.** Claude negali perduoti kelio ar komandos: įrankio schema leidžia tik programų ID iš `config/apps.json` (`enum` + `strict`), o serveris dar kartą patikrina. Programos paleidžiamos be komandinės eilutės (`shell=False`).
- **Tikras Claude tool use**, ne tekstinės žymės.
- **Pro režime** Claude Code paleidžiamas be jokių savo įrankių (`tools=[]`), be vartotojo/projekto nustatymų, tuščiame aplanke, o kiekvienas įrankio kvietimas dar patikrinamas (`can_use_tool`): leidžiamas tik `launch_app`.
- **Raktai tik `.env` faile**, kuris įrašytas į `.gitignore`.
- **Žurnalas**: kiekviena komanda, įrankio iškvietimas, atsakymas ir nepavykęs prisijungimas rašomas į `logs/actions.jsonl`.
- Įrankių ciklas apribotas iki 5 kartų vienai komandai.

Modelis: `claude-opus-5-5` (keičiamas per `JARVIS_MODEL`). API režime, jei Claude atsisako atsakyti, API automatiškai pabando atsarginį modelį (`fallbacks: "default"`).

## Testai

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

Testai nekviečia tikro Claude API ir nepaleidžia programų.
