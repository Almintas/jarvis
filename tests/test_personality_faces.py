from __future__ import annotations

import random
from datetime import datetime

import numpy as np
import pytest
from fastapi.testclient import TestClient

from jarvis.brain import Reply
from jarvis.camera import CameraError
from jarvis.faces import MATCH_THRESHOLD, FaceId, Greeter
from jarvis.personality import MOOD_TTL_S, Personality, detect_mood
from jarvis.push import Ntfy
from jarvis.reminders import Announcer
from jarvis.server import create_app
from jarvis.tools.base import ToolError

from .test_jarvis import TOKEN, make_settings

AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


# ---------- nuotaika ----------

@pytest.mark.parametrize("text,mood", [
    ("Jarvi, esu labai pavargęs", "tired"),
    ("nespėju, rytoj egzaminas", "stressed"),
    ("šiandien man liūdna", "sad"),
    ("blin, vėl neveikia internetas", "angry"),
    ("Valio, pavyko!", "happy"),
    ("pajuokauk", "playful"),
    ("papasakok anekdotą", "playful"),
    ("pavyko, bet esu pavargęs", "tired"),  # neigiama nuotaika svarbesnė
    ("nesu pavargęs", None),
    ("ne liūdna", None),
    ("paleisk Raid", None),
    ("", None),
])
def test_detect_mood(text, mood):
    assert detect_mood(text) == mood


def test_mood_hint_in_context_and_expires():
    clock = Clock()
    p = Personality(humor=1, name="", clock=clock, now=lambda: datetime(2026, 12, 14, 12, 0))
    assert "Charakteris" in p.context() and "pavarg" not in p.context()
    assert p.observe("pavargau, įjunk muziką") == "tired"
    assert "Vartotojas pavargęs" in p.context()
    # Neutrali frazė nuotaikos nepanaikina
    assert p.observe("kiek valandų") == "tired"
    clock.t += MOOD_TTL_S + 1
    assert p.current_mood() is None and "pavargęs" not in p.context()


def test_context_humor_levels_name_and_late_night():
    night = Personality(humor=0, name="Almintai", now=lambda: datetime(2026, 12, 14, 2, 30))
    text = night.context()
    assert "Nejuokauk" in text and "Almintai" in text and "vėlu" in text
    assert "pone" not in text
    assert "sausas, britiškas" in Personality(humor=1, name="").context()


def test_quips_respect_humor_and_mood():
    p = Personality(humor=2, name="", rng=random.Random(1))
    lines = {p.quip("launch", "raid") for _ in range(50)}
    assert lines - {""}  # kartais pajuokauja
    assert any("sėkm" in s.lower() or "mūši" in s or "laimės" in s for s in lines if s)
    p.observe("mane viskas nervina")
    assert {p.quip("launch", "raid") for _ in range(30)} == {""}
    quiet = Personality(humor=0, name="", rng=random.Random(1))
    assert {quiet.spice("Paleidžiu Raid.", "launch", "raid") for _ in range(30)} == {"Paleidžiu Raid."}


def test_greetings_depend_on_time_and_absence():
    now = {"t": datetime(2026, 12, 14, 8, 0)}
    p = Personality(humor=0, name="Almintai", now=lambda: now["t"])
    assert p.greeting() == "Labas rytas, Almintai."
    now["t"] = datetime(2026, 12, 14, 9, 0)
    assert p.greeting(600) in ("Su sugrįžimu, Almintai.", "Labas vėl, Almintai.", "Ir vėl čia, Almintai.")
    assert p.greeting(4 * 3600) == "Su sugrįžimu, Almintai."
    now["t"] = datetime(2026, 12, 15, 2, 0)
    assert p.greeting() == "Labas, Almintai."
    now["t"] = datetime(2026, 12, 16, 20, 0)
    assert p.greeting() == "Labas vakaras, Almintai."


def test_greeting_jokes_never_repeat_back_to_back():
    p = Personality(humor=2, name="", rng=random.Random(3), now=lambda: datetime(2026, 12, 14, 15, 0))
    p.last_greeting_day = "2026-12-14"
    lines = [p.greeting(600) for _ in range(20)]
    assert any(line.count(".") >= 2 for line in lines)  # su juokeliu
    assert not any("pone" in line for line in lines)


# ---------- veidas ----------

class FakeEngine:
    """„Kadras“ – jau atspaudas (vektorius) arba None, jei veido nėra."""

    def embed(self, frame):
        if frame is None:
            return None
        v = np.asarray(frame, dtype=np.float32)
        return v / np.linalg.norm(v)


def person(seed: int, noise: float = 0.05, n: int = 1, rs=None):
    base = np.random.default_rng(seed).normal(size=128)
    rs = rs or np.random.default_rng(seed + 100)
    return [base + rs.normal(size=128) * noise * np.linalg.norm(base) / 11 for _ in range(n)]


class Camera:
    def __init__(self, frames=None, error=False):
        self.frames = frames or []
        self.error = error
        self.calls = 0

    def __call__(self, count, gap):
        self.calls += 1
        if self.error:
            raise CameraError("Kamera nepasiekiama")
        return list(self.frames)[:count] if count <= 3 else list(self.frames)


def make_faces(tmp_path, cam):
    return FaceId(tmp_path, engine=FakeEngine(), frames=cam)


def test_enroll_saves_only_numbers_and_recognizes_owner(tmp_path):
    cam = Camera(person(1, n=10))
    f = make_faces(tmp_path, cam)
    assert not f.enrolled and f.check() is None
    assert "Įsiminiau" in f.enroll()
    files = [p.name for p in (tmp_path / "faces").iterdir()]
    assert files == ["owner.npy"]  # jokių nuotraukų
    # Perkrovus atpažįsta
    f2 = make_faces(tmp_path, Camera(person(1, n=3, rs=np.random.default_rng(7))))
    assert f2.enrolled and f2.check() is True
    f2.frames = Camera(person(2, n=3))
    assert f2.check() is False
    f2.frames = Camera([None, None, None])
    assert f2.check() is None
    f2.frames = Camera(error=True)
    assert f2.check() is None


def test_enroll_errors_and_reenroll(tmp_path):
    f = make_faces(tmp_path, Camera([None] * 10 + person(1, n=2)))
    with pytest.raises(ToolError, match="Nepavyko gerai pamatyti"):
        f.enroll()
    f.frames = Camera(error=True)
    with pytest.raises(ToolError, match="Kamera"):
        f.enroll()
    f.frames = Camera(person(1, n=8))
    f.enroll()
    f.frames = Camera(person(1, n=8, rs=np.random.default_rng(9)))
    assert "Papildžiau" in f.enroll() and len(f.embeddings) == 16
    f.frames = Camera(person(5, n=8))
    with pytest.raises(ToolError, match="nepanašus"):
        f.enroll()
    assert "Pamiršau" in f.forget()
    assert not f.enrolled and not (tmp_path / "faces" / "owner.npy").exists()
    assert "neprisimenu" in f.forget()


def test_threshold_is_sane():
    assert 0.3 < MATCH_THRESHOLD < 0.6


@pytest.mark.parametrize("text,action", [
    ("Jarvis, išmok mano veidą", "enroll"),
    ("įsimink mano veidą", "enroll"),
    ("prisimink mano veidą", "enroll"),
    ("išmok mano veidą dar kartą", "enroll"),
    ("pamiršk mano veidą", "forget"),
    ("ištrink mano veidą", "forget"),
    ("ar atpažįsti mano veidą?", "status"),
    ("ar atpažįsti mane?", "check"),
    ("ar matai mane", "check"),
])
def test_face_phrases(tmp_path, text, action):
    assert make_faces(tmp_path, Camera()).match(text) == ("face_id", {"action": action})


@pytest.mark.parametrize("text", ["prisimink, kad mėgstu picą", "kaip atrodo mano veidas", "išmok angliškai"])
def test_not_face_phrases(tmp_path, text):
    assert make_faces(tmp_path, Camera()).match(text) is None


# ---------- pasisveikinimas ----------

class Pc:
    def __init__(self):
        self.idle = 0.0
        self.locked = False
        self.playing = False


def make_greeter(tmp_path, owner=True, armed=False):
    cam = Camera(person(1, n=10))
    faces = make_faces(tmp_path, cam)
    faces.enroll()
    faces.frames = Camera(person(1 if owner else 2, n=3, rs=np.random.default_rng(4)))
    pc, clock, ann = Pc(), Clock(), Announcer()
    guard = type("G", (), {"armed": armed})()
    p = Personality(humor=0, name="", now=lambda: datetime(2026, 12, 14, 14, 0))
    p.last_greeting_day = "2026-12-14"
    g = Greeter(faces, p, ann, guard, away_s=600, cooldown_s=600, idle_seconds=lambda: pc.idle,
                is_locked=lambda: pc.locked, media_playing=lambda: pc.playing, clock=clock, background=False,
                sleep=lambda s: None)
    return g, pc, clock, ann


def test_greets_owner_on_first_activity_and_after_absence(tmp_path):
    g, pc, clock, ann = make_greeter(tmp_path)
    assert g.tick() is True  # Jarvis ką tik paleistas: pirmas prisėdimas
    items = ann.since(0)["items"]
    assert len(items) == 1 and items[0]["kind"] == "greeting" and items[0]["only"] == "pc"
    assert not g.tick()  # sėdi toliau – nesisveikina
    pc.idle = 700
    clock.t += 700
    assert not g.tick() and g.away
    pc.idle = 1
    clock.t += 5
    assert g.tick() is True
    assert len(ann.since(0)["items"]) == 2


def test_lock_counts_as_away_and_cooldown(tmp_path):
    g, pc, clock, ann = make_greeter(tmp_path)
    g.tick()
    pc.locked = True
    clock.t += 60
    g.tick()
    pc.locked = False
    pc.idle = 0
    clock.t += 60
    assert not g.tick()  # per greitai po pasisveikinimo
    pc.locked = True
    clock.t += 700
    g.tick()
    pc.locked = False
    assert g.tick() is True


def test_watching_movie_is_not_away(tmp_path):
    g, pc, clock, ann = make_greeter(tmp_path)
    g.tick()
    pc.playing = True
    pc.idle = 1200
    clock.t += 1200
    assert not g.tick() and not g.away
    pc.idle = 0
    assert not g.tick()
    assert len(ann.since(0)["items"]) == 1


def test_no_greeting_for_stranger_or_when_guard_armed(tmp_path):
    g, *_, ann = make_greeter(tmp_path / "a", owner=False)
    g.tick()
    assert ann.since(0)["items"] == []
    g, *_, ann = make_greeter(tmp_path / "b", armed=True)
    assert not g.tick()
    assert ann.since(0)["items"] == []


def test_not_enrolled_or_disabled_never_uses_camera(tmp_path):
    cam = Camera(person(1, n=3))
    faces = make_faces(tmp_path, cam)
    g = Greeter(faces, Personality(humor=0, name=""), Announcer(), idle_seconds=lambda: 0.0,
                is_locked=lambda: False, background=False)
    assert not g.tick() and cam.calls == 0
    faces.frames = Camera(person(1, n=10))
    faces.enroll()
    g.enabled = False
    assert not g.tick()


def test_greeting_reaches_pc_only():
    ann = Announcer()
    sent = []
    ntfy = Ntfy("tema", post=lambda *a, **k: sent.append(k), background=False)
    ann.listeners.append(ntfy)
    ann.add("Labas rytas.", kind="greeting", only="pc")
    ann.add("Priminimas", kind="reminder")
    assert [i["text"] for i in ann.since(0, "pc")["items"]] == ["Labas rytas.", "Priminimas"]
    phone = ann.since(0, "phone")
    assert [i["text"] for i in phone["items"]] == ["Priminimas"] and phone["last_id"] == 2
    assert len(sent) == 1


# ---------- serveris ----------

class SpyBrain:
    def __init__(self):
        self.contexts = []
        self.context = None

    def handle(self, text):
        self.contexts.append(self.context())
        return Reply("Gerai.")


def test_server_mood_reaches_claude_and_face_phrase_beats_memory(tmp_path):
    brain = SpyBrain()
    faces = make_faces(tmp_path / "f", Camera(person(1, n=10)))
    c = TestClient(create_app(make_settings(tmp_path), brain=brain, faces=faces))
    c.post("/command", json={"text": "esu visiškai pavargęs, ką man daryti?"}, headers=AUTH)
    assert "Vartotojas pavargęs" in brain.contexts[-1] and "Charakteris" in brain.contexts[-1]
    body = c.post("/command", json={"text": "prisimink mano veidą"}, headers=AUTH).json()
    assert "Įsiminiau tavo veidą" in body["reply"] and faces.enrolled
    assert c.app.state.daily.memory.facts == []
    phone = c.get("/announcements", headers={**AUTH, "X-Jarvis-Source": "phone"}).json()
    c.app.state.daily.announcer.add("Labas.", kind="greeting", only="pc")
    assert c.get("/announcements", headers={**AUTH, "X-Jarvis-Source": "phone"}).json()["items"] == phone["items"]
    assert c.get("/announcements", headers=AUTH).json()["items"][-1]["text"] == "Labas."
