# Jarvis

Asmeninis balso asistentas, kurio „smegenys“ yra Claude. Veikia Windows nešiojamajame kompiuteryje, vėliau bus valdomas ir iš Samsung S25 telefono.

Šiuo metu atlikti **1 ir 2 etapai**: FastAPI serveris su slaptažodžiu ir veiksmų žurnalu, bei pirmas įrankis `launch_app`, kuriuo Claude (per tikrą tool use) paleidžia programas iš leidžiamų programų sąrašo, pvz., Raid: Shadow Legends.

## Struktūra

```
jarvis/
  server.py            FastAPI serveris (slaptažodis kiekvienai užklausai)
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
   - `ANTHROPIC_API_KEY` – raktas iš [console.anthropic.com](https://console.anthropic.com).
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

## Saugumas

- **Slaptažodis kiekvienai užklausai**, net `/health`. Lyginamas pastovaus laiko funkcija. Serveris nepasileidžia, jei `JARVIS_TOKEN` trumpesnis nei 24 simboliai. `/docs` išjungtas.
- **Pasiekiamas tik iš šio kompiuterio** (`JARVIS_HOST=127.0.0.1`). Telefono prijungimui (4 etapas) bus naudojamas Tailscale adresas, o ne `0.0.0.0`.
- **Leidžiamų programų sąrašas.** Claude negali perduoti kelio ar komandos: įrankio schema leidžia tik programų ID iš `config/apps.json` (`enum` + `strict`), o serveris dar kartą patikrina. Programos paleidžiamos be komandinės eilutės (`shell=False`).
- **Tikras Claude tool use**, ne tekstinės žymės.
- **Raktai tik `.env` faile**, kuris įrašytas į `.gitignore`.
- **Žurnalas**: kiekviena komanda, įrankio iškvietimas, atsakymas ir nepavykęs prisijungimas rašomas į `logs/actions.jsonl`.
- Įrankių ciklas apribotas iki 5 kartų vienai komandai.

Modelis: `claude-opus-5-5` (keičiamas per `JARVIS_MODEL`). Jei Claude atsisako atsakyti, API automatiškai pabando atsarginį modelį (`fallbacks: "default"`).

## Testai

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

Testai nekviečia tikro Claude API ir nepaleidžia programų.
