"""Jarvio charakteris: sausas britiškas humoras, kuris prisitaiko prie vartotojo nuotaikos.

- Claude gauna charakterio aprašymą ir dabartinę vartotojo nuotaiką (atpažįstama iš žodžių be AI:
  „pavargau“, „nervina“, „pavyko!“, „pajuokauk“). Nuotaika galioja MOOD_TTL_S, kol neatsiranda naujos.
- Greitoms komandoms (be Claude) kartais pridedama trumpa šmaikšti frazė, bet tik kai nuotaika gera ar neutrali.
- Pasisveikinimai (kai Jarvis kamera atpažįsta savininką) priklauso nuo paros laiko ir kiek laiko jo nebuvo.

JARVIS_HUMOR: 0 – be juokelių, 1 – saikingai (numatyta), 2 – daugiau.
JARVIS_OWNER_NAME: kaip kreiptis šauksmininku („Almintai“); tuščia – be vardo.
"""

from __future__ import annotations

import os
import random
import threading
import time
from datetime import datetime
from typing import Callable

from .lt import plain

MOOD_TTL_S = 20 * 60

# Žodžių pradžios (be lietuviškų ženklų). Tikrinama, ar žodis prasideda viena iš jų.
MOOD_WORDS: dict[str, tuple[str, ...]] = {
    "tired": ("pavarg", "nuvarg", "issekes", "issekus", "mieguist", "noriu miego", "noriu miegot", "neismiegoj",
              "neismieg", "vos gyvas", "vos gyva", "jokiu jegu", "neturiu jegu"),
    "stressed": ("stres", "nespeju", "neuzteksiu", "skubu", "skubiai", "deadline", "egzamin", "panik", "nerimau",
                 "nerimas", "daug darbo", "griuva"),
    "sad": ("liudn", "liudna", "bloga diena", "blogai jauciuosi", "prastai jauciuosi", "nusivyl", "vienisa",
            "vieniss", "verkiu", "pasiilgau", "skauda"),
    "angry": ("nervina", "erzina", "pyks", "piktas", "pikta", "isiutes", "isiutus", "blin", "velnias", "velniop",
              "po velniu", "kvailas", "kvaila", "nesamone", "vel neveikia", "kodel neveikia", "niekas neveikia",
              "nusibodo", "atsibodo", "kiek galima"),
    "happy": ("puiku", "super", "jega", "valio", "pavyko", "laimejau", "isejo", "smagu", "nuostabu", "geriausia",
              "laiminga", "laimingas", "dziaugiuosi", "pagaliau", "idealu"),
    "playful": ("pajuokauk", "juokel", "anekdot", "haha", "chacha", "lol", "xd", "nusisypsok", "prajuokink",
                "pralinksmink", "tu juokingas", "nebuk nuobodus"),
}
NEGATIONS = {"ne", "nesu", "nebe", "visai", "nelabai", "nei"}

MOOD_HINTS = {
    "tired": ("Vartotojas pavargęs. Kalbėk ramiai ir dar trumpiau, be juokelių. Jei tinka, švelniai pasiūlyk "
              "pertrauką ar miegą, bet ne kiekvieną kartą."),
    "stressed": ("Vartotojas skuba ar jaučia įtampą. Jokių juokelių ir pašnekesių: daryk ir atsakyk kuo trumpiau, "
                 "gali vienu žodžiu padrąsinti."),
    "sad": ("Vartotojui liūdna. Būk šiltas ir palaikantis, be ironijos ir juokelių. Vienas nuoširdus sakinys "
            "geriau už patarimų sąrašą."),
    "angry": ("Vartotojas susierzinęs. Nejuokauk ir nesiteisink: ramiai pripažink bėdą ir iškart siūlyk sprendimą."),
    "happy": ("Vartotojas geros nuotaikos. Pasidžiauk kartu ir drąsiai pridėk šmaikščią frazę."),
    "playful": ("Vartotojas juokauja ar nori juoko. Atsakyk tuo pačiu: sąmojingai, bet vis tiek trumpai. "
                "Juokelis turi būti originalus, ne nuvalkiotas."),
}
NEGATIVE = {"tired", "stressed", "sad", "angry"}

CHARACTER = {
    0: ("Charakteris: mandagus ir dalykiškas. Nejuokauk ir neironizuok, nebent vartotojas pats aiškiai paprašo "
        "juokelio."),
    1: ("Charakteris: tavo humoras sausas, britiškas ir draugiškas, su lengva ironija, kaip patyrusio liokajaus, "
        "kuris viską mato, bet per daug nekomentuoja. Juokauk saikingai: daugiausia viena trumpa šmaikšti frazė ir "
        "ne kiekviename atsakyme, maždaug kas trečiame. Pirma atsakymas ar veiksmas, juokelis tik priedas, sakinių "
        "riba ta pati. Šaipykis iš situacijos ar iš savęs, niekada iš vartotojo. Nejuokauk, kai kalba apie klaidas, "
        "sveikatą, saugumą, pinigus ar blogas žinias. Nekartok tų pačių juokelių ir nesijuok iš savo pačio juokelių. "
        "Pavyzdžiai: „Kiek valandų?“ – „Pusė dvylikos. Dar spėsi būti produktyvus.“ „Ačiū, Jarvi.“ – „Visada "
        "malonu. Tam ir esu.“"),
    2: ("Charakteris: tavo humoras sausas, britiškas, su ironija ir sąmoju, kaip patyrusio liokajaus, kuris viską "
        "mato ir mėgsta tai pakomentuoti. Dažnai pridėk vieną trumpą šmaikščią frazę, bet sakinių riba ta pati, o "
        "pirma visada atsakymas ar veiksmas. Šaipykis iš situacijos ar iš savęs, niekada iš vartotojo. Nejuokauk, "
        "kai kalba apie klaidas, sveikatą, saugumą, pinigus ar blogas žinias. Nekartok tų pačių juokelių. "
        "Pavyzdžiai: „Kiek valandų?“ – „Pusė dvylikos. Laikas skrenda, kai esi produktyvus. Arba žaidi Raid.“ "
        "„Ačiū, Jarvi.“ – „Visada malonu. Algos vis tiek neprašysiu.“"),
}

# Greitų komandų priedai (be Claude): trumpi, kad nevėlintų atsakymo
LAUNCH_QUIPS = ("Mėgaukis.", "Sėkmės.", "Gero laiko.", "Tik neužsisėdėk.", "Pasiruošta.")
GAME_QUIPS = ("Tegul sėkmė būna tavo pusėje.", "Tegul atsitiktinumai būna dosnūs.", "Sėkmingų mūšių.",
              "Pažiūrėsim, kas laimės šiandien.")
CLOSE_QUIPS = ("Ramybė sugrįžo.", "Vienu langu mažiau.", "Atlikta.")
GAME_IDS = ("raid", "steam", "epic", "game", "battle", "minecraft", "lol", "league", "valorant", "cs", "dota")


def humor_level() -> int:
    value = os.environ.get("JARVIS_HUMOR", "").strip()
    try:
        return min(max(int(value), 0), 2) if value else 1
    except ValueError:
        return 1


def owner_name() -> str:
    return os.environ.get("JARVIS_OWNER_NAME", "").strip()


def detect_mood(text: str) -> str | None:
    """Nuotaika iš vienos frazės: tired, stressed, sad, angry, happy, playful arba None."""
    words = [plain(w) for w in text.split()]
    words = [w for w in words if w]
    if not words:
        return None
    found: list[tuple[int, str]] = []
    for mood, stems in MOOD_WORDS.items():
        for stem in stems:
            parts = stem.split()
            for i in range(len(words) - len(parts) + 1):
                window = words[i:i + len(parts)]
                if all(w.startswith(p) if j == len(parts) - 1 else w == p for j, (w, p) in enumerate(zip(window, parts))):
                    if i > 0 and words[i - 1] in NEGATIONS:
                        continue  # „nesu pavargęs“, „ne liūdna“
                    found.append((i, mood))
    if not found:
        return None
    # Neigiama nuotaika svarbesnė („pavyko, bet esu pavargęs“ -> pavargęs)
    negative = [m for _, m in found if m in NEGATIVE]
    return negative[-1] if negative else sorted(found)[-1][1]


class Personality:
    def __init__(self, humor: int | None = None, name: str | None = None, clock: Callable[[], float] = time.time,
                 now: Callable[[], datetime] | None = None, rng: random.Random | None = None):
        self.humor = humor_level() if humor is None else humor
        self.name = owner_name() if name is None else name
        self.clock = clock
        self.now = now or (lambda: datetime.now().astimezone())
        self.rng = rng or random.Random()
        self._lock = threading.Lock()
        self.mood: str | None = None
        self.mood_at = 0.0
        self._last_line: dict[str, str] = {}
        self.last_greeting_day = ""

    # ---- nuotaika ----
    def observe(self, text: str) -> str | None:
        """Kiekviena vartotojo frazė: atnaujina nuotaiką, jei frazėje ji aiški. Grąžina dabartinę nuotaiką."""
        mood = detect_mood(text)
        with self._lock:
            if mood is not None:
                self.mood, self.mood_at = mood, self.clock()
            return self.current_mood()

    def current_mood(self) -> str | None:
        if self.mood and self.clock() - self.mood_at <= MOOD_TTL_S:
            return self.mood
        return None

    def context(self) -> str:
        """Nurodymai Claude'ui: charakteris, nuotaika ir paros laikas."""
        parts = [CHARACTER.get(self.humor, CHARACTER[1])]
        mood = self.current_mood()
        if mood:
            parts.append(MOOD_HINTS[mood])
        hour = self.now().hour
        if 1 <= hour < 5 and mood not in ("sad", "angry"):
            parts.append("Labai vėlu: jei tinka, vieną kartą švelniai ir šmaikščiai užsimink apie miegą.")
        if self.name:
            parts.append(f"Vartotojo vardas šauksmininku: {self.name}. Vartok jį retai, pvz. pasisveikinant.")
        return "\n".join(parts)

    # ---- greitų komandų priedai ----
    def quip(self, kind: str, app_id: str = "") -> str:
        """Trumpas šmaikštus priedas greitam atsakymui arba tuščia eilutė (dažniausiai)."""
        if self.humor == 0 or self.current_mood() in NEGATIVE:
            return ""
        chance = {1: 0.25, 2: 0.5}.get(self.humor, 0.25)
        if self.current_mood() in ("happy", "playful"):
            chance += 0.2
        if self.rng.random() >= chance:
            return ""
        if kind == "close":
            return self._pick("close", CLOSE_QUIPS)
        if any(g in app_id.lower() for g in GAME_IDS):
            return self._pick("game", GAME_QUIPS)
        return self._pick("launch", LAUNCH_QUIPS)

    def spice(self, reply: str, kind: str, app_id: str = "") -> str:
        extra = self.quip(kind, app_id)
        return f"{reply} {extra}" if extra else reply

    def _pick(self, key: str, options: tuple[str, ...]) -> str:
        last = self._last_line.get(key)
        choices = [o for o in options if o != last] or list(options)
        line = self.rng.choice(choices)
        self._last_line[key] = line
        return line

    # ---- pasisveikinimas ----
    def greeting(self, away_s: float | None = None) -> str:
        """Pasisveikinimas, kai savininkas prisėda prie kompiuterio. away_s – kiek laiko jo nebuvo (None – nežinia)."""
        now = self.now()
        hour = now.hour
        day = now.strftime("%Y-%m-%d")
        first_today = self.last_greeting_day != day
        if hour >= 5:  # naktinis pasisveikinimas nepanaikina rytinio „Labas rytas“
            self.last_greeting_day = day
        name = f", {self.name}" if self.name else ""
        if 5 <= hour < 12 and first_today:
            hello = f"Labas rytas{name}."
            jokes = ("Kava jau turėtų būti pakeliui.", "Sistemos veikia. Belieka pabusti tau.",
                     "Nauja diena, nauji darbai. Ir naujos priežastys juos atidėti.")
        elif 1 <= hour < 5:
            hello = f"Labas{name}."
            jokes = ("Normalūs žmonės tokiu metu miega, bet mes ne iš tų.", "Aš budžiu. Tu, matau, irgi.",
                     "Mėnulis vis dar šviečia, o mes vis dar dirbame.")
        elif hour >= 18 and first_today:
            hello = f"Labas vakaras{name}."
            jokes = ("Diena baigiasi, o mes dar tik įsibėgėjam.", "Puikus laikas nuveikti ką nors naudingo. Arba ne.")
        elif first_today:
            hello = f"Laba diena{name}."
            jokes = ("Viskas veikia. Kol kas.", "Džiaugiuosi tave matydamas.")
        elif away_s is not None and away_s >= 3 * 3600:
            hello = f"Su sugrįžimu{name}."
            jokes = ("Jau pradėjau ilgėtis.", "Kol tavęs nebuvo, nieko nesprogdinau.", "Ilgai tavęs nebuvo. Kompiuteris "
                     "irgi pasiilgo.")
        else:
            hello = self._pick("hello", ("Su sugrįžimu.", "Labas vėl.", "Ir vėl čia."))
            if name:
                hello = hello[:-1] + name + "."
            jokes = ("Viskas taip, kaip palikai.", "Kol tavęs nebuvo, nieko neįvyko. Patikrinau.",
                     "Kėdė dar šilta.")
        mood = self.current_mood()
        if self.humor == 0 or mood in NEGATIVE:
            return hello
        chance = 0.6 if self.humor == 1 else 0.9
        if self.rng.random() >= chance:
            return hello
        return f"{hello} {self._pick('greet:' + hello, jokes)}"
