"""Galutinis „antros ausies“ patikrinimas tikru keliu (WhisperSTT.transcribe_wake + split_wake).

    python tools/short_wake_check.py --out DIR --model models/whisper-lt [--limits]

--limits: iš DIR/scores.json – kiek vardų ir netikrų pabudimų būtų su įvairiomis SECOND_LOGP ribomis (be GPU)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import short_wake_bench as S  # noqa: E402
import short_wake_scores as Z  # noqa: E402
import stt_bench as B  # noqa: E402

from jarvis.voice.assistant import split_wake  # noqa: E402
from jarvis.voice.stt import WhisperSTT  # noqa: E402


def kind(group, voice, text, wake):
    if group == "komandos":
        return "komanda"
    return text.split()[0].strip(".,!?") if wake else {"fleurs": "tikra kalba", "-": "fonas"}.get(voice, "trumpas žodis")


def limits(out: Path) -> None:
    rows = json.loads((out / "scores.json").read_text(encoding="utf-8"))
    for limit in (-6, -7, -8, -9, -10, -11, -12, -14):
        hit, total = Counter(), Counter()
        for r in rows:
            key = ("" if r["wake"] else "NETIKRI ") + kind(r["group"], r["voice"], r["ref"], r["wake"]) + (
                "/" + r["set"] if r["wake"] else "")
            total[key] += 1
            hit[key] += split_wake(r["now"]) is not None or (
                r.get("base_abs", -99) >= limit and split_wake(r["base"]) is not None)
        print(limit, "  ".join(f"{k} {hit[k]}/{total[k]}" for k in total))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model")
    p.add_argument("--limits", action="store_true")
    args = p.parse_args()
    if args.limits:
        return limits(args.out)
    stt = WhisperSTT(args.model, "cuda", "int8_float16")
    print("antra ausis:", stt.load_second_ear())
    hit, total, exact, times = Counter(), Counter(), Counter(), {True: [], False: []}
    everything = [*S.clips(args.out, 60), *Z.commands(args.out)]
    for i, (group, wake, name, voice, text, audio) in enumerate(everything):
        what = kind(group, voice, text, wake)
        if what not in ("komanda", "Jarvis") and i % 3:  # trečdalio užtenka: ribos jau parinktos iš visų
            continue
        start = time.perf_counter()
        command = split_wake(heard := stt.transcribe_wake(audio))
        times[command is not None].append((time.perf_counter() - start) * 1000)
        key = (wake, what, name)
        total[key] += 1
        hit[key] += command is not None
        if wake:
            said = B.norm(text)[1:] if what == "komanda" else []
            exact[key] += command is not None and B.norm(command) == said
        if (command is not None) != wake or (wake and what != "komanda" and command):
            print("KLAIDA", key, voice, "|", text, "=>", heard)
    for key in total:
        print(key, f"pažadino {hit[key]}/{total[key]}", f"komanda tiksli {exact[key]}" if key[0] else "")
    for named, ms in times.items():
        print("su vardu" if named else "be vardo", f"mediana {np.median(ms):.0f} ms, 90 % {np.percentile(ms, 90):.0f} ms")


if __name__ == "__main__":
    main()
