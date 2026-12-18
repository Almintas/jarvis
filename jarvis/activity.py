"""Ką Jarvis dabar daro, kol galvoja: „Ieškau internete.“, „Žiūriu į ekraną.“ – kad balsu pasakytų būtent tai,
o ne visą laiką tą patį „Galvoju.“. Serveris pildo (pagrindinę veiksmo frazę), balso klientas klausia /activity
ir iš tos veiksmo grupės išsirenka vieną iš kelių variantų, kad neskambėtų kaip įstrigusi plokštelė."""

from __future__ import annotations

import random
import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable, Iterable


@dataclass(frozen=True)
class Doing:
    """Vienas veiksmas: kaip jį pasakyti pirmą kartą, kai jis kartojasi (dar viena paieška) ir kai ilgai užtrunka.
    Pirmoji `say` frazė – pagrindinė: ją siunčia serveris ir ji įgarsinama iš anksto pirmiausia."""

    say: tuple[str, ...]
    again: tuple[str, ...] = ()
    still: tuple[str, ...] = ()

    @property
    def primary(self) -> str:
        return self.say[0]


# Kol serveris dar nepranešė, ką daro (pirmos 1,5 s)
THINKING_DOING = Doing(
    say=("Galvoju.", "Minutėlę.", "Sekundėlę.", "Tuoj pažiūrėsiu.", "Pažiūrėkim.", "Gerai, tuoj.", "Tuojau."),
    still=("Vis dar galvoju.", "Dar minutėlę.", "Dar truputį.", "Jau netrukus.", "Dar dirbu su tuo."),
)
THINKING = THINKING_DOING.primary
STILL = THINKING_DOING.still

DEFAULT_DOING = Doing(say=("Dirbu su tuo.", "Tvarkau.", "Jau darau."))
DEFAULT = DEFAULT_DOING.primary

_SEARCH = Doing(
    say=("Ieškau internete.", "Paieškosiu internete.", "Tikrinu internete.", "Pasižiūriu internete.",
         "Ieškau naujausios informacijos."),
    again=("Tikrinu dar vieną šaltinį.", "Ieškau daugiau.", "Patikslinu paiešką.", "Palyginu kelis šaltinius."),
    still=("Dar ieškau.", "Vis dar naršau internete.", "Peržiūriu, ką radau.", "Renku informaciją."),
)
_SCREEN = Doing(
    say=("Žiūriu į ekraną.", "Pažiūrėsiu, kas ekrane.", "Apžiūriu ekraną."),
    again=("Dar kartą pažiūriu į ekraną.", "Tikrinu, kas pasikeitė."),
    still=("Vis dar žiūriu į ekraną.",),
)
_COMPUTER = Doing(
    say=("Valdau kompiuterį.", "Spaudinėju ekrane.", "Darau tai kompiuteryje."),
    again=("Tęsiu.", "Dar keli paspaudimai.", "Toliau spaudžiu.", "Dar vienas žingsnis."),
    still=("Vis dar spaudinėju.", "Dar tvarkausi kompiuteryje.", "Dar keli žingsniai."),
)
_APP_OPEN = Doing(say=("Paleidžiu programą.", "Atidarau programą."))
_APP_CLOSE = Doing(say=("Uždarau programą.", "Išjungiu programą."))
_LIST = Doing(say=("Tvarkau sąrašą.", "Atnaujinu sąrašą."))
_EMAIL_WRITE = Doing(say=("Rašau laišką.", "Ruošiu laišką."), still=("Dar rašau laišką.",))

DOINGS: dict[str, Doing] = {
    "WebSearch": _SEARCH,
    "web_search": _SEARCH,
    "look_at_screen": _SCREEN,
    "screenshot": Doing(say=("Darau ekrano nuotrauką.", "Nufotografuoju ekraną.")),
    "computer": _COMPUTER,
    "list_windows": Doing(say=("Žiūriu, kas atidaryta.", "Peržiūriu atidarytus langus.")),
    "list_programs": Doing(say=("Žiūriu, kokios programos veikia.", "Peržiūriu programas.")),
    "window_control": Doing(say=("Perjungiu langą.", "Tvarkau langą.")),
    "window_layout": Doing(say=("Dėlioju langus.", "Sutvarkau langus ekrane.")),
    "youtube_play": Doing(say=("Ieškau YouTube.", "Ieškau to YouTube.", "Atsiverčiu YouTube.")),
    "spotify_search": Doing(say=("Ieškau Spotify.", "Ieškau to Spotify.", "Atsiverčiu Spotify.")),
    "open_website": Doing(say=("Atidarau svetainę.", "Įkeliu puslapį.")),
    "chrome_control": Doing(say=("Valdau naršyklę.", "Tvarkau naršyklę.")),
    "media_control": Doing(say=("Valdau grotuvą.", "Tvarkau muziką.")),
    "lg_tv": Doing(say=("Valdau televizorių.", "Siunčiu komandą televizoriui.", "Jungiuosi prie televizoriaus.")),
    "vacuum": Doing(say=("Valdau siurblį.", "Jungiuosi prie siurblio.", "Siunčiu komandą siurbliui.")),
    "home_assistant": Doing(say=("Valdau namus.", "Siunčiu komandą namams.", "Jungiuosi prie namų sistemos.")),
    "weather": Doing(say=("Žiūriu orų prognozę.", "Tikrinu orus.", "Pasižiūriu, kokie bus orai.")),
    "calendar_events": Doing(say=("Žiūriu kalendorių.", "Tikrinu kalendorių.", "Atsiverčiu kalendorių.")),
    "calendar_add_event": Doing(say=("Įrašau į kalendorių.", "Pridedu į kalendorių.")),
    "calendar_delete_last_event": Doing(say=("Tvarkau kalendorių.",)),
    "gmail_unread": Doing(say=("Tikrinu paštą.", "Žiūriu, kas naujo pašte.", "Peržiūriu laiškus.")),
    "read_email": Doing(say=("Skaitau laišką.", "Atsiverčiu laišką.")),
    "send_email": _EMAIL_WRITE,
    "reply_email": _EMAIL_WRITE,
    "launch_app": _APP_OPEN,
    "open_program": _APP_OPEN,
    "close_app": _APP_CLOSE,
    "close_program": _APP_CLOSE,
    "close_terminals": Doing(say=("Uždarau terminalus.",)),
    "note_add": Doing(say=("Užsirašau.", "Įrašau į užrašus.")),
    "notes_read": Doing(say=("Skaitau užrašus.", "Atsiverčiu užrašus.")),
    "note_delete": Doing(say=("Tvarkau užrašus.",)),
    "remember": Doing(say=("Įsimenu.", "Įsidedu į atmintį.")),
    "recall": Doing(say=("Bandau prisiminti.", "Ieškau atmintyje.", "Prisimenu.")),
    "forget": Doing(say=("Ištrinu iš atminties.",)),
    "set_reminder": Doing(say=("Nustatau priminimą.", "Įsidedu priminimą.")),
    "list_reminders": Doing(say=("Žiūriu priminimus.",)),
    "cancel_reminder": Doing(say=("Atšaukiu priminimą.",)),
    "list_add": _LIST,
    "list_remove": _LIST,
    "list_clear": _LIST,
    "list_create": _LIST,
    "list_show": Doing(say=("Žiūriu sąrašą.", "Atsiverčiu sąrašą.")),
    "pc_health": Doing(say=("Tikrinu kompiuterį.", "Žiūriu, kaip laikosi kompiuteris.")),
    "find_phone": Doing(say=("Ieškau telefono.",)),
    "find_file": Doing(say=("Ieškau failo.", "Peržiūriu failus.", "Ieškau kompiuteryje."),
                       still=("Vis dar ieškau failo.",)),
    "manage_files": Doing(say=("Tvarkau failus.",)),
    "windows_settings": Doing(say=("Keičiu nustatymus.", "Atsidarau nustatymus.")),
    "power_control": Doing(say=("Valdau kompiuterio maitinimą.",)),
    "game_mode": Doing(say=("Perjungiu žaidimų režimą.",)),
    "run_routine": Doing(say=("Vykdau rutiną.", "Paleidžiu rutiną.")),
    "automation": Doing(say=("Tvarkau automatizacijas.",)),
    "backup": Doing(say=("Darau atsarginę kopiją.",)),
    "car_status": Doing(say=("Žiūriu mašinos duomenis.", "Tikrinu mašiną.")),
    "discord_control": Doing(say=("Valdau Discord.",)),
    "security_mode": Doing(say=("Perjungiu apsaugą.",)),
    "morning_summary": Doing(say=("Ruošiu santrauką.", "Renku dienos santrauką.")),
    "notifications": Doing(say=("Žiūriu pranešimus.",)),
    "jarvis_update": Doing(say=("Tikrinu atnaujinimus.",)),
    "undo_last": Doing(say=("Atšaukiu.",)),
    "shop_open": Doing(say=("Atidarau parduotuvę.",)),
    "request_purchase": Doing(say=("Ruošiu pirkinį.",)),
    "save_contact": Doing(say=("Išsaugau kontaktą.",)),
    "show_text_on_hud": Doing(say=("Rodau ekrane.",)),
}
# Pagal pagrindinę frazę (ją siunčia serveris) – visa veiksmo grupė
_BY_PRIMARY: dict[str, Doing] = {d.primary: d for d in (THINKING_DOING, DEFAULT_DOING, *DOINGS.values())}
# Senų versijų frazės (serveris galėjo būti neatnaujintas)
_BY_PRIMARY.setdefault("Valdau naršyklę.", DOINGS["chrome_control"])


def doing_for(tool: str) -> Doing:
    return DOINGS.get(tool.removeprefix("mcp__jarvis__"), DEFAULT_DOING)


def phrase_for(tool: str) -> str:
    """Pagrindinė frazė, kurią serveris praneša klientui (/activity)."""
    return doing_for(tool).primary


def doing_of(text: str) -> Doing:
    """Veiksmas pagal serverio frazę; nežinoma frazė – sakoma tokia, kokia yra."""
    return _BY_PRIMARY.get(text) or (Doing(say=(text,)) if text else THINKING_DOING)


def all_phrases() -> list[str]:
    """Visos frazės iš anksto įgarsinti: pirmiausia pagrindinės (dažniausios), tada „galvoju“ variantai,
    tada likusios – kad per kelis paleidimus įgarsintų viską, bet svarbiausios būtų pirmos."""
    groups = list(dict.fromkeys((THINKING_DOING, DEFAULT_DOING, *DOINGS.values())))
    out = [g.primary for g in groups] + [STILL[0]]
    out += [*THINKING_DOING.say, *STILL, *_SEARCH.say, *_SEARCH.again, *_SEARCH.still]
    for g in groups:
        out += [*g.say, *g.again, *g.still]
    return list(dict.fromkeys(out))


class Picker:
    """Išrenka frazę iš variantų: vengia neseniai pasakytų, renkasi jau įgarsintas (skamba iškart).
    Jei jokio varianto dar nėra talpykloje – pagrindinę (ji įgarsinama pirmoji)."""

    def __init__(self, ready: Callable[[str], bool] | None = None, rng: random.Random | None = None,
                 memory: int = 8):
        self.ready = ready or (lambda _p: True)
        self.rng = rng or random.Random()
        self.recent: deque[str] = deque(maxlen=memory)

    def _ready(self, phrase: str) -> bool:
        try:
            return bool(self.ready(phrase))
        except Exception:
            return False

    def pick(self, options: Iterable[str]) -> str:
        options = list(dict.fromkeys(options))
        fresh = [p for p in options if p not in self.recent] or options
        ready = [p for p in fresh if self._ready(p)]
        if not ready:  # visi švieži dar neįgarsinti – geriau neseniai sakytas, bet įgarsintas (ne paskutinis)
            last = self.recent[-1] if self.recent else None
            ready = [p for p in options if p != last and self._ready(p)]
        choice = self.rng.choice(ready) if ready else fresh[0]
        self.recent.append(choice)
        return choice


class Activity:
    """Dabartinis veiksmas. seq didėja su kiekvienu veiksmu (ir kai tas pats kartojasi – pvz. antra paieška),
    kad klientas žinotų, kas pasikeitė."""

    def __init__(self):
        self._lock = threading.Lock()
        self.seq = 0
        self.text = ""

    def set(self, text: str) -> None:
        with self._lock:
            if text or self.text:
                self.seq += 1
                self.text = text

    def reset(self) -> None:
        with self._lock:
            if self.text:
                self.seq += 1
                self.text = ""

    def snapshot(self) -> dict:
        with self._lock:
            return {"seq": self.seq, "text": self.text}
