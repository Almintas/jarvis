"""Ką Jarvis dabar daro, kol galvoja: „Ieškau internete.“, „Žiūriu į ekraną.“ – kad balsu pasakytų būtent tai,
o ne bendrą „Minutėlę.“. Serveris pildo, balso klientas klausia /activity."""

from __future__ import annotations

import threading

THINKING = "Galvoju."
DEFAULT = "Dirbu su tuo."
PHRASES = {
    "WebSearch": "Ieškau internete.",
    "web_search": "Ieškau internete.",
    "look_at_screen": "Žiūriu į ekraną.",
    "computer": "Žiūriu į ekraną.",
    "list_windows": "Žiūriu, kas atidaryta.",
    "window_control": "Perjungiu langą.",
    "youtube_play": "Ieškau YouTube.",
    "spotify_search": "Ieškau Spotify.",
    "open_website": "Atidarau svetainę.",
    "chrome_control": "Valdau naršyklę.",
    "media_control": "Valdau grotuvą.",
    "lg_tv": "Valdau televizorių.",
    "vacuum": "Valdau siurblį.",
    "home_assistant": "Valdau namus.",
    "weather": "Žiūriu orų prognozę.",
    "calendar_events": "Žiūriu kalendorių.",
    "gmail_unread": "Tikrinu paštą.",
    "read_email": "Skaitau laišką.",
    "launch_app": "Paleidžiu programą.",
    "open_program": "Paleidžiu programą.",
    "close_app": "Uždarau programą.",
    "close_program": "Uždarau programą.",
    "note_add": "Užsirašau.",
    "remember": "Įsimenu.",
    "pc_health": "Tikrinu kompiuterį.",
    "find_phone": "Ieškau telefono.",
}


def phrase_for(tool: str) -> str:
    return PHRASES.get(tool.removeprefix("mcp__jarvis__"), DEFAULT)


class Activity:
    """Dabartinis veiksmas. seq didėja su kiekvienu nauju veiksmu, kad klientas žinotų, kas pasikeitė."""

    def __init__(self):
        self._lock = threading.Lock()
        self.seq = 0
        self.text = ""

    def set(self, text: str) -> None:
        with self._lock:
            if text != self.text:
                self.seq += 1
                self.text = text

    def reset(self) -> None:
        self.set("")

    def snapshot(self) -> dict:
        with self._lock:
            return {"seq": self.seq, "text": self.text}
