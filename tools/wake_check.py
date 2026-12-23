"""Galutinis patikrinimas tikru Jarvio keliu (WhisperSTT.transcribe + split_wake): kiek „Jarvis“ išgirsta ir kiek
netikrų pažadinimų. python tools/wake_check.py --out DIR --model models/whisper-lt (įrašai kaip wake_bench.py)."""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stt_bench as B  # noqa: E402
import wake_bench as W  # noqa: E402

from jarvis.voice.assistant import split_wake  # noqa: E402
from jarvis.voice.stt import WhisperSTT  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("--out", type=Path, required=True)
p.add_argument("--model", required=True)
p.add_argument("--compute", default="int8_float16")
args = p.parse_args()
stt = WhisperSTT(args.model, "cuda", args.compute)
hit, total, exact, times = Counter(), Counter(), Counter(), []
for wake, name, voice, text, audio in W.clips(args.out):
    start = time.perf_counter()
    heard = stt.transcribe(audio)
    times.append((time.perf_counter() - start) * 1000)
    command = split_wake(heard)
    key = ("su vardu" if wake else "be vardo", name, voice)
    total[key] += 1
    hit[key] += command is not None
    if wake:
        exact[key] += B.norm(command or "") == B.norm(text)[1:]
    if (command is not None) != wake:
        print("KLAIDA", key, "|", text, "=>", heard)
for key in total:
    print(key, f"pažadino {hit[key]}/{total[key]}", f"komanda tiksli {exact[key]}" if key[0] == "su vardu" else "")
print(f"mediana {np.median(times):.0f} ms, gyva patikra įjungta: {stt.lithuanian}")
