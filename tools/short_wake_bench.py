"""Vien „Jarvis“ (be komandos): kaip jį patikimai išgirsti iš toliau ir nepabusti nuo kitų trumpų žodžių.

    python tools/short_wake_bench.py --out DIR --model models/whisper-lt [--fleurs 60]

Kiekvienam trumpam įrašui: lietuviško modelio tekstas ir vardo tikimybė, savo teksto tikimybė (palyginimui) ir ką
girdi įprastas Whisper su užuomina bei be jos. Ribos renkamos pagal lietuviškus balsus („derinimas“), o tikrinama
kitais, derinant nenaudotais balsais („patikra“). Rezultatai: DIR/short.json ir santrauka."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stt_bench as B  # noqa: E402

TUNE = ("lt-LT-LeonasNeural", "lt-LT-OnaNeural")
CHECK = ("en-US-AndrewMultilingualNeural", "en-US-AvaMultilingualNeural", "de-DE-FlorianMultilingualNeural",
         "fr-FR-VivienneMultilingualNeural")
RATES = ("-15%", "+0%", "+15%")
NAMES = ["Jarvis.", "Jarvis!", "Jarvis?", "Hey Jarvis.", "Labas, Jarvis."]
OTHERS = ["Taip.", "Ne.", "Gerai.", "Ačiū.", "Jau.", "Garsiau.", "Tyliau.", "Servisas.", "Jurgis.", "Arvydas.", "Nervai.",
          "Darbas.", "Jardas.", "Jis.", "Jie vis.", "Vis tiek.", "Ką darai?", "Kur jis?", "Gervės.", "Tarvydas.", "Žirnis.",
          "Javai.", "Jau vis.", "Dar vis.", "Jonas.", "Mama.", "Žarnos.", "Jazmina.", "Einam.", "Palauk.", "Jo jo.",
          "Tarnas.", "Sergi?", "Dervos.", "Marius.", "Jautis.", "Jaras.", "Dainius.", "Vakaras.", "Jausmas."]


def clip(out: Path, text: str, voice: str, rate: str) -> np.ndarray:
    import edge_tts
    import miniaudio

    path = out / f"short-{abs(hash_(text + voice + rate)):x}.mp3"
    if not path.exists():
        async def speak():
            data = b""
            async for chunk in edge_tts.Communicate(text, voice, rate=rate).stream():
                if chunk["type"] == "audio":
                    data += chunk["data"]
            return data
        path.write_bytes(asyncio.run(speak()))
    d = miniaudio.decode(path.read_bytes(), output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=B.RATE)
    return np.asarray(d.samples, dtype=np.float64) / 32768


def hash_(text: str) -> int:
    import zlib

    return zlib.crc32(text.encode())


def clips(out: Path, fleurs: int):
    rng = np.random.default_rng(7)
    for group, voices in (("derinimas", TUNE), ("patikra", CHECK)):
        for voice in voices:
            for wake, texts in ((True, NAMES), (False, OTHERS)):
                for text in texts:
                    for rate in RATES if wake else RATES[1:2]:
                        x = clip(out, text, voice, rate)
                        for name, y in (("svaru", x), ("toli", B.far(x, rng)), ("muzika", B.music(x, rng))):
                            yield group, wake, name, voice, text, B.pcm(y)
    for i, it in enumerate(B.fleurs(out, fleurs) if fleurs else []):  # trumpos tikrų žmonių kalbos atkarpos
        x = it["audio"].astype(np.float64) / 32768
        for _ in range(4):
            n = int(rng.uniform(0.5, 1.5) * B.RATE)
            at = int(rng.integers(0, max(1, x.size - n)))
            part = np.concatenate([np.zeros(4000), x[at:at + n], np.zeros(11000)])
            for name, y in (("svaru", part), ("toli", B.far(part, rng))):
                yield ("derinimas", "patikra")[i % 2], False, name, "fleurs", it["text"], B.pcm(y)
    for i in range(40):  # vien fonas be kalbos
        x = np.zeros(int(rng.uniform(0.8, 2.0) * B.RATE))
        noise = rng.normal(size=x.size) * rng.uniform(0.005, 0.05)
        y = noise if i % 2 else B.music(rng.normal(size=x.size) * 0.05, rng)
        yield ("derinimas", "patikra")[i // 20], False, "fonas", "-", "(nieko)", B.pcm(y)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--fleurs", type=int, default=60)
    p.add_argument("--compute", default="int8_float16")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    from faster_whisper.tokenizer import Tokenizer

    from jarvis.voice.assistant import sounds_like_wake, split_wake
    from jarvis.voice.stt import BASE_MODEL, WhisperSTT, _plain

    lt = WhisperSTT(args.model, "cuda", args.compute)
    base = WhisperSTT(BASE_MODEL, "cuda", args.compute)
    m = lt._model
    tok = Tokenizer(m.hf_tokenizer, True, task="transcribe", language="lt")

    def logp(enc, text, frames):
        ids = tok.encode(text)
        if not ids:
            return None
        probs = m.model.align(enc, tok.sot_sequence, [ids], frames)[0].text_token_probs[:len(ids)]
        return round(float(np.sum(np.log(np.maximum(probs, 1e-10)))), 2)

    rows = []
    for group, wake, name, voice, text, audio in clips(args.out, args.fleurs):
        x = audio.astype(np.float32) / 32768
        seen = []
        encode = m.encode
        m.encode = lambda f, _e=encode: seen.append(_e(f)) or seen[-1]
        try:
            t0 = time.perf_counter()
            raw = " ".join(s.text.strip() for s in m.transcribe(
                x, language="lt", beam_size=5, vad_filter=True, condition_on_previous_text=False,
                without_timestamps=True)[0] if s.no_speech_prob < 0.6)
            t1 = time.perf_counter()
        finally:
            m.encode = encode
        row = {"group": group, "wake": wake, "set": name, "voice": voice, "ref": text, "s": round(x.size / B.RATE, 2),
               "lt": raw, "now": lt.transcribe(audio), "t_lt": round((t1 - t0) * 1000)}
        if seen:
            frames = min(3000, max(100, x.size // 160))
            first = raw.split()[0] if raw.split() else ""
            hello = first if _plain(first) in ("hey", "hei", "ei", "ej", "jei", "labas") else ""
            row["lp_name"] = logp(seen[0], (hello + " jarvis").strip(), frames)
            row["lp_own"] = logp(seen[0], raw, frames) if raw else None
        t0 = time.perf_counter()
        row["base"] = base.transcribe(audio)
        t1 = time.perf_counter()
        row["base_plain"] = base.transcribe_unprompted(audio)
        row["t_base"], row["t_plain"] = round((t1 - t0) * 1000), round((time.perf_counter() - t1) * 1000)
        rows.append(row)
    (args.out / "short.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")

    def named(t):
        return split_wake(t) is not None

    def like(t):
        return sounds_like_wake(t)

    rules = {"dabar (lietuviškas)": lambda r: named(r["now"]), "senas Whisper": lambda r: named(r["base"]),
             "senas su patikra be užuominos": lambda r: named(r["base"]) and like(r["base_plain"]),
             "dabar ARBA senas": lambda r: named(r["now"]) or named(r["base"]),
             "dabar ARBA senas su patikra": lambda r: named(r["now"]) or (named(r["base"]) and like(r["base_plain"]))}
    for limit in (0, -2, -4, -6, -8, -10):
        rules[f"dabar ARBA vardas–tekstas > {limit}"] = lambda r, k=limit: named(r["now"]) or (
            r.get("lp_own") is not None and r["lp_name"] - r["lp_own"] > k)
    for title, rule in rules.items():
        print(f"\n{title}")
        for group in ("derinimas", "patikra"):
            parts = []
            for only in ("Jarvis", "Hey", "Labas"):
                for name in ("svaru", "toli", "muzika"):
                    pos = [r for r in rows if r["wake"] and r["group"] == group and r["set"] == name
                           and r["ref"].startswith(only)]
                    parts.append(f"{only}/{name} {sum(map(rule, pos))}/{len(pos)}")
            neg = [r for r in rows if not r["wake"] and r["group"] == group]
            bad = [r for r in neg if rule(r)]
            print(f"  {group}: " + "  ".join(parts) + f"  | netikri {len(bad)}/{len(neg)}")
            print("     ", "; ".join(f"{r['ref'][:25]}/{r['set']}/{r['voice'][:8]}" for r in bad[:12]))
    for key in ("t_lt", "t_base", "t_plain"):
        print(key, "mediana", np.median([r[key] for r in rows]), "ms")


if __name__ == "__main__":
    main()
