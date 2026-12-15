"""Balso pasirinkimas: --samples (paklausyti visų balsų), --compare-tts (Gemini modeliai ta pačia fraze)
ir --design-voice (susikurti savo balsą su Gemini).

Pavyzdžiai išsaugomi cache/voice-samples/, kad juos būtų galima perklausyti ar nusiųsti į telefoną.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from ..config import ROOT, ConfigError
from ..voices import PRESETS

OUT_DIR = ROOT / "cache" / "voice-samples"
CANDIDATES = "gemini_voice_candidates.txt"  # data/: vardas=voice_id, sukurti su --design-voice
LT_LINE = ("Laba diena, pone. Visos sistemos veikia normaliai, o oras šiandien, deja, nelabai draugiškas. "
           "Ar paruošti jums kavos?")
EN_LINE = ("Good afternoon, sir. All systems are running smoothly, though I'm afraid the weather is rather "
           "less cooperative. Shall I put the kettle on?")
# Paruošti Gemini balsai, kurie labiausiai tinka ramiam vyriškam liokajui
GEMINI_PREBUILT = ("Charon", "Algieba", "Iapetus", "Sadaltager", "Schedar")


def _data_dir() -> Path:
    path = Path(os.environ.get("JARVIS_DATA_DIR", "data").strip() or "data")
    return path if path.is_absolute() else ROOT / path


def _key() -> str:
    return (os.environ.get("GEMINI_API_KEY", "") or os.environ.get("JARVIS_GEMINI_KEY", "")).strip()


def _fx() -> bool:
    return os.environ.get("JARVIS_VOICE_FX", "jarvis").strip().lower() != "none"


def _play(audio: bytes) -> None:
    try:
        from .assistant import _decode_mp3
        from .audio import Speaker

        samples, rate = _decode_mp3(audio)
        Speaker(os.environ.get("JARVIS_SPEAKER_DEVICE") or None).play_pcm(samples, rate)
    except Exception as exc:  # be garsiakalbių – užtenka išsaugoto failo
        print(f"   (nepavyko paleisti: {exc})")


def _save(name: str, audio: bytes) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ext = "wav" if audio[:4] == b"RIFF" else "mp3"
    path = OUT_DIR / f"{name}.{ext}"
    path.write_bytes(audio)
    return path


def _candidates() -> dict[str, str]:
    try:
        lines = (_data_dir() / CANDIDATES).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    return dict(line.split("=", 1) for line in lines if "=" in line)


def samples() -> int:
    """Ta pati frazė visais balsais: Edge (nemokami), paruošti Gemini balsai ir savi sukurti balsai."""
    from .gemini_tts import GeminiTTS
    from .tts import EdgeTTS

    load_dotenv(ROOT / ".env")
    fx = _fx()
    options: list[tuple[str, str, object]] = []
    for v in PRESETS.values():
        if v.engine == "edge":
            options.append((v.key, f"JARVIS_VOICE={v.key}", EdgeTTS(v.edge, v.rate, v.pitch, cache_dir=None, fx=fx)))
    key = _key()
    if key:
        for name in GEMINI_PREBUILT:
            options.append((f"gemini-{name.lower()}", f"JARVIS_VOICE=jarvis, JARVIS_GEMINI_VOICE={name}",
                            GeminiTTS(key, name, cache_dir=None, fx=fx)))
        for name, voice_id in _candidates().items():
            options.append((f"savas-{name}", f"JARVIS_VOICE=jarvis, JARVIS_GEMINI_VOICE={voice_id}",
                            GeminiTTS(key, voice_id, cache_dir=None, fx=fx)))
    else:
        print("Gemini balsų nebus: .env įrašykite GEMINI_API_KEY (nemokamas: aistudio.google.com/apikey).\n")

    for i, (name, setting, tts) in enumerate(options, 1):
        english = name in ("ryan", "thomas")
        print(f"{i}. {name}  ->  {setting}{'  (angliškai)' if english else ''}")
        try:
            audio = tts.synthesize(EN_LINE if english else LT_LINE)
        except Exception as exc:
            print(f"   nepavyko: {exc}")
            continue
        print(f"   {_save(f'{i:02d}-{name}', audio)}")
        _play(audio)
    print("\nPatikusį balsą įrašykite į .env ir perkraukite Jarvis.")
    return 0


def design() -> int:
    """Sukuria 3 originalius britų liokajaus balsus, leidžia paklausyti ir išsirinkti."""
    from .gemini_tts import PERSONAS, GeminiTTS, design_voice, save_voice

    load_dotenv(ROOT / ".env")
    key = _key()
    if not key:
        raise ConfigError("Reikia nemokamo Gemini rakto: aistudio.google.com/apikey → .env GEMINI_API_KEY=...")
    made: dict[str, str] = {}
    for i, (name, description) in enumerate(PERSONAS.items(), 1):
        print(f"{i}. Kuriu balsą „{name}“…")
        try:
            voice_id, preview = design_voice(key, description, f"Jarvis {name}")
        except Exception as exc:
            print(f"   nepavyko: {exc}")
            continue
        made[name] = voice_id
        if preview:
            print(f"   angliškai: {_save(f'savas-{name}-en', preview)}")
            _play(preview)
        try:
            lt = GeminiTTS(key, voice_id, cache_dir=None, fx=_fx()).synthesize(LT_LINE)
            print(f"   lietuviškai: {_save(f'savas-{name}-lt', lt)}")
            _play(lt)
        except Exception as exc:
            print(f"   lietuviškai nepavyko: {exc}")
    if not made:
        return 1
    data = _data_dir()
    data.mkdir(parents=True, exist_ok=True)
    old = _candidates()
    (data / CANDIDATES).write_text("".join(f"{k}={v}\n" for k, v in {**old, **made}.items()), encoding="utf-8")

    names = list(made)
    answer = input(f"\nKurį balsą naudoti? ({', '.join(f'{i}={n}' for i, n in enumerate(names, 1))}, "
                   "Enter – nė vieno): ").strip()
    if answer.isdigit() and 1 <= int(answer) <= len(names):
        path = save_voice(data, made[names[int(answer) - 1]])
        print(f"Išsaugota: {path}. .env nustatykite JARVIS_VOICE=jarvis ir perkraukite Jarvis.")
    else:
        print("Nieko nepakeista. Balsus vėliau perklausysite su --samples.")
    return 0


# Ausies testui: skaičiai, datos, linksniai ir angliški pavadinimai (pastarieji – per tarimo žodyną)
COMPARE_LINE = ("Gerai, pone. Paleidžiu Raid ir įjungiau YouTube televizoriuje. Šiandien gruodžio penkioliktoji, "
                "Vilniuje plius du laipsniai, o rytoj – šlapdriba. Siurbikas baigė tvarkyti svetainę.")


def compare() -> int:
    """Ta pati frazė tuo pačiu balsu skirtingais Gemini modeliais – išsirinkti ausimi (flash / lite / pro)."""
    import time

    from .gemini_tts import MODELS, STYLE, GeminiTTS
    from .settings import load_voice_settings

    load_dotenv(ROOT / ".env")
    key = _key()
    if not key:
        raise ConfigError("Reikia Gemini rakto: aistudio.google.com/apikey → .env GEMINI_API_KEY=...")
    voice = os.environ.get("JARVIS_GEMINI_VOICE", "").strip() or "Charon"
    try:
        voice = load_voice_settings().gemini_voice or voice
    except ConfigError:
        pass
    fx = _fx()
    options = [("flash-senas-stilius", "flash", STYLE)] + [(alias, alias, None) for alias in MODELS]
    print(f"Balsas {voice}. Frazė: {COMPARE_LINE}\n")
    for i, (name, model, style) in enumerate(options, 1):
        tts = GeminiTTS(key, voice, model=model, style=style, cache_dir=None, fx=fx)
        started = time.monotonic()
        try:
            audio = tts.synthesize(COMPARE_LINE)
        except Exception as exc:
            print(f"{i}. {name}: nepavyko: {exc}")
            continue
        took = time.monotonic() - started
        print(f"{i}. {name} ({tts.model}, {took:.1f} s)  ->  {_save(f'palyginimas-{i}-{name}', audio)}")
        _play(audio)
    print("\nPatikusį modelį įrašykite į .env: JARVIS_GEMINI_TTS_MODEL=flash | lite | pro, ir perkraukite Jarvis.")
    return 0
