"""Tikros komandos iš logs/actions.jsonl (taip, kaip jas užrašė Whisper) ir ką Jarvis turi su jomis daryti be Claude.

Kiekviena eilutė – frazė, kurią vartotojas tikrai pasakė. Jei kuri nors pradeda atpažįstama kitaip, testas
parodo, kuri. None – frazė perduodama Claude (taip ir turi būti: klausimai, pokalbis, neaiškios frazės).
"""

from __future__ import annotations

import pytest

from jarvis.quick import QuickCommands
from jarvis.tv import LgTv


def route(text: str):
    """Ta pati tvarka kaip CommandRouter.handle_quick: pirma namų įrenginiai, tada greitos kompiuterio komandos."""
    return LgTv("192.168.1.5").match(text) or QuickCommands().match(text)


CASES = [
    # --- YouTube kompiuteryje ---
    ("paleisk YouTube Imagine Dragons Believer", "youtube_play", {"query": "imagine dragons believer"}),
    ("paleisk naujausią Matt Armstrong video per YouTube.", "youtube_play", {"query": "naujausia matt armstrong video"}),
    ("palės naujausios samoškos video per YouTube?", "youtube_play", {"query": "naujausios samoskos video"}),
    ("Palesk naujausią Paulių samošką video per YouTube.", "youtube_play", {"query": "naujausia pauliu samoska video"}),
    ("įjunk YouTube ir paleisk Paulius Samoaškas video.", "youtube_play", {"query": "paulius samoaskas video"}),
    ("paleisk jo YouTube vaizdo įrašą", "media_control", {"action": "play"}),
    ("pauzė", "media_control", {"action": "pause"}),
    ("garsiau", "media_control", {"action": "volume_up"}),
    ("tyliau", "media_control", {"action": "volume_down"}),
    ("nauja kortelė", "chrome_control", {"action": "new_tab"}),
    ("uždaryk kortelę", "chrome_control", {"action": "close_tab"}),
    ("išjunk nereikalingus terminalus.", "close_terminals", {}),
    # --- televizorius: žodis „televizorius“ (ir kreivai išgirstas) – veiksmas televizoriuje ---
    ("įjunk televizorių", "lg_tv", {"action": "on"}),
    ("išjunk teliką", "lg_tv", {"action": "off"}),
    ("įjunk YouTube per televizorių.", "lg_tv", {"action": "youtube", "value": ""}),
    ("paleisk samoškos naujausią video per televizorių.", "lg_tv",
     {"action": "youtube", "value": "samoškos naujausią video"}),
    ("paleisk samoškos naugiausia video per televizorių.", "lg_tv",
     {"action": "youtube", "value": "samoškos naugiausia video"}),
    ("paleisk samoškos naujausią video apie televizorių.", "lg_tv",
     {"action": "youtube", "value": "samoškos naujausią video"}),
    # --- Claude: pokalbis ir klausimai ---
    ("Kiek dabar valandų.", None, None),
    ("Ha, ha, ha.", None, None),
    ("Taip, taip, taip.", None, None),
]


@pytest.mark.parametrize("text,tool,args", CASES)
def test_real_command(text, tool, args):
    found = route(text)
    if tool is None:
        assert found is None
        return
    assert found is not None, f"„{text}“ neatpažinta"
    assert found[0] == tool
    for key, value in args.items():
        assert found[1].get(key) == value, f"„{text}“: {key}={found[1].get(key)!r}, laukta {value!r}"


@pytest.mark.parametrize("text,expected", [
    ("Žalgiris paleisk muziką", "paleisk muziką"),
    ("Žalgiris, pritildyk iki 50", "pritildyk iki 50"),
    ("Žalgiris žais su kuo?", "Žalgiris žais su kuo?"),
    ("Žalgiris.", "Žalgiris."),
    ("paleisk Žalgirio himną", "paleisk Žalgirio himną"),
])
def test_zalgiris_heard_instead_of_jarvis(text, expected):
    from jarvis.router import drop_misheard_name

    assert drop_misheard_name(text) == expected
