"""Telefono veiksmai: „paskambink mamai“, „parašyk Jonui žinutę, kad vėluosiu“, „įjunk žibintuvėlį“, „kiek baterijos“.

Juos vykdo pati Android programėlė (kontaktai, skambučiai ir SMS yra telefone). Serveris tik atpažįsta,
kad tai telefono komanda: telefonui grąžina phone=True (programėlė įvykdo pati), o kompiuterio
mikrofonui paaiškina, kad tai daro telefonas.
"""

from __future__ import annotations

from .lt import plain

CALL_VERBS = {"paskambink", "skambink", "paskambinkite", "skambinkite", "surink", "paskambinti", "skambinti",
              "perskambink", "paskambink"}
SMS_VERBS = {"parasyk", "nusiusk", "siusk", "issiusk", "parasykite", "nusiuskite"}
SMS_WORDS = {"zinute", "zinutes", "zinuciu", "sms", "smsa", "smska", "zinutele"}
TORCH_WORDS = ("zibintuvel", "fakel", "blykst", "zibintuv")
TORCH_VERBS = {"ijunk", "isjunk", "uzdek", "uzgesink", "ijungti", "isjungti"}
BATTERY_WORDS = ("baterij", "akumuliator")
PHONE_WORDS = {"telefono", "telefone", "telefonas", "telefonui"}
FILLER = {"jarvis", "jarvi", "prasau", "gal", "gali", "galetum", "nu", "ok", "o", "a", "man"}

PHONE_ONLY = "Skambinti, rašyti žinutes ir valdyti telefoną galiu tik telefone. Pasakykite tai telefonui."


def is_phone_command(text: str) -> bool:
    words = [plain(w) for w in text.split()]
    words = [w for w in words if w and w not in FILLER]
    if not words:
        return False
    first = words[0]
    if first in CALL_VERBS and len(words) >= 2:
        return True
    if first in SMS_VERBS and any(w in SMS_WORDS for w in words):
        return True
    if any(w.startswith(TORCH_WORDS) for w in words) and (first in TORCH_VERBS or len(words) == 1):
        return True
    if any(w.startswith(BATTERY_WORDS) for w in words) and len(words) <= 5 and (
        "kiek" in words or any(w in PHONE_WORDS for w in words)
    ):
        return True
    return False
