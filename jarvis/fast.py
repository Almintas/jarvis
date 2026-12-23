"""Kada atsakyti galima greičiau: paprasta komanda ir veiksmas, kurio rezultatas jau yra pilnas atsakymas.

Iš žurnalų: komanda per Claude trunka ~3,8 s, iš jų ~1,6 s – po to, kai veiksmas jau įvykdytas (Claude dar kartą
perfrazuoja „Garsas 60 procentų.“). Paprastai vienos dalies komandai įrankio rezultatas pasakomas iškart, o Claude
savo ėjimą pabaigia fone.
"""

from __future__ import annotations

import re

from .quick import normalize

MAX_SIMPLE_WORDS = 10
# „paleisk muziką ir siurblį“, „o tada uždaryk“ – kelios dalys: rezultatą turi apibendrinti Claude
JOINING_WORDS = {"ir", "bei", "tada", "paskui", "poto", "taip", "dar", "kai", "jei", "jeigu", "nes", "kol"}
# Klausimui „Padaryta.“ nėra atsakymas
QUESTION_WORDS = {"kas", "ka", "kaip", "kodel", "kiek", "kada", "kur", "kuris", "kuri", "kokia", "koks", "kokie",
                  "kokios", "ar", "kieno", "kam"}

# Įrankiai, kurių rezultatas – trumpas, žmogui skirtas sakinys (None – visi veiksmai). Įrankių, kurie tik
# pažiūri ar yra tarpinis žingsnis (computer, look_at_screen, window_control, weather …), čia nėra.
SPOKEN_RESULTS: dict[str, set[str] | None] = {
    "media_control": None,
    "launch_app": None,
    "close_app": None,
    "open_program": None,
    "close_program": None,
    "close_terminals": None,
    "open_website": None,
    "youtube_play": None,
    "spotify_search": None,
    "vacuum": {"start", "stop", "pause", "dock"},
    "lg_tv": {"on", "off", "volume_up", "volume_down", "set_volume", "mute", "unmute", "channel_up", "channel_down",
              "play", "pause", "youtube", "youtube_playlist", "youtube_next", "youtube_previous", "youtube_close",
              "rewind", "forward", "go3", "open_app", "input"},
    "power_control": None,
    "game_mode": None,
    "notifications": None,
    "find_phone": None,
    "set_reminder": None,
    "cancel_reminder": None,
    "note_add": None,
    "list_add": None,
    "list_remove": None,
}


def is_simple(text: str) -> bool:
    """Trumpa vienos dalies komanda (ne klausimas ir ne kelių veiksmų prašymas)."""
    words = normalize(text).split()
    if not words or len(words) > MAX_SIMPLE_WORDS or "?" in text:
        return False
    if any(w in JOINING_WORDS or w in QUESTION_WORDS for w in words):
        return False
    # „paleisk muziką, paleisk siurblį“ – dvi komandos; „Žalgiris, pritildyk iki 50“ – viena
    clauses = [c for c in re.split(r"[,;.!]+", text) if len(c.split()) >= 2]
    return len(clauses) <= 1


def spoken_result(tool: str, args: dict, result: str) -> str | None:
    """Ką iškart pasakyti po sėkmingo veiksmo, arba None – tegul atsako Claude."""
    if tool not in SPOKEN_RESULTS or getattr(result, "image", None):
        return None
    actions = SPOKEN_RESULTS[tool]
    if actions is not None and args.get("action") not in actions:
        return None
    text = str(result).strip()
    return text or None
