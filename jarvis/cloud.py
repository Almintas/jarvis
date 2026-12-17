"""Jarvis debesyje: serveris, kuris veikia ir išjungus kompiuterį.

Tas pats `jarvis.server`, paleistas su `JARVIS_ROLE=cloud` (Docker, Railway ar kitur). Jis atsako telefonui,
kai kompiuteris išjungtas: Claude, atmintis, užrašai, priminimai, orai, kalendorius ir paštas. Kompiuterio
valdyti (programos, langai, ekranas) jis negali, o siurblį ir televizorių namie valdo pats telefonas.

Atmintis, užrašai ir priminimai sinchronizuojami tarp kompiuterio ir debesies:

1. Kompiuteris (kai `.env` nustatytas `JARVIS_CLOUD_URL`) kas minutę klausia debesies `GET /sync/pull`:
   kas pasikeitė debesyje nuo paskutinio karto (telefonas be kompiuterio įsiminė faktą, papildė pirkinių
   sąrašą, nustatė priminimą). Debesis tai apskaičiuoja palygindamas dabartinę būseną su ta, kurią paskutinį
   kartą atsiuntė kompiuteris.
2. Kompiuteris tuos pakeitimus pritaiko sau ir nusiunčia visą savo būseną `POST /sync/push`. Debesis ją
   perima, jei per tą laiką pas jį niekas nepasikeitė (kitaip kompiuteris pabandys po minutės iš naujo).

Kol kompiuteris įjungtas (sinchronizavosi per paskutines 3 min.), priminimus ir kitus pranešimus sako jis,
o debesis tyli, kad niekas nebūtų pasakyta du kartus. Išjungus kompiuterį, priminimus telefonui siunčia debesis.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

import httpx

from .lt import plain
from .tools.launch_app import AppLauncher

log = logging.getLogger("jarvis")

# Tiek laiko be sinchronizacijos kompiuteris laikomas išjungtu (jis sinchronizuojasi kas minutę)
PC_OFFLINE_S = 180
SYNC_INTERVAL_S = 60

CLOUD_CONTEXT = (
    "Dabar veiki debesies serveryje, nes vartotojo kompiuteris išjungtas arba nepasiekiamas. "
    "Kompiuterio valdyti negali (programų, langų, garso, ekrano, failų): jei to prašoma, trumpai pasakyk, "
    "kad kompiuteris išjungtas. Siurblį ir televizorių namie valdo telefonas, ne tu. "
    "Gali atsakyti į klausimus, ieškoti internete, įsiminti, tvarkyti užrašus, sąrašus ir priminimus."
)


class PcOff(OSError):
    pass


def _pc_off(*_args, **_kwargs):
    raise PcOff("kompiuteris išjungtas")


def offline_launcher(apps: dict) -> AppLauncher:
    """Tas pats programų sąrašas (kad Claude žinotų pavadinimus), bet paleisti ar uždaryti nieko negalima."""
    return AppLauncher(apps, spawn=_pc_off, open_uri=_pc_off, close=_pc_off)


# ---- būsena ----

def snapshot(memory, notes, reminders) -> dict:
    """Bendra būsena, kurią sinchronizuoja kompiuteris ir debesis."""
    state = notes.state()
    with reminders._lock:
        items = [asdict(r) for r in reminders.items]
    return {
        "memory": memory.all_facts(),
        "notes": {"notes": state["notes"], "lists": state["lists"]},
        "reminders": items,
    }


def digest(snap: dict) -> str:
    """Būsenos parašas: pagal jį debesis atpažįsta, ar nuo pull niekas nepasikeitė."""
    raw = json.dumps(snap, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()[:20]


def _rkey(r: dict) -> tuple[str, str]:
    return (str(r.get("due", "")), str(r.get("message", "")))


def diff(base: dict | None, current: dict) -> dict:
    """Kas pasikeitė debesyje nuo paskutinės kompiuterio būsenos (base) – kaip pritaikomi veiksmai."""
    base = base or {"memory": [], "notes": {"notes": [], "lists": []}, "reminders": []}
    old_facts = {plain(f): f for f in base.get("memory", [])}
    new_facts = {plain(f): f for f in current.get("memory", [])}
    memory = {
        "add": [f for k, f in new_facts.items() if k not in old_facts],
        "forget": [f for k, f in old_facts.items() if k not in new_facts],
    }

    ops: list[dict] = []
    old_notes = {n["text"] for n in base["notes"].get("notes", [])}
    new_notes = {n["text"] for n in current["notes"].get("notes", [])}
    ops += [{"op": "note_add", "text": t} for t in sorted(new_notes - old_notes)]
    ops += [{"op": "note_delete_text", "text": t} for t in sorted(old_notes - new_notes)]
    old_lists = {plain(lst["name"]): lst for lst in base["notes"].get("lists", [])}
    new_lists = {plain(lst["name"]): lst for lst in current["notes"].get("lists", [])}
    for key, lst in new_lists.items():
        name = lst["name"]
        before = {i["text"]: bool(i.get("done")) for i in old_lists[key]["items"]} if key in old_lists else None
        if before is None:
            ops.append({"op": "list_create", "list": name})
            before = {}
        after = {i["text"]: bool(i.get("done")) for i in lst["items"]}
        added = [t for t in after if t not in before]
        if added:
            ops.append({"op": "list_add", "list": name, "items": added})
        removed = [t for t in before if t not in after]
        if removed:
            ops.append({"op": "list_remove", "list": name, "items": removed})
        for text, done in after.items():
            if done != before.get(text, False):
                ops.append({"op": "list_check", "list": name, "text": text, "done": done})
    for key, lst in old_lists.items():
        if key not in new_lists:
            ops.append({"op": "list_delete", "list": lst["name"]})

    old_rem = {_rkey(r): r for r in base.get("reminders", [])}
    new_rem = {_rkey(r): r for r in current.get("reminders", [])}
    reminders = {
        "add": [r for k, r in new_rem.items() if k not in old_rem],
        "remove": [{"due": k[0], "message": k[1]} for k in old_rem if k not in new_rem],
    }
    return {"memory": memory, "notes": ops, "reminders": reminders}


def is_empty(changes: dict) -> bool:
    return not (changes["memory"]["add"] or changes["memory"]["forget"] or changes["notes"]
                or changes["reminders"]["add"] or changes["reminders"]["remove"])


def apply_changes(changes: dict, memory, notes, reminders) -> None:
    """Kompiuteryje: pritaiko debesyje padarytus pakeitimus."""
    mem = changes.get("memory") or {}
    if mem.get("add") or mem.get("forget"):
        memory.sync([str(f) for f in mem.get("add", [])], [str(f) for f in mem.get("forget", [])])
    ops = []
    for op in changes.get("notes") or []:
        if not isinstance(op, dict):
            continue
        if op.get("op") == "note_add":
            # Tas pats užrašas jau yra (pvz. ankstesnė sinchronizacija nutrūko) – nedubliuojame
            if any(n.text == op.get("text") for n in notes.notes):
                continue
        if op.get("op") == "note_delete_text":
            hit = next((n for n in notes.notes if n.text == op.get("text")), None)
            if hit is None:
                continue
            op = {"op": "note_delete", "id": hit.id}
        ops.append(op)
    if ops:
        notes.apply(ops)
    rem = changes.get("reminders") or {}
    gone = {_rkey(r) for r in rem.get("remove", []) if isinstance(r, dict)}
    if gone:
        with reminders._lock:
            left = [r for r in reminders.items if _rkey(asdict(r)) not in gone]
            if len(left) != len(reminders.items):
                reminders.items = left
                reminders._save()
    from datetime import datetime

    for r in rem.get("add", []):
        if not isinstance(r, dict) or _rkey(r) in {_rkey(asdict(x)) for x in reminders.items}:
            continue
        try:
            reminders.add(datetime.fromisoformat(str(r["due"])), str(r.get("message", "")), bool(r.get("timer")))
        except Exception:  # praėjęs laikas ar sugadintas įrašas: debesis jį jau pasakė arba jis nebeaktualus
            log.info("Debesies priminimas praleistas: %s", r)


def replace_state(snap: dict, memory, notes, reminders) -> None:
    """Debesyje: perima kompiuterio būseną."""
    from .notes import Note, NoteList, _key
    from .reminders import Reminder

    with memory._lock:
        memory.facts = [str(f) for f in snap.get("memory", []) if str(f).strip()]
        memory._save()
    with notes._lock:
        notes.notes = [Note(int(n["id"]), str(n["text"]), str(n.get("created", "")))
                       for n in snap.get("notes", {}).get("notes", [])]
        notes.lists = {}
        for lst in snap.get("notes", {}).get("lists", []):
            items = [{"text": str(i["text"]), "done": bool(i.get("done"))} for i in lst.get("items", [])]
            notes.lists[_key(str(lst["name"]))] = NoteList(str(lst["name"]), items)
        notes._save()
    items = []
    for raw in snap.get("reminders", []):
        try:
            r = Reminder(**raw)
            r.due_dt
        except (TypeError, ValueError):
            continue
        items.append(r)
    with reminders._lock:
        reminders.items = sorted(items, key=lambda x: x.due_dt)
        reminders._save()


class CloudHub:
    """Debesies pusė: sinchronizacija su kompiuteriu ir tyla, kol kompiuteris įjungtas."""

    def __init__(self, data_dir: Path, memory, notes, reminders, clock: Callable[[], float] = time.time):
        self.path = Path(data_dir) / "cloud_base.json"
        self.memory, self.notes, self.reminders = memory, notes, reminders
        self.clock = clock
        self._lock = threading.Lock()
        self.pc_seen = 0.0
        try:
            self.base: dict | None = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.base = None

    def current(self) -> dict:
        return snapshot(self.memory, self.notes, self.reminders)

    def pc_online(self) -> bool:
        return self.clock() - self.pc_seen < PC_OFFLINE_S

    def pull(self) -> dict:
        with self._lock:
            self.pc_seen = self.clock()
            cur = self.current()
            return {"hash": digest(cur), "changes": diff(self.base, cur)}

    def push(self, snap: dict, if_hash: str) -> bool:
        """False – debesyje kas nors pasikeitė po pull: kompiuteris turi pirma pasiimti tuos pakeitimus."""
        with self._lock:
            self.pc_seen = self.clock()
            if digest(self.current()) != if_hash:
                return False
            replace_state(snap, self.memory, self.notes, self.reminders)
            self.base = self.current()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.base, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
            return True

    def silence_while_pc_online(self, daily) -> None:
        """Kol kompiuteris įjungtas, priminimus, rytinę santrauką ir laiškų pranešimus sako jis, ne debesis."""
        fire = daily.reminders.fire_due
        daily.reminders.fire_due = lambda: [] if self.pc_online() else fire()
        morning = daily.scheduler.morning
        if morning is not None:
            daily.scheduler.morning = lambda: None if self.pc_online() else morning()
        add = daily.announcer.add

        def announce(text: str, *args: Any, **kwargs: Any) -> dict:
            if self.pc_online():
                return {"id": 0, "text": text, "skipped": "pc_online"}
            return add(text, *args, **kwargs)

        daily.announcer.add = announce


class CloudSync:
    """Kompiuterio pusė: kas minutę pasiima debesyje padarytus pakeitimus ir nusiunčia savo būseną."""

    def __init__(self, url: str, token: str, memory, notes, reminders, action_log=None,
                 interval: float = SYNC_INTERVAL_S, client: httpx.Client | None = None):
        self.url = url.rstrip("/")
        self.memory, self.notes, self.reminders = memory, notes, reminders
        self.action_log = action_log
        self.interval = interval
        self.client = client or httpx.Client(timeout=20, headers={"Authorization": f"Bearer {token}"})
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_ok = 0.0
        self.last_error = ""

    def sync_once(self) -> bool:
        """True – debesis perėmė kompiuterio būseną."""
        for _ in range(3):
            r = self.client.get(self.url + "/sync/pull")
            r.raise_for_status()
            data = r.json()
            changes = data.get("changes") or {}
            if not is_empty(changes):
                apply_changes(changes, self.memory, self.notes, self.reminders)
                if self.action_log:
                    self.action_log.write("cloud_sync", changes=changes)
            snap = snapshot(self.memory, self.notes, self.reminders)
            r = self.client.post(self.url + "/sync/push", json={"state": snap, "if_hash": data.get("hash", "")})
            if r.status_code == 409:  # debesyje ką tik kas nors pasikeitė – pasiimame ir bandome dar kartą
                continue
            r.raise_for_status()
            self.last_ok = time.time()
            self.last_error = ""
            return True
        return False

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="jarvis-cloud-sync", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while True:
            try:
                self.sync_once()
            except Exception as exc:  # debesis nepasiekiamas – bandysime po minutės
                if str(exc) != self.last_error:
                    log.warning("Debesies sinchronizacija nepavyko: %s", exc)
                self.last_error = str(exc)
            if self._stop.wait(self.interval):
                return
