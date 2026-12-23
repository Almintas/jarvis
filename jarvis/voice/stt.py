"""Kalbos atpažinimas jūsų kompiuteryje su Whisper (faster-whisper). Nemokama, veikia be interneto
(modelis atsisiunčiamas vieną kartą, ~1,6 GB)."""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("jarvis.voice")

SAMPLE_RATE = 16000

# Užuomina Whisper'iui: kokie žodžiai tikėtini. Padeda teisingai užrašyti „Jarvis“ ir „Raid“.
# Neutralus sakinys: Whisper kartais „pakartoja“ užuominą triukšme, todėl joje neturi būti komandų.
PROMPT = "Pokalbis su asistentu Jarvis."
# Dažni žodžiai, kuriuos Whisper turi užrašyti teisingai (be „Jarvis“, kad triukšme nekiltų pažadinimas)
# (žodžiai paimti iš logs/actions.jsonl: juos Whisper dažniausiai iškraipydavo – „širblin“, „vaidrėšą“, „jūtų“)
HOTWORDS = ("paleisk įjunk uždaryk išjunk atidaryk sustabdyk Raid Siurbikas siurblį bazę YouTube "
            "vaizdo įrašą televizorių garsiau tyliau pauzė")


# Vardai, kuriuos Jarvis dažnai girdi (kanalai, komandos, paslaugos): be užuominos Whisper juos rašo
# lietuviškai „kaip girdisi“ ir paieška tada nieko neranda
# Be sporto komandų: užuominoje „Žalgiris“ Whisper juo užrašydavo kitus žodžius („Jarvis, paleisk“ ->
# „Žalgiris paleisk“, logai 12-23: prašymas „YouTube kompiuteryje“ -> „Žalgiris.“). Savus vardus – per
# JARVIS_STT_HOTWORDS.
NAMES = "Samoška Go3 Armstrong Chrome Spotify Netflix Discord Steam Gmail"
MAX_HOTWORDS = 60  # užuomina dalijasi Whisper „atmintimi“ (~220 žodžių dalių) – per ilga trukdytų


# Raidės, kurių nėra nei lietuvių, nei anglų kalboje (ð, þ, æ, ø, å, ö, ä, ü, á, é, í, ó, ú, ý, ñ, ß…)
FOREIGN = re.compile(r"[ðþæøåöäüáéíóúýñßàèìòùâêîôûçœ]", re.IGNORECASE)
RETRY_PROMPT = "Šnekamoji lietuvių kalba. Klausimai apie kompiuterį, programas ir ekraną."


def foreign_letters(text: str) -> int:
    return len(FOREIGN.findall(text))


def hotwords(extra=()) -> str:
    """Dažni žodžiai + vardai + programų pavadinimai (`extra`) + savi žodžiai iš .env:
    JARVIS_STT_HOTWORDS=Plarium Samoška"""
    words = [*HOTWORDS.split(), *NAMES.split()]
    for item in [*extra, os.environ.get("JARVIS_STT_HOTWORDS", "")]:
        words += str(item).split()
    seen: dict[str, str] = {}
    for word in words:
        if word.lower() != "jarvis":  # kitaip triukšme kiltų netikri pažadinimai
            seen.setdefault(word.lower(), word)
    return " ".join(list(seen.values())[:MAX_HOTWORDS])


def _add_cuda_dll_dirs() -> None:
    """Windows: NVIDIA bibliotekos iš pip paketų (nvidia-cublas-cu12, nvidia-cudnn-cu12) guli
    site-packages/nvidia/*/bin, o ctranslate2 jų ten neieško. Pridedame tuos aplankus."""
    if sys.platform != "win32":
        return
    for base in map(Path, sys.path):
        nvidia = base / "nvidia"
        if not nvidia.is_dir():
            continue
        for bin_dir in nvidia.glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


# Lietuvių kalbai apmokytas Whisper (large-v3-turbo + LIEPA-3, sachmatkris/agirdi, MIT), paverstas CTranslate2
# formatu. Matavimai tools/stt_bench.py: tikslių komandų 50 % -> 90 %, iš toliau 5 % -> 50 %, greitis tas pats.
LT_MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "whisper-lt"
BASE_MODEL = "large-v3-turbo"
BASE_IDLE_S = 600  # gyvo vertimo modelis atlaisvinamas, jei tiek nenaudojamas (vaizdo plokštėje mažai vietos)


def resolve_model(name: str) -> str:
    """„auto“ – lietuviškas modelis, jei jis įkeltas į models/whisper-lt, kitaip įprastas Whisper."""
    if name and name.lower() != "auto":
        return name
    ready = all((LT_MODEL_DIR / f).is_file() for f in ("model.bin", "config.json", "tokenizer.json"))
    return str(LT_MODEL_DIR) if ready else BASE_MODEL


# Lietuviškas modelis rašo mažosiomis, be skyrybos, o svetimus vardus – kaip girdisi
_WAKE_HEARD = {"jarvis", "jarvi", "jervis", "zarvis", "dzarvis", "javis", "javys", "jaris", "jarys", "jarius", "javius"}
_WAKE_BEFORE = {"hey", "hei", "ei", "ej", "labas", "sveikas", "nu"}
_LT_FIXES = tuple((re.compile(rx, re.IGNORECASE), to) for rx, to in (
    (r"\b(?:jau|ju|jū)t[uū][bv]\w*", "YouTube"),
    (r"\b(įjun|išjun)go trys\b", r"\1k Go3"),
    (r"\bgo\s?(?:trys|tris|3)\b", "Go3"),
    (r"\b(paleisk|atidaryk|įjunk|uždaryk|išjunk) (?:raid[ęeėaą]?|reid[ąa]?)$", r"\1 Raid"),
))


def tidy_lt(text: str) -> str:
    """„javis atidaryk jautube“ -> „Jarvis, atidaryk YouTube“."""
    words = text.split()
    at = 1 if words and _plain(words[0]) in _WAKE_BEFORE else 0
    for n in (1, 2):  # vardas kartais perskeliamas: „ją vis paleisk …“
        head = words[at:at + n]
        if len(head) == n and "".join(_plain(w) for w in head) in _WAKE_HEARD:
            words[at:at + n] = ["Jarvis," if len(words) > at + n else "Jarvis"]
            break
    text = " ".join(words)
    for rx, to in _LT_FIXES:
        text = rx.sub(to, text)
    return text[:1].upper() + text[1:]


def _load_whisper(model: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel

    if device != "cpu":
        _add_cuda_dll_dirs()
    # Procesoriui – visi fiziniai branduoliai (numatyta tik 4)
    threads = max(4, (os.cpu_count() or 8) // 2)
    return WhisperModel(model, device=device, compute_type=compute_type, cpu_threads=threads)


class WhisperSTT:
    """Whisper modelis. Su device="auto" pirmiausia bandoma NVIDIA vaizdo plokštė, bet jei jai trūksta
    CUDA bibliotekų (pvz. cublas64_12.dll), automatiškai pereinama prie procesoriaus."""

    def __init__(self, model: str = "large-v3-turbo", device: str = "auto", compute_type: str = "int8",
                 beam_size: int = 5, loader=_load_whisper, extra_words=()):
        self._name, self._compute, self._loader = model, compute_type, loader
        # Lietuviškam modeliui užuominos netinka: su jomis jis vietoj teksto grąžina „ės“
        self.lithuanian = Path(model) == LT_MODEL_DIR
        self._base = None
        self._base_timer: threading.Timer | None = None
        self.hotwords = hotwords(extra_words)
        self.beam_size = beam_size
        self.device = device
        self._model = loader(model, device, compute_type)
        if device != "cpu":
            try:
                self._run(np.zeros(SAMPLE_RATE // 2, dtype=np.float32))  # bandomasis atpažinimas
            except Exception as exc:  # CUDA bibliotekos paaiškėja tik pirmo atpažinimo metu
                self._fallback_to_cpu(exc)

    @property
    def on_gpu(self) -> bool:
        """Ar modelis iš tikrųjų veikia vaizdo plokštėje (su „auto“ ctranslate2 renkasi pats)."""
        if self.device == "cpu":
            return False
        actual = getattr(getattr(self._model, "model", None), "device", None)
        return actual == "cuda" if isinstance(actual, str) else self.device == "cuda"

    def _fallback_to_cpu(self, exc: Exception) -> None:
        log.warning("Whisper per vaizdo plokštę neveikia (%s). Naudoju procesorių.", exc)
        self.device = "cpu"
        self._model = self._loader(self._name, "cpu", self._compute)

    def _run(self, samples: np.ndarray) -> str:
        if self.lithuanian:
            return tidy_lt(self._run_lt(samples))
        text = self._decode(samples, PROMPT, self.hotwords)
        if foreign_letters(text):
            # Logai: „Kokia sem atögi er að kompjútoru að práva.“ – Whisper nuklydo į islandų rašybą.
            # Bandome dar kartą su lietuviška užuomina be angliškų vardų ir imame lietuviškesnį variantą.
            retry = self._decode(samples, RETRY_PROMPT, None)
            if foreign_letters(retry) < foreign_letters(text):
                log.info("Whisper nuklydo į kitą kalbą („%s“), pataisyta: %s", text, retry)
                text = retry
        return text

    def _decode(self, samples: np.ndarray, prompt: str, hotwords: str | None) -> str:
        segments, _ = self._model.transcribe(
            samples,
            language="lt",
            beam_size=self.beam_size,
            vad_filter=True,
            initial_prompt=prompt,
            hotwords=hotwords,
            condition_on_previous_text=False,
        )
        return " ".join(s.text for s in segments if s.no_speech_prob < 0.6)

    def _run_lt(self, samples: np.ndarray, beam_size: int | None = None) -> str:
        # Su laiko žymomis šis modelis praryja frazės pradžią („Jarvis“ -> „vis“)
        segments, _ = self._model.transcribe(samples, language="lt", beam_size=beam_size or self.beam_size,
                                             vad_filter=True, condition_on_previous_text=False,
                                             without_timestamps=True)
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6)

    def _other_languages(self):
        """Modelis kitoms kalboms (gyvas vertimas). Lietuviškas moka tik lietuviškai, todėl prireikus įkeliamas įprastas."""
        if not self.lithuanian:
            return self._model
        if self._base is None:
            log.info("Gyvam vertimui kraunu Whisper „%s“…", BASE_MODEL)
            try:
                self._base = self._loader(BASE_MODEL, self.device, self._compute)
            except Exception as exc:
                if self.device == "cpu":
                    raise
                log.warning("Vertimo modelis netelpa vaizdo plokštėje (%s). Naudoju procesorių.", exc)
                self._base = self._loader(BASE_MODEL, "cpu", "int8")
        if self._base_timer is not None:
            self._base_timer.cancel()
        self._base_timer = threading.Timer(BASE_IDLE_S, self._drop_base)
        self._base_timer.daemon = True
        self._base_timer.start()
        return self._base

    def _drop_base(self) -> None:
        self._base = None

    def _run_lang(self, samples: np.ndarray, language: str, beam_size: int | None = None) -> str:
        if self.lithuanian and language == "lt":
            return tidy_lt(self._run_lt(samples, beam_size))
        segments, _ = self._other_languages().transcribe(samples, language=language, beam_size=beam_size or self.beam_size,
                                             vad_filter=True, condition_on_previous_text=False)
        return " ".join(s.text for s in segments if s.no_speech_prob < 0.6)

    def transcribe_unprompted(self, audio: np.ndarray) -> str:
        """Lietuviškai, bet be užuominos „Pokalbis su asistentu Jarvis“ ir be hotwords.
        Ja tikrinama, ar „Jarvis“ tikrai pasakytas, o ne „pasufleruotas“ užuominos triukšme."""
        if audio.size == 0:
            return ""
        # „Jarvis“ būna frazės pradžioje: užtenka pirmų 2,5 s ir beam 1, kad pažadinimas nevėluotų
        samples = audio[: int(SAMPLE_RATE * 2.5)].astype(np.float32) / 32768.0
        try:
            return clean(self._run_lang(samples, "lt", beam_size=1))
        except Exception as exc:
            if self.device == "cpu":
                raise
            self._fallback_to_cpu(exc)
            return clean(self._run_lang(samples, "lt", beam_size=1))

    def _pick_language(self, samples: np.ndarray, langs: tuple[str, ...]) -> str:
        """Kuria iš `langs` kalbama (gyvas vertimas: lietuvių ar pašnekovo kalba)."""
        _, info = self._other_languages().transcribe(samples, language=None, beam_size=1, vad_filter=True)
        probs = dict(getattr(info, "all_language_probs", None) or [])
        if not probs and getattr(info, "language", None):
            probs = {info.language: getattr(info, "language_probability", 1.0)}
        return max(langs, key=lambda code: probs.get(code, 0.0))

    def transcribe_between(self, audio: np.ndarray, langs: tuple[str, ...]) -> tuple[str, str]:
        """Atpažįsta frazę, kuri gali būti vienos iš `langs` kalbų. Grąžina (tekstas, kalba).

        Whisper renkasi tik tarp šių kalbų, todėl lietuvių kalba nebus palaikyta, pvz., latvių."""
        if audio.size == 0:
            return "", langs[0]
        samples = audio.astype(np.float32) / 32768.0
        try:
            lang = self._pick_language(samples, langs)
            text = self._run(samples) if lang == "lt" else self._run_lang(samples, lang)
        except Exception as exc:
            if self.device == "cpu":
                raise
            self._fallback_to_cpu(exc)
            lang = self._pick_language(samples, langs)
            text = self._run(samples) if lang == "lt" else self._run_lang(samples, lang)
        return clean(text), lang

    def transcribe(self, audio: np.ndarray) -> str:
        """audio: 16 kHz mono int16. Grąžina lietuvišką tekstą (arba tuščią eilutę)."""
        if audio.size == 0:
            return ""
        samples = audio.astype(np.float32) / 32768.0
        try:
            return clean(self._run(samples))
        except Exception as exc:
            if self.device == "cpu":
                raise
            self._fallback_to_cpu(exc)
            return clean(self._run(samples))


def _plain(text: str) -> str:
    import re
    import unicodedata

    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


# Ir atsarginė užuomina: logai 12-23 – „Klausimai apie kompiuterį, programas ir…“, kai nieko nepasakyta
_PROMPT_ECHOES = (_plain(PROMPT), _plain(PROMPT.replace("Jarvis", "")), _plain(RETRY_PROMPT),
                  *(_plain(part) for part in RETRY_PROMPT.split(". ")))


def clean(text: str) -> str:
    text = " ".join(text.split()).strip()
    # Whisper kartais „išgirsta“ užuominą, kai nieko nepasakyta – ir ne visada tiksliai
    # („Pokalbis su asistentu.“, „Korbis su asistentu.“ iš logų)
    import difflib

    plain = _plain(text)
    if any(difflib.SequenceMatcher(None, plain, echo).ratio() >= 0.75 for echo in _PROMPT_ECHOES):
        return ""
    return "" if len(text) < 2 else text
