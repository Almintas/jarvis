"""Antras žingsnis po short_wake_bench.py: ar vardą „Jarvis“ trumpose frazėse atskiria abiejų modelių garso įverčiai.

    python tools/short_wake_scores.py --out DIR --model models/whisper-lt      # suskaičiuoja (naudoja DIR/short.json)
    python tools/short_wake_scores.py --out DIR --analyse                      # tik santrauka iš DIR/scores.json

Balsai padalyti pusiau (lietuviški ir kitakalbiai abiejose pusėse): riba parenkama vienoje, tikrinama kitoje."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import short_wake_bench as S  # noqa: E402
import stt_bench as B  # noqa: E402

LT_NAMES = ("jarvis", "džarvis", "džiarvis", "jervis", "džervis", "javis", "jarvys", "žarvis")
BASE_NAMES = (" Jarvis", " Jarvis.", " Jarvis!", " Jarvis,")
HALF_A = ("Leonas", "Andrew", "Florian")
FEATURES = ("lt_abs", "lt_diff", "base_abs", "base_diff", "hint_abs", "hint_diff")


def commands(out: Path):
    """Visos komandos kitakalbiais balsais (jie vardą taria „Džarvis“) – su vardu ir be jo."""
    rng = np.random.default_rng(11)
    for text in [t for t in B.COMMANDS if t.startswith("Jarvis")][::2]:
        for voice in S.CHECK:
            for wake, said in ((True, text), (False, text[8].upper() + text[9:])):
                x = S.clip(out, said, voice, "+0%")
                for name, y in (("svaru", x), ("toli", B.far(x, rng)), ("muzika", B.music(x, rng))):
                    yield "komandos", wake, name, voice, said, B.pcm(y)


def score_all(args) -> list[dict]:
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.vad import VadOptions, collect_chunks, get_speech_timestamps

    from jarvis.voice.stt import BASE_MODEL, PROMPT, WhisperSTT

    lt, base = (WhisperSTT(m, "cuda", args.compute) for m in (args.model, BASE_MODEL))
    toks = {s: Tokenizer(s._model.hf_tokenizer, True, task="transcribe", language="lt") for s in (lt, base)}
    hint = [toks[base].sot_prev, *toks[base].encode(" " + PROMPT)]

    def encode(stt, speech):
        return stt._model.encode(pad_or_trim(stt._model.feature_extractor(speech)))

    def logps(stt, enc, texts, frames, before=()):
        """Kiekvieno teksto žymų log. tikimybių suma (vienas kodavimas, keli tekstai)."""
        tok, out = toks[stt], []
        for text in texts:
            ids = tok.encode(text)
            if not ids:
                out.append(-99.0)
                continue
            p = stt._model.model.align(enc, [*before, *tok.sot_sequence], [ids], frames)[0].text_token_probs[:len(ids)]
            out.append(float(np.sum(np.log(np.maximum(p, 1e-10)))))
        return out

    old = json.loads((args.out / "short.json").read_text(encoding="utf-8"))
    rows, times = [], []
    for i, (group, wake, name, voice, text, audio) in enumerate(
            [*S.clips(args.out, args.fleurs), *commands(args.out)]):
        if i < len(old):
            row = dict(old[i])
            assert (row["ref"], row["set"], row["voice"]) == (text, name, voice), f"eilutė {i} nesutampa"
        else:
            row = {"group": group, "wake": wake, "set": name, "voice": voice, "ref": text,
                   "s": round(audio.size / B.RATE, 2), "now": lt.transcribe(audio), "base": base.transcribe(audio),
                   "base_plain": base.transcribe_unprompted(audio)}
            row["lt"] = row["now"].lower().strip(" .,!?")
        x = audio.astype(np.float32) / 32768
        parts, _ = collect_chunks(x, get_speech_timestamps(x, VadOptions()))
        speech = np.concatenate(parts) if len(parts) else np.zeros(0, dtype=np.float32)
        row["speech_s"] = round(speech.size / B.RATE, 2)
        if speech.size:
            speech = speech[: int(2.5 * B.RATE)]
            frames = min(3000, max(100, speech.size // 160))
            # palyginimui – pirmi du žodžiai: ilgesnio teksto suma kitaip visada būtų mažesnė
            short = " ".join(row["lt"].split()[:2]) or "…"
            plain = " " + (" ".join(row["base_plain"].split()[:2]) or "…")
            e1 = encode(lt, speech)
            names = logps(lt, e1, LT_NAMES, frames)
            t0 = time.perf_counter()
            e2 = encode(base, speech)
            free = logps(base, e2, (*BASE_NAMES, plain, " " + short.capitalize()), frames)
            with_hint = logps(base, e2, (*BASE_NAMES, plain, " " + short.capitalize()), frames, hint)
            times.append((time.perf_counter() - t0) * 1000)
            k = len(BASE_NAMES)
            row.update(lt_abs=max(names), lt_best=LT_NAMES[int(np.argmax(names))],
                       lt_diff=max(names) - logps(lt, e1, [short], frames)[0],
                       base_abs=max(free[:k]), base_diff=max(free[:k]) - max(free[k:]),
                       hint_abs=max(with_hint[:k]), hint_diff=max(with_hint[:k]) - max(with_hint[k:]))
        rows.append(row)
    print(f"įprasto modelio įverčiai: mediana {np.median(times):.0f} ms")
    (args.out / "scores.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    return rows


def analyse(rows: list[dict]) -> None:
    from jarvis.voice.assistant import split_wake

    rows = [r for r in rows if r["voice"] != "-" or r["ref"] == "(nieko)"]
    y = np.array([r["wake"] for r in rows])
    x = np.array([[r.get(f, -60.0) for f in FEATURES] + [split_wake(r["base"]) is not None] for r in rows], dtype=float)
    now = np.array([split_wake(r["now"]) is not None for r in rows])
    old = x[:, -1] > 0
    half = np.array([any(v in r["voice"] for v in HALF_A) or (r["voice"] in ("fleurs", "-") and i % 2 == 0)
                     for i, r in enumerate(rows)])

    def kind(r):
        if r["group"] == "komandos":
            return "komanda"
        return r["ref"].split()[0].strip(".,!?") if r["wake"] else {"fleurs": "tikra kalba", "-": "fonas"}.get(
            r["voice"], "trumpas žodis")

    kinds = np.array([kind(r) for r in rows])
    sets = np.array([r["set"] for r in rows])

    def show(title, hit, part=None):
        part = np.ones(len(rows), bool) if part is None else part
        pos = [f"{k}/{s} {hit[m].sum()}/{m.sum()}" for k in ("Jarvis", "Hey", "Labas", "komanda")
               for s in ("svaru", "toli", "muzika") if (m := part & y & (kinds == k) & (sets == s)).any()]
        neg = [f"{k} {hit[m].sum()}/{m.sum()}" for k in ("trumpas žodis", "tikra kalba", "fonas", "komanda")
               if (m := part & ~y & (kinds == k)).any()]
        print(f"\n{title}\n   " + "  ".join(pos) + "\n   netikri: " + "  ".join(neg))

    def logistic(a, b):
        mean, sd = a.mean(0), a.std(0) + 1e-9
        z, w = np.c_[(a - mean) / sd, np.ones(len(a))], np.zeros(a.shape[1] + 1)
        for _ in range(50):
            p = 1 / (1 + np.exp(-np.clip(z @ w, -30, 30)))
            grad = z.T @ (p - b) + np.r_[w[:-1], 0]
            w -= np.linalg.solve((z * (p * (1 - p))[:, None]).T @ z + np.diag([*np.ones(a.shape[1]), 1e-6]), grad)
        return lambda q: np.c_[(q - mean) / sd, np.ones(len(q))] @ w, dict(zip([*FEATURES, "base"], w[:-1] / sd)), w

    show("DABAR", now)
    show("SENAS", old)
    show("DABAR ARBA SENAS", now | old)
    choices = {f: [i] for i, f in enumerate(FEATURES)}
    choices |= {"tik lietuviškas modelis (abu)": [0, 1], "įprastas be užuominos (abu)": [2, 3],
                "įprastas su užuomina (abu)": [4, 5], "įprastas viskas": [2, 3, 4, 5], "viskas": list(range(6)),
                "viskas + senas tekstas": list(range(7))}
    for title, cols in choices.items():
        for allowed in (0.005, 0.02):
            hit = np.zeros(len(rows), bool)
            for train in (half, ~half):  # kiekviena pusė vertinama riba, parinkta kitoje
                if len(cols) == 1:
                    s = x[:, cols[0]]
                else:
                    s = logistic(x[train][:, cols], y[train].astype(float))[0](x[:, cols])
                limit = np.quantile(s[train & ~y & ~now], 1 - allowed)
                hit[~train] = s[~train] > limit
            show(f"DABAR ARBA {title}, leista netikrų {allowed:.1%}", now | hit)
    f, weights, w = logistic(x[:, :6], y.astype(float))
    print("\nsvoriai (viskas, visi įrašai):", {k: round(float(v), 3) for k, v in weights.items()})
    s = f(x[:, :6])
    worst = [i for i in np.argsort(-np.where(y, -99, s))[:25]]
    print("panašiausi netikri:", "; ".join(f"{rows[i]['ref'][:18]}/{sets[i]}/{rows[i]['voice'][6:12]} {s[i]:.1f}" for i in worst))
    print("silpniausi tikri:", "; ".join(f"{rows[i]['ref'][:18]}/{sets[i]}/{rows[i]['voice'][6:12]} {s[i]:.1f}"
                                         for i in np.argsort(np.where(y, s, 99))[:25]))
    for f_i, name in enumerate(FEATURES):
        for k in ("Jarvis", "trumpas žodis", "tikra kalba"):
            for st in ("svaru", "toli"):
                m = (kinds == k) & (sets == st)
                print(f"{name:10} {k:14} {st:6}", np.round(np.percentile(x[m, f_i], [5, 25, 50, 75, 95]), 1))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model")
    p.add_argument("--fleurs", type=int, default=60)
    p.add_argument("--compute", default="int8_float16")
    p.add_argument("--analyse", action="store_true")
    args = p.parse_args()
    analyse(json.loads((args.out / "scores.json").read_text(encoding="utf-8")) if args.analyse else score_all(args))


if __name__ == "__main__":
    main()
