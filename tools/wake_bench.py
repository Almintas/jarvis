"""Ar vardą „Jarvis“ lietuviškame modelyje galima atpažinti pagal garsą, o ne pagal užrašytą tekstą.

    python tools/wake_bench.py --out DIR --model models/whisper-lt

Kiekvienam įrašui: vardo žymų tikimybė (align) keliais rašymo būdais ir tekstas su trumpomis užuominomis. Teigiami įrašai –
stt_bench komandos su „Jarvis“; neigiami – tos pačios be vardo, panašiai prasidedantys sakiniai ir FLEURS."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import stt_bench as B  # noqa: E402

SPELLINGS = ("jarvis", " jarvis", " Jarvis", "Jarvis,")
HINTS = {"p: jarvis": {"initial_prompt": "jarvis"}, "p: jarvis sakinys": {"initial_prompt": "jarvis paleisk muziką"},
         "h: jarvis": {"hotwords": "jarvis"}, "h: vardai": {"hotwords": "jarvis youtube go3 raid"}}
LOOKALIKES = ["Jie vis dar namuose.", "Jurgis nuėjo į parduotuvę.", "Servisas šiandien uždarytas.", "Ją vis matau mieste.",
              "Jie ir vėl pavėlavo.", "Jau vis tiek per vėlu.", "Jardas yra ilgio matas.", "Darvinas rašė apie gyvūnus.",
              "Jai viskas patiko.", "Jaučiu, kad vis dar sergu.", "Dar vis lyja lietus.", "Gervės išskrido į pietus."]


def clips(out: Path):
    import miniaudio

    def load(text, voice, tag):
        path = out / f"{tag}-{voice}.mp3"
        if not path.exists():
            path.write_bytes(asyncio.run(B.speak(text, voice)))
        d = miniaudio.decode(path.read_bytes(), output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1,
                             sample_rate=B.RATE)
        return np.asarray(d.samples, dtype=np.float64) / 32768

    rng = np.random.default_rng(1)
    phrases = [(True, t, f"{i:02d}") for i, t in enumerate(B.COMMANDS) if t.startswith("Jarvis")]
    phrases += [(False, t[8].upper() + t[9:], f"be-{i:02d}") for i, t in enumerate(B.COMMANDS) if t.startswith("Jarvis")]
    phrases += [(False, t, f"pan-{i:02d}") for i, t in enumerate(LOOKALIKES)]
    for wake, text, tag in phrases:
        for voice in B.VOICES:
            x = load(text, voice, tag)
            for name, y in (("svaru", x), ("toli", B.far(x, rng)), ("muzika", B.music(x, rng))):
                yield wake, name, voice[6:-6], text, B.pcm(y)
    if (out / "test.tar.gz").exists():
        for it in B.fleurs(out, 60):
            yield False, "fleurs", "-", it["text"], it["audio"]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model", required=True)
    args = p.parse_args()
    from faster_whisper.tokenizer import Tokenizer

    from jarvis.voice.stt import WhisperSTT

    stt = WhisperSTT(args.model, "cuda", "int8_float16")
    m = stt._model
    tok = Tokenizer(m.hf_tokenizer, True, task="transcribe", language="lt")
    ids = [tok.encode(s) for s in SPELLINGS]
    rows = []
    for wake, name, voice, text, audio in clips(args.out):
        x = audio.astype(np.float32) / 32768
        feats = m.feature_extractor(x)[:, :3000]
        frames = feats.shape[-1]
        full = np.zeros((feats.shape[0], 3000), dtype=feats.dtype) + feats.min()
        full[:, :frames] = feats
        enc = m.encode(full)
        row = {"wake": wake, "set": name, "voice": voice, "ref": text}
        for s, t in zip(SPELLINGS, ids):
            probs = m.model.align(enc, tok.sot_sequence, [t], frames)[0].text_token_probs[:len(t)]
            row[f"logp {s!r}"] = round(float(np.mean(np.log(np.maximum(probs, 1e-10)))), 2)
        base = dict(language="lt", beam_size=5, vad_filter=True, condition_on_previous_text=False, without_timestamps=True)
        row["be"] = " ".join(s.text.strip() for s in m.transcribe(x, **base)[0])
        if name != "fleurs":
            for h, kw in HINTS.items():
                row[h] = " ".join(s.text.strip() for s in m.transcribe(x, **base, **kw)[0])
        rows.append(row)
    (args.out / "wake.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for key in [k for k in rows[0] if k.startswith("logp")]:
        neg = np.array([r[key] for r in rows if not r["wake"]])
        print(f"\n{key}: neigiamų n={len(neg)}, didžiausi {np.sort(neg)[-8:][::-1]}")
        for limit in np.percentile(neg, [95, 98, 99, 100]):
            parts = []
            for name in ("svaru", "toli", "muzika"):
                for voice in ("Leonas", "Ona"):
                    pos = [r[key] for r in rows if r["wake"] and r["set"] == name and r["voice"] == voice]
                    parts.append(f"{name}/{voice} {sum(v > limit for v in pos)}/{len(pos)}")
            print(f"  riba {limit:6.2f} (klaidingi {np.mean(neg > limit):.1%}): " + "  ".join(parts))
    for h in ("be", *HINTS):
        print(f"\n[{h}]")
        for r in [r for r in rows if r.get(h) is not None and r["wake"]][3:120:17]:
            print("  ", r["ref"], "=>", r[h][:90])


if __name__ == "__main__":
    main()
