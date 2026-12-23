"""Lietuvių kalbos atpažinimo palyginimas: dabartinis Whisper, lietuviškas Whisper (CTranslate2) ir Gemini.

    python tools/stt_bench.py --out DIR --model turbo=large-v3-turbo --model lt=C:\\kelias\\agirdi-ct2 [--gemini] [--fleurs 60]

Garsas: (1) Jarvio komandos dviem Edge balsais – švariai, „iš toliau“ (aidas, tylu, triukšmas) ir per muziką primenantį
foną; (2) FLEURS lt – tikrų žmonių sakiniai. Rezultatai: DIR/results.json ir santrauka ekrane.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import csv
import io
import json
import os
import re
import sys
import tarfile
import time
import unicodedata
import urllib.request
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

RATE = 16000
COMMANDS = [
    "Jarvis, paleisk pirmą vaizdo įrašą.", "Jarvis, parašyk žinutę Onutei, kad vėluosiu.",
    "Jarvis, paleisk siurblį robotą.", "Jarvis, sustabdyk ir grąžink siurblį į bazę.",
    "Jarvis, pritildyk televizorių iki aštuonių.", "Jarvis, padaryk kompiuterio garsą šešiasdešimt.",
    "Jarvis, įjunk televizorių ir paleisk kalėdines dainas.", "Jarvis, per televizorių pakeisk dainą.",
    "Jarvis, išjunk kompiuterį.", "Jarvis, uždaryk YouTube, kur groja muzika.",
    "Jarvis, koks bus oras rytoj?", "Jarvis, ar rytoj žaidžia Žalgiris?", "Jarvis, įjunk Go3 per televizorių.",
    "Jarvis, atidaryk Raid.", "Jarvis, sustabdyk muziką.", "Jarvis, paleisk vėl muziką.",
    "Jarvis, primink po dvidešimt minučių išjungti orkaitę.", "Jarvis, ką turiu šiandien kalendoriuje?",
    "Jarvis, paskambink mamai.", "Jarvis, įrašyk į pirkinių sąrašą pieną ir duoną.",
    "Pakartok dar kartą, neišgirdau.", "Ne, aš sakiau įjungti kitą dainą.", "Gerai, ačiū, užteks.",
    "O kodėl televizorius neįsijungė?",
]
VOICES = ("lt-LT-LeonasNeural", "lt-LT-OnaNeural")
FLEURS = "https://huggingface.co/datasets/google/fleurs/resolve/main/data/lt_lt/"
UNITS = {"nulis": 0, "vienas": 1, "du": 2, "trys": 3, "keturi": 4, "penki": 5, "šeši": 6, "septyni": 7, "aštuoni": 8,
         "aštuonių": 8, "dešimt": 10, "dvidešimt": 20, "trisdešimt": 30, "šešiasdešimt": 60}


def norm(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text.lower())
    words = re.sub(r"[^\w\s]", " ", text).split()
    return [str(UNITS[w]) if w in UNITS else w for w in words]


def distance(a: list, b: list) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def far(x: np.ndarray, rng) -> np.ndarray:
    """Kaip iš kito kambario galo: aidas, tylus balsas, triukšmas (~10 dB)."""
    n = int(0.35 * RATE)
    ir = rng.normal(size=n) * np.exp(-np.arange(n) / (0.07 * RATE)) * 0.25
    ir[0] = 1.0
    y = np.convolve(x, ir)[: x.size + n]
    return mix(y * 0.12 / max(1e-6, np.abs(y).max()), rng.normal(size=y.size), 10)


def music(x: np.ndarray, rng) -> np.ndarray:
    """Fonas su akordais ir ritmu (~5 dB tyliau už balsą)."""
    t = np.arange(x.size) / RATE
    bg = np.zeros(x.size)
    for k, root in enumerate((220, 174.6, 261.6, 196)):
        on = ((t // 1.0) % 4) == k
        for m in (1, 1.25, 1.5, 2, 3):
            bg += on * np.sin(2 * np.pi * root * m * t) / m
    bg += rng.normal(size=x.size) * np.exp(-((t % 0.5) / 0.04)) * 3
    return mix(x * 0.4, bg, 5)


def mix(x, noise, snr_db):
    gain = np.sqrt(np.mean(x**2) / (np.mean(noise**2) + 1e-12) / 10 ** (snr_db / 10))
    return x + noise * gain


def pcm(x: np.ndarray) -> np.ndarray:
    return (np.clip(x, -1, 1) * 32767).astype(np.int16)


def wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE), w.writeframes(audio.tobytes())
    return buf.getvalue()


async def speak(text: str, voice: str) -> bytes:
    import edge_tts

    out = b""
    async for chunk in edge_tts.Communicate(text, voice).stream():
        if chunk["type"] == "audio":
            out += chunk["data"]
    return out


def commands(cache: Path) -> list[dict]:
    import miniaudio

    rng, items = np.random.default_rng(1), []
    for i, text in enumerate(COMMANDS):
        for voice in VOICES:
            path = cache / f"{i:02d}-{voice}.mp3"
            if not path.exists():
                path.write_bytes(asyncio.run(speak(text, voice)))
            dec = miniaudio.decode(path.read_bytes(), output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1,
                                   sample_rate=RATE)
            x = np.asarray(dec.samples, dtype=np.float64) / 32768
            for name, y in (("svaru", x), ("toli", far(x, rng)), ("muzika", music(x, rng))):
                items.append({"set": name, "text": text, "audio": pcm(y)})
    return items


def fleurs(cache: Path, count: int) -> list[dict]:
    tsv, tar = cache / "test.tsv", cache / "test.tar.gz"
    for path, url in ((tsv, "test.tsv"), (tar, "audio/test.tar.gz")):
        if not path.exists():
            urllib.request.urlretrieve(FLEURS + url, path)
    rows, seen = {}, set()
    for r in csv.reader(tsv.open(encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE):
        if r[0] not in seen and len(rows) < count:  # vienas įrašas sakiniui
            seen.add(r[0])
            rows[r[1]] = r[2]
    items = []
    with tarfile.open(tar) as t:
        for m in t:
            text = rows.get(Path(m.name).name)
            if text and m.isfile():
                with wave.open(io.BytesIO(fix_wav(t.extractfile(m).read()))) as w:
                    items.append({"set": "fleurs", "text": text,
                                  "audio": np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)})
    return items


def fix_wav(data: bytes) -> bytes:
    """FLEURS WAV būna float32 – wave modulis jų neskaito, todėl perrašoma į int16."""
    fmt = data.find(b"fmt ") + 8
    if int.from_bytes(data[fmt:fmt + 2], "little") != 3:
        return data
    at = data.find(b"data")
    size = int.from_bytes(data[at + 4:at + 8], "little")
    return wav_bytes(pcm(np.frombuffer(data[at + 8:at + 8 + size], dtype="<f4")))


def gemini(audio: np.ndarray, words: list[str]) -> str:
    body = {"contents": [{"parts": [{"inlineData": {"mimeType": "audio/wav",
                                                      "data": base64.b64encode(wav_bytes(audio)).decode()}}]}],
            "generationConfig": {"audioTranscriptionConfig": {"languageCodes": ["lt-LT"], "customVocabulary": words}}}
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-transcribe:generateContent",
        json.dumps(body).encode(), {"x-goog-api-key": os.environ["GEMINI_API_KEY"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.load(r)
    return " ".join(p.get("text", "") for c in out.get("candidates", []) for p in c["content"].get("parts", [])).strip()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model", action="append", default=[], help="vardas=modelis ar aplankas")
    p.add_argument("--device", default="cuda")
    p.add_argument("--compute", default="int8_float16")
    p.add_argument("--fleurs", type=int, default=60)
    p.add_argument("--gemini", action="store_true")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    from dotenv import load_dotenv

    from jarvis.voice.stt import WhisperSTT, clean

    load_dotenv(Path.cwd() / ".env")
    items = commands(args.out) + (fleurs(args.out, args.fleurs) if args.fleurs else [])
    engines = {}
    words = []
    for spec in args.model:
        name, _, path = spec.partition("=")
        stt = WhisperSTT(path, args.device, args.compute)
        words = stt.hotwords.split()
        print(name, "vaizdo plokštė:", stt.on_gpu, flush=True)
        engines[name] = stt.transcribe
        engines[name + " be užuominų"] = lambda a, s=stt: clean(s._run_lang(a.astype(np.float32) / 32768.0, "lt"))
    if args.gemini:
        engines["gemini"] = lambda a: gemini(a, words)
    results, summary = [], []
    for name, run in engines.items():
        stats = {}
        for item in items:
            start = time.perf_counter()
            try:
                heard = run(item["audio"])
            except Exception as exc:  # pvz. Gemini limitas
                print(name, type(exc).__name__, str(exc)[:150], flush=True)
                stats.setdefault(item["set"], []).append(None)
                continue
            ms = (time.perf_counter() - start) * 1000
            ref, hyp = norm(item["text"]), norm(heard)
            stats.setdefault(item["set"], []).append((distance(ref, hyp), len(ref), ref == hyp, ms))
            results.append({"engine": name, "set": item["set"], "ref": item["text"], "heard": heard, "ms": round(ms)})
        for kind, rows in stats.items():
            ok = [r for r in rows if r]
            if ok:
                summary.append(f"{name:22} {kind:7} n={len(ok):3} klaidos={len(rows) - len(ok)} "
                               f"WER={100 * sum(r[0] for r in ok) / sum(r[1] for r in ok):5.1f}% "
                               f"tikslios={100 * sum(r[2] for r in ok) / len(ok):4.0f}% "
                               f"mediana={np.median([r[3] for r in ok]):5.0f} ms")
                print(summary[-1], flush=True)
    (args.out / "results.json").write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False,
                                                      indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
