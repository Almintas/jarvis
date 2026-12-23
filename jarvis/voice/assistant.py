"""Balso ciklas: „Jarvis“ (arba „Hey Jarvis“) → klausausi → galvoju → kalbu → pasiruošęs.

Du pažadinimo būdai:
- „name“: Whisper nuolat atpažįsta frazes (per vaizdo plokštę ~1 s) ir reaguoja, kai frazė prasideda
  žodžiu „Jarvis“. Galima iškart sakyti „Jarvis, paleisk Raid“.
- „hey“: openWakeWord modelis „Hey Jarvis“, tada signalas ir komanda (tinka procesoriui).

Po atsakymo Jarvis dar kelias sekundes klausosi (JARVIS_FOLLOWUP_S), tad pokalbį galima tęsti
nesakant „Jarvis“. Kol Jarvis kalba, jį galima pertraukti: „Jarvis, užteks“ ar „Jarvis, o rytoj?“
(bargein.py, JARVIS_BARGE_IN). Jei įrašytas savininko balsas (--enroll), į kitų balsus nereaguojama.
„Vertimo režimas“ – kiekviena frazė verčiama: lietuviška į pašnekovo kalbą, pašnekovo – į lietuvių.

Visos dalys (mikrofonas, pažadinimas, atpažinimas, balsas, serveris) perduodamos iš išorės,
todėl ciklą galima testuoti be garso plokštės ir be modelių.
"""

from __future__ import annotations

import itertools
import logging
import queue
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from ..activity import STILL, THINKING, Picker, doing_of  # noqa: F401 (THINKING – ankstesnė sąsaja)
from ..translate import parse as parse_translate
from .audio import FRAME_MS, Endpointer, Segmenter, chime
from .bargein import after_wake
from .client import Answer, ServerError
from .fx import LiveFx
from .gemini_tts import STREAM_RATE
from .stt import NAMES as STT_NAMES

log = logging.getLogger("jarvis.voice")

NOT_HEARD = "Atsiprašau, neišgirdau."
STT_FAILED = "Atsiprašau, nepavyko atpažinti kalbos."


# Kaip Whisper užrašo „Jarvis“ lietuviškame tekste (be diakritikų, mažosiomis)
WAKE_NAMES = {"jarvis", "jarvi", "jarvisai", "jarvisas", "jarvy", "dzarvis", "dzarvi", "dzervis", "zarvis",
              "jervis", "jarviz", "dzarvisai", "charvis"}
GREETINGS = {"hey", "hei", "ei", "ej", "labas", "sveikas", "ok", "okay", "nu", "a"}
# Pokalbio pabaiga: po šių žodžių Jarvis nebeklauso ir nieko neatsako
GOODBYES = {
    "aciu", "aciu labai", "labai aciu", "dekui", "dekoju", "viskas", "viskas aciu", "aciu viskas", "tiek", "tiek to",
    "tiek zinoti", "nieko", "nieko nereikia", "nebereikia", "gerai", "gerai aciu", "ok", "okei", "puiku", "puiku aciu",
    "ne", "ne aciu", "ne nereikia", "gali eiti", "laisvas", "atsisaukiu", "nesvarbu",
}
INTERPRET_IDLE_S = 300  # gyvas vertimas baigiasi, jei 5 min. niekas nekalba
# Kol Claude galvoja ar ieško internete, Jarvis trumpai praneša, kad girdėjo (įgarsinta iš anksto – skamba iškart)
THINKING_AFTER_S = 1.5
# THINKING („Galvoju.“) ir STILL („Vis dar galvoju.“) – pagrindinės frazės; sakomi įvairūs jų variantai (activity.py)
STILL_THINKING_AFTER_S = 9.0
STILL_THINKING = STILL[0]
MAX_STILL = 2  # „Vis dar …“ ne daugiau kaip tiek kartų per vieną atsakymą
ACTIVITY_REPEAT_GAP_S = 6.0  # tas pats veiksmas kartojasi (antra paieška) – pranešti ne dažniau nei tiek
# Garsumo suvienodinimas: Gemini trumpas frazes („Galvoju.“) dažnai įgarsina daug garsiau nei ilgus sakinius.
# Kiekvienas įrašas suvedamas į tą patį vidutinį garsumą (RMS), o „galvoju“ / „ieškau“ – dar tyliau, fone.
TARGET_RMS = 0.08  # ~-22 dBFS: įprastas kalbos garsumas
THINKING_GAIN = 0.5  # „Galvoju.“, „Ieškau internete.“ – tyliau už atsakymą
BURST_WINDOW = 1440  # 60 ms (24 kHz): tiek trunka šūktelėtas skiemuo
BURST_CAP = 1.3  # garsiausia frazės vieta ne daugiau kaip 1,3 karto garsesnė už įprastą jos lygį
MAX_BOOST = 2.0  # tylaus įrašo per daug nestipriname (kad neiškiltų triukšmas)
ACTIVITY_POLL_S = 0.7  # kaip dažnai klausti serverio, ką jis daro
ACTIVITY_GAP_S = 2.5  # ne dažniau nei tiek sekundžių sakyti naują veiksmą
# Sakinys nebaigtas, jei baigiasi jungtuku ar „ee“: lėtai kalbant tarp žodžių būna ilgesnė pauzė
UNFINISHED_TAIL = {"ir", "kad", "o", "bet", "apie", "per", "su", "i", "is", "ar", "nes", "kai", "jeigu", "jei",
                   "kuris", "kuri", "kur", "kaip", "tai", "tipo", "pavyzdziui", "ee", "eee", "em", "emm", "um", "umm",
                   "mm", "mmm", "na", "nu", "the", "and", "to", "of"}
CONTINUE_WAIT_S = 3.0  # kiek laukti tęsinio po nebaigto sakinio
# Pertraukus kalbant („Jarvis, …“): kiek laukti komandos pabaigos, jei ji dar sakoma
INTERRUPT_WAIT_S = 1.5
# „Jarvis, užteks“ – nutildo ir baigia pokalbį
STOP_WORDS = {"uzteks", "gana", "stop", "stok", "sustok", "stabdyk", "tylek", "nutilk", "patylek", "pakaks",
              "pakanka", "baik", "nutrauk", "cst", "ciut", "sss"}
# Ilgas atsakymas įgarsinamas dalimis: pirmas sakinys skamba, kol ruošiamas likusis tekstas
SPLIT_MIN_CHARS = 90
PARALLEL_TTS = 2  # kiek sakinių įgarsinti vienu metu (Gemini leidžia ~10 užklausų per minutę)
# Po pirmo sakinio likusieji jungiami į gabalus iki tiek simbolių: kiekvienas gabalas – viena Gemini užklausa
# (dienos limitas skaičiuoja užklausas, ne simbolius), o pirmas sakinys vis tiek skamba iškart
REST_CHUNK_CHARS = 320
# Srautinis įgarsinimas: groti pradedama, kai susikaupia tiek garso (kad nenutrūktų, jei tinklas stabtels)
STREAM_PREBUFFER_S = 0.4
# Kai frazė trunka tiek sekundžių, jos pradžia atpažįstama iš anksto: jei ji prasideda „Jarvis“, HUD iškart
# rodo „klausausi“ (kitaip, kol žmogus kalba ir frazė atpažįstama, HUD rodydavo „pasiruošęs“).
EARLY_WAKE_S = 1.3
SPOKEN_CHARS_PER_S = 12.5  # apytikslis kalbėjimo greitis (HUD trukmei, kol tikra dar nežinoma)


def _plain(word: str) -> str:
    word = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in word if c.isalnum() and not unicodedata.combining(c))


def split_wake(text: str) -> str | None:
    """Jei frazė prasideda „Jarvis“ (galima su „hey“, „labas“ prieš), grąžina likusią komandą
    (gali būti tuščia). Kitaip None."""
    words = text.split()
    for i, word in enumerate(words[:3]):
        plain = _plain(word)
        if plain in WAKE_NAMES:
            if all(_plain(w) in GREETINGS for w in words[:i]):
                rest = " ".join(words[i + 1:])
                return re.sub(r"^[\s,.!?;:–-]+", "", rest).strip()
            return None
    return None


_WAKE_LIKE = re.compile(r"rv[iy]")


def sounds_like_wake(text: str) -> bool:
    """Laisvesnis „Jarvis“ patikrinimas (be užuominos Whisper rašo „Džiarvis“, „Žarvys“...):
    tarp pirmų 3 žodžių yra žodis, panašus į „Jarvis“."""
    return any(_plain(w) in WAKE_NAMES or _WAKE_LIKE.search(_plain(w)) for w in text.split()[:3])


# Whisper užuominoje (stt.NAMES) esantys vardai. Tęsinyje „Jarvis, paleisk siurblį“ Whisper vardą „Jarvis“
# kartais užrašo panašiu užuominos žodžiu: logai „Žalgiris paliais kvės suurblį“, „Žalgiris pati lik iki 50“.
HINT_NAMES = {_plain(w) for w in STT_NAMES.split()} | {"zalgiris"}  # buvo užuominoje, liko įprotis


def has_words(text: str) -> bool:
    return any(c.isalnum() for c in text)


def unfinished(text: str) -> bool:
    """„paleisk naujausią ir“, „atidaryk tą, kur…“ – žmogus dar nebaigė, tik padarė pauzę."""
    stripped = text.rstrip()
    if stripped.endswith(("...", "…", ",", "-", "–")):
        return True
    words = [_plain(w) for w in stripped.split()]
    words = [w for w in words if w]
    return bool(words) and words[-1] in UNFINISHED_TAIL


def is_goodbye(text: str) -> bool:
    words = [w for w in (_plain(w) for w in text.split()) if w and w not in WAKE_NAMES]
    return " ".join(words) in GOODBYES


def is_stop(text: str) -> bool:
    """„užteks“, „gana, ačiū“, „tylėk“ – pertraukus prašoma tiesiog nutilti."""
    words = [w for w in (_plain(w) for w in text.split()) if w and w not in WAKE_NAMES]
    if not words:
        return False
    return is_goodbye(text) or (words[0] in STOP_WORDS and len(words) <= 3)


class VoiceAssistant:
    def __init__(self, api, mic, wake, stt, tts, speaker, endpointer: Endpointer | None = None,
                 decode=None, segmenter: Segmenter | None = None, verifier=None, followup_s: float = 0.0,
                 thinking_after_s: float = THINKING_AFTER_S, barge=None):
        self.api = api
        self.mic = mic
        self.wake = wake
        self.stt = stt
        self.tts = tts
        self.speaker = speaker
        self.endpointer = endpointer or Endpointer()
        # MP3 -> (int16 mėginiai, dažnis). Atskirai nuo grojimo, kad HUD žinotų tikrą trukmę.
        self.decode = decode or _decode_mp3
        self.segmenter = segmenter or Segmenter(silence_ms=self.endpointer.silence_ms,
                                                max_s=self.endpointer.max_s)
        # Priminimai ir rytinė santrauka iš serverio (pildo client.poll_announcements)
        self.announcements: queue.Queue[str] = queue.Queue()
        # Balso patikra (speaker.SpeakerCheck): None – reaguoja į visus
        self.verifier = verifier
        # Kiek sekundžių po atsakymo klausytis tęsinio be „Jarvis“ (0 – nesiklausyti)
        self.followup_s = followup_s
        # Po kiek sekundžių be atsakymo pasakyti „Minutėlę.“ (0 – niekada)
        self.thinking_after_s = thinking_after_s
        # bargein.BargeIn: kol Jarvis kalba, klausosi „Jarvis“ ir leidžia jį pertraukti (None – nepertraukiamas)
        self.barge = barge
        self._interrupted = False
        self._barge_audio: np.ndarray | None = None
        # Kol galvoja: vis kita frazė („Minutėlę.“, „Tikrinu internete.“), pirmiausia jau įgarsintos
        self.fillers = Picker(self._voice_ready)
        self._early_checked = False  # dabartinės frazės pradžia jau patikrinta
        self._early_listening = False  # dabartinė frazė prasideda „Jarvis“ – HUD rodo „klausausi“

    def _owner(self, audio: np.ndarray) -> bool:
        return self.verifier is None or self.verifier.is_owner(audio)

    def _near_owner(self) -> bool:
        near = getattr(self.verifier, "near_owner", None)
        return bool(near and near())

    def _close_to_owner(self) -> bool:
        close = getattr(self.verifier, "close_to_owner", None)
        return bool(close and close())

    def _hear_wake(self, audio: np.ndarray) -> str:
        """Atpažįsta frazę, kai laukiama „Jarvis“ (stt.transcribe_wake vardo klausosi atidžiau)."""
        return getattr(self.stt, "transcribe_wake", self.stt.transcribe)(audio)

    def _wake_without_hint(self, audio: np.ndarray) -> str | None:
        """Atpažįsta frazę be užuominų (be „Jarvis“ ir vardų). None – jei taip negalima."""
        check = getattr(self.stt, "transcribe_unprompted", None)
        if check is None:
            return None
        try:
            return check(audio)
        except Exception:
            log.exception("Nepavyko atpažinti frazės be užuominos")
            return None

    def _drop_misheard_wake(self, text: str, audio: np.ndarray) -> str:
        """Tęsinys „Žalgiris paleisk siurblį“: jei be užuominos girdisi „Jarvis“, o ne tas vardas – vardą
        išmetame. Tikras klausimas „Žalgiris žais su kuo?“ be užuominos lieka „Žalgiris“ ir nekeičiamas."""
        words = text.split()
        if len(words) < 2 or _plain(words[0]) not in HINT_NAMES:
            return text
        plain = self._wake_without_hint(audio)
        if not plain:
            return text
        head = plain.split()[:2]
        if sounds_like_wake(" ".join(head)) and _plain(words[0]) not in {_plain(w) for w in head}:
            log.info("„%s“ buvo „Jarvis“ (be užuominos: %s)", words[0], plain)
            return re.sub(r"^[\s,.!?;:–-]+", "", " ".join(words[1:])).strip()
        return text

    # ---- pažadinimas ----
    def run(self, mode: str = "hey") -> None:
        step = self.step_name if mode == "name" else self.step
        self.api.state("idle")
        while True:
            try:
                self.announce_pending()
                step()
            except KeyboardInterrupt:
                raise
            except Exception:  # viena klaida neturi išjungti Jarvis – vėl laukiame „Hey Jarvis“
                log.exception("Klaida pokalbio metu, toliau laukiu „Hey Jarvis“")
                time.sleep(0.5)

    def announce_pending(self) -> bool:
        """Ištaria laukiančius priminimus (tarp komandų, kad nesikirstų su pokalbiu)."""
        if self.announcements.empty():
            return False
        last = ""
        try:
            self.speaker.play_pcm(chime(rising=True), 24000)
            while not self.announcements.empty():
                last = self.announcements.get_nowait()
                self.say(last)
                if self._interrupted:
                    break
            if self._interrupted:  # „Jarvis, užteks“ ar nauja komanda vietoj priminimo
                text = self.after_interrupt()
                if text:
                    self.api.state("thinking")
                    self.converse(text)
            # Automatizacijos klausimas („Gal įjungti nakties režimą?“): atsakyti galima be „Jarvis“
            elif last.rstrip().endswith("?") and self.followup_s > 0:
                answer = self.listen_follow_up()
                # „Gerai“ čia reiškia sutikimą, o ne pokalbio pabaigą
                if answer and (not is_goodbye(answer) or answer.lower().startswith("gerai")):
                    self.converse(answer)
        except queue.Empty:
            pass
        finally:
            self._finish()
        return True

    def step(self) -> bool:
        """Apdoroja vieną mikrofono kadrą. Grąžina True, jei buvo pokalbis."""
        frame = self.mic.read()
        if not self.wake.heard(frame):
            self.endpointer.calibrate(frame)
            return False
        log.info("Išgirdau „Hey Jarvis“")
        self.turn()
        return True

    def step_name(self) -> bool:
        """Režimas „name“: apdoroja vieną kadrą; kai baigiasi frazė, tikrina, ar ji prasideda „Jarvis“."""
        audio = self.segmenter.feed(self.mic.read())
        if audio is None:
            self._early_wake()
            return False
        heard = self._early_listening
        self._early_checked = self._early_listening = False
        if heard:
            self.api.state("thinking")  # žmogus baigė kalbėti – atpažįstame visą frazę
        handled = self._name_phrase(audio, owner_heard=heard)
        if heard and not handled:
            self.api.state("idle")
        return handled

    def _early_wake(self) -> None:
        """Kol žmogus dar kalba: frazei užtrukus EARLY_WAKE_S, atpažįsta jos pradžią. Jei tai „Jarvis, …“ –
        HUD iškart rodo „klausausi“, kad būtų aišku, jog Jarvis girdi (anksčiau – tik po visos frazės)."""
        seg = self.segmenter
        if not seg.active:
            if self._early_listening:  # frazė atmesta (pvz. vien triukšmas)
                self.api.state("idle")
            self._early_checked = self._early_listening = False
            return
        if self._early_checked or seg.duration_s < EARLY_WAKE_S:
            return
        self._early_checked = True
        audio = seg.peek()
        if not self._owner(audio):  # svetimas balsas – HUD neliečiame
            return
        try:
            text = self._hear_wake(audio)
        except Exception:
            log.debug("Nepavyko atpažinti frazės pradžios", exc_info=True)
            return
        if text and split_wake(text) is not None:
            log.info("Girdžiu „Jarvis“ (%s…) – klausausi iki galo", text)
            self._early_listening = True
            self.api.state("listening")

    def _name_phrase(self, audio: np.ndarray, owner_heard: bool = False) -> bool:
        """Visa frazė režime „name“. True – ji buvo skirta Jarvis ir įvykdyta.

        owner_heard – frazės pradžia jau patikrinta (_early_wake): savininko balsas ir „Jarvis“. Tada visos
        frazės balso iš naujo netikriname: logai (12-23, ~1,5 m nuo kompiuterio, fone muzika) – pradžia 0,43
        (savininkas), o visa „Jarvis, sustabdyk!“ jau 0,36 ir buvo ignoruota, nors Jarvis rodė „klausausi“."""
        quiet = False
        if owner_heard:
            pass
        elif not self._owner(audio):  # televizorius ar svečias – net neatpažįstame
            if not self._near_owner():
                return False
            quiet = True  # tyliai kalbantis savininkas? Priimsime tik su aiškiu „Jarvis“
        started = time.monotonic()
        try:
            text = self._hear_wake(audio)
        except Exception:
            log.exception("Nepavyko atpažinti frazės")
            return False
        command = split_wake(text) if text else None
        if command is None:
            if text:
                log.debug("Ne man (%.1f s): %s", time.monotonic() - started, text)
            return False
        if quiet and not (self._close_to_owner() and has_words(command)):
            # Užuomina „Pokalbis su asistentu Jarvis“ triukšme gali „pasufleruoti“ vardą: tikriname be jos.
            # Balsui visai prie ribos su komanda („Jarvis, sustabdyk YouTube“, 0,42 prie 0,45) to nebereikia:
            # per muziką ir iš toliau Whisper be užuominos vardo dažnai neišgirsdavo.
            plain = self._wake_without_hint(audio)
            if plain is None or not sounds_like_wake(plain):
                log.info("Balsas žemiau ribos ir „Jarvis“ neaiškus – ignoruoju: %s", text)
                return False
            log.info("Balsas žemiau ribos, bet aiškiai pasakyta „Jarvis“ – klausau")
        log.info("Išgirdau per %.1f s: %s", time.monotonic() - started, text)
        if has_words(command):
            self.handle_text(self.complete(command))  # „Jarvis, paleisk Raid“ – iškart vykdome
        else:
            self.turn()  # tik „Jarvis“ – signalas ir laukiame komandos
        return True

    def handle_text(self, text: str) -> None:
        try:
            self.api.state("thinking")
            self.converse(text)
        finally:
            self._finish()

    def ask(self, text: str) -> bool:
        """Nusiunčia komandą ir pasako atsakymą. True – galima tęsti pokalbį be „Jarvis“."""
        started = time.monotonic()
        try:
            answer = self._command_with_filler(text)
        except ServerError as exc:
            log.warning("Serverio klaida: %s", exc)
            self.say(f"Atsiprašau, nepavyko. {exc}", state="error")
            return False
        if answer is None:
            log.info("Tą pačią komandą jau įvykdė kitas įrenginys, nekartoju")
            return False
        if isinstance(answer, str):
            answer = Answer(answer)
        log.info("Atsakymas per %.1f s", time.monotonic() - started)
        self.say(answer.text, lang=answer.lang)
        if self._interrupted and not answer.interpret:
            return True  # converse() išklausys, ką žmogus pasakė pertraukdamas
        if answer.interpret and answer.interpret != "off":
            self.interpret(answer.interpret)
            return False
        return answer.interpret is None

    def _command_with_filler(self, text: str):
        """Siunčia komandą; jei atsakymo nėra per kelias sekundes, pasako „Minutėlę.“ (o po ilgesnio laiko –
        „Dar ieškau“), kad žmogus žinotų, jog Jarvis girdėjo ir dirba."""
        if self.thinking_after_s <= 0:
            return self.api.command(text)
        result: dict = {}

        def call() -> None:
            try:
                result["answer"] = self.api.command(text)
            except BaseException as exc:  # perduodame į pagrindinę giją
                result["error"] = exc

        worker = threading.Thread(target=call, daemon=True)
        worker.start()
        worker.join(self.thinking_after_s)
        if worker.is_alive():
            self._say_activity(worker)
            worker.join()
        if "error" in result:
            raise result["error"]
        return result.get("answer")

    def _say_activity(self, worker: threading.Thread) -> None:
        """Kol laukiama atsakymo, sako, ką Jarvis daro: „Minutėlę.“, „Tikrinu internete.“, „Apžiūriu ekraną.“
        Kiekvienas veiksmas turi kelis variantus, todėl neskamba visą laiką tas pats. Naują veiksmą pasako, kai
        serveris jį praneša; kai tas pats kartojasi (antra paieška) – „Tikrinu dar vieną šaltinį.“; jei ilgai
        nieko naujo – „Dar ieškau.“ / „Vis dar galvoju.“ (pagal tai, ką daro)."""
        seq, current = self._activity()
        self.say(self.fillers.pick(doing_of(current).say), state="thinking")
        last_said = time.monotonic()
        stills = 0
        while worker.is_alive():
            worker.join(ACTIVITY_POLL_S)
            if not worker.is_alive():
                return
            new_seq, text = self._activity()
            quiet_s = time.monotonic() - last_said
            news = new_seq != seq and bool(text)
            if news and text != current and quiet_s >= ACTIVITY_GAP_S:
                phrase = self.fillers.pick(doing_of(text).say)
            elif news and text == current and quiet_s >= ACTIVITY_REPEAT_GAP_S:
                doing = doing_of(text)
                phrase = self.fillers.pick(doing.again or doing.say)
            elif stills < MAX_STILL and quiet_s >= STILL_THINKING_AFTER_S * (1 + stills):
                phrase = self.fillers.pick(doing_of(current).still or STILL)
                stills += 1
                news = False  # naujas veiksmas (jei buvo) dar nepasakytas – pasakys kitą kartą
            else:
                continue
            if news:
                seq, current = new_seq, text
            self.say(phrase, state="thinking")
            last_said = time.monotonic()

    def _voice_ready(self, phrase: str) -> bool:
        """Ar frazė jau įgarsinta (skambės iškart). Balsas be talpyklos – visos laikomos paruoštomis."""
        cached = getattr(self.tts, "cached", None)
        return cached is None or cached(phrase) is not None

    def _activity(self) -> tuple[int, str]:
        try:
            return self.api.activity()
        except Exception:  # senas serveris ar klaida – tiesiog „Galvoju.“
            return 0, ""

    def converse(self, text: str) -> None:
        """Atsako ir, kol žmogus tęsia, klausosi toliau be pažadinimo žodžio."""
        more = self.ask(text)
        while True:
            if self._interrupted:
                text = self.after_interrupt()
                if text is None:
                    return
            elif more and self.followup_s > 0:
                text = self.listen_follow_up()
                if text is None:
                    return
                if is_goodbye(text):
                    log.info("Pokalbis baigtas: %s", text)
                    self.speaker.play_pcm(chime(rising=False), 24000)
                    return
            else:
                return
            self.api.state("thinking")
            more = self.ask(text)

    def after_interrupt(self) -> str | None:
        """Jarvis pertrauktas kalbant. Grąžina naują komandą arba None („Jarvis, užteks“, tyla)."""
        self._interrupted = False
        window, self._barge_audio = self._barge_audio, None
        command = ""
        if window is not None:
            # „Jarvis, o rytoj?“: vardas jau girdėtas lange, komanda gal dar sakoma – išklausome iki galo
            self.api.state("listening")
            ep = self.endpointer
            wait_s = ep.wait_s
            ep.reset()
            ep.wait_s = INTERRUPT_WAIT_S
            try:
                while not ep.feed(self.mic.read()):
                    pass
            finally:
                ep.wait_s = wait_s
            audio = np.concatenate([window, ep.audio()]) if ep.heard_speech else window
            self.api.state("thinking")
            try:
                text = self.stt.transcribe(audio)
            except Exception:
                log.exception("Nepavyko atpažinti komandos po pertraukimo")
                text = ""
            command = after_wake(text) or ""
            log.info("Pertraukus: %s", command or "(tik „Jarvis“)")
        if is_stop(command):
            log.info("Nutildytas: %s", command)
            self.speaker.play_pcm(chime(rising=False), 24000)
            return None
        if has_words(command):
            return self.complete(command)
        # Tik „Jarvis“ (ar „Hey Jarvis“): signalas ir klausomės komandos, kaip po pažadinimo
        self.api.state("listening")
        self.speaker.play_pcm(chime(rising=True), 24000)
        self.mic.drain()
        audio = self.record()
        if audio is None or not self._owner(audio):
            return None
        self.api.state("thinking")
        try:
            text = self.stt.transcribe(audio)
        except Exception:
            log.exception("Nepavyko atpažinti kalbos")
            self.say(STT_FAILED, state="error")
            return None
        if not text or not has_words(text):
            self.say(NOT_HEARD)
            return None
        if is_stop(text):
            self.speaker.play_pcm(chime(rising=False), 24000)
            return None
        log.info("Komanda po pertraukimo: %s", text)
        return self.complete(text)

    def listen_follow_up(self) -> str | None:
        """Kelias sekundes laukia tęsinio. Grąžina komandą arba None (tyla, ne savininkas, nieko nesuprasta)."""
        self.mic.drain()
        self.api.state("listening")
        ep = self.endpointer
        wait_s = ep.wait_s
        ep.reset()
        ep.wait_s = self.followup_s
        ep.noise = max(ep.noise, self.segmenter.noise)  # „Jarvis“ režime triukšmą matuoja segmenteris
        try:
            while not ep.feed(self.mic.read()):
                pass
        finally:
            ep.wait_s = wait_s
        if not ep.heard_speech:
            log.info("Tęsinio nebuvo, grįžtu laukti „Jarvis“")
            return None
        audio = ep.audio()
        if not self._owner(audio):
            return None
        self.api.state("thinking")
        try:
            text = self.stt.transcribe(audio)
        except Exception:
            log.exception("Nepavyko atpažinti tęsinio")
            return None
        if not text or not has_words(text):
            return None
        command = split_wake(text)  # „Jarvis, o rytoj?“ – vardas nebūtinas, bet netrukdo
        if command is not None:
            text = command
        else:
            text = self._drop_misheard_wake(text, audio)
        log.info("Tęsinys: %s", text)
        text = self.complete(text)
        return text if has_words(text) else None

    def complete(self, text: str) -> str:
        """Jei sakinys nebaigtas („… ir“, „ee“), dar kelias sekundes klausosi ir prijungia tęsinį."""
        if not unfinished(text):
            return text
        for _ in range(2):
            if not unfinished(text):
                break
            self.api.state("listening")
            ep = self.endpointer
            wait_s = ep.wait_s
            ep.reset()
            ep.wait_s = CONTINUE_WAIT_S
            try:
                while not ep.feed(self.mic.read()):
                    pass
            finally:
                ep.wait_s = wait_s
            if not ep.heard_speech or not self._owner(ep.audio()):
                break
            try:
                more = self.stt.transcribe(ep.audio())
            except Exception:
                log.exception("Nepavyko atpažinti tęsinio")
                break
            if not more or not has_words(more):
                break
            log.info("Sakinio pabaiga: %s", more)
            text = f"{text.rstrip(' ,.…-–')} {more}"
        self.api.state("thinking")
        return text

    # ---- gyvas vertimas ----
    def interpret(self, lang: str) -> None:
        """Verčia kiekvieną frazę: lietuvišką į `lang`, `lang` kalba – į lietuvių. „Baik vertimą“ – pabaiga."""
        log.info("Gyvas vertimas: lt <-> %s", lang)
        self.mic.drain()
        self.segmenter.reset()
        self.api.state("listening")
        idle_ms = 0
        while True:
            audio = self.segmenter.feed(self.mic.read())
            if audio is None:
                idle_ms = 0 if self.segmenter.active else idle_ms + FRAME_MS
                if idle_ms >= INTERPRET_IDLE_S * 1000:
                    self.say("Vertimą baigiu, nes niekas nekalba.")
                    return
                continue
            idle_ms = 0
            self.api.state("thinking")
            try:
                text, source = self.stt.transcribe_between(audio, ("lt", lang))
            except Exception:
                log.exception("Nepavyko atpažinti frazės vertimui")
                continue
            if not text or not has_words(text):
                self.api.state("listening")
                continue
            if source == "lt":
                cmd = parse_translate(text)
                if cmd is not None and cmd.interpret == "off":
                    self.say("Baigiu vertimą.")
                    return
            target = lang if source == "lt" else "lt"
            try:
                out = self.api.translate(text, target, source)
            except ServerError as exc:
                log.warning("Vertimo klaida: %s", exc)
                self.say(f"Atsiprašau, nepavyko išversti. {exc}", state="error")
                continue
            log.info("Vertimas %s->%s: %s -> %s", source, target, text, out)
            self.say(out, lang=target, interruptible=False)
            self.mic.drain()  # kad neišverstų savo paties balso
            self.segmenter.reset()
            self.api.state("listening")

    def _finish(self) -> None:
        self.mic.drain()
        self.wake.reset()
        self.endpointer.reset()
        self.segmenter.reset()
        self.api.state("idle")

    # ---- vienas pokalbis ----
    def turn(self) -> str | None:
        """Įrašo komandą, nusiunčia serveriui ir atsako balsu. Grąžina atpažintą tekstą."""
        try:
            self.api.state("listening")
            self.speaker.play_pcm(chime(rising=True), 24000)
            self.mic.drain()
            audio = self.record()
            if audio is None:
                return None
            if not self._owner(audio):
                self.speaker.play_pcm(chime(rising=False), 24000)
                return None
            self.api.state("thinking")
            started = time.monotonic()
            try:
                text = self.stt.transcribe(audio)
            except Exception:
                log.exception("Nepavyko atpažinti kalbos")
                self.say(STT_FAILED, state="error")
                return None
            log.info("Atpažinta per %.1f s: %s", time.monotonic() - started, text or "(nieko)")
            if not text:
                self.say(NOT_HEARD)
                return None
            text = self.complete(text)
            self.converse(text)
            return text
        finally:
            self._finish()

    def record(self) -> np.ndarray | None:
        ep = self.endpointer
        ep.reset()
        while not ep.feed(self.mic.read()):
            pass
        if not ep.heard_speech:
            log.info("Nieko nepasakyta, grįžtu laukti")
            self.speaker.play_pcm(chime(rising=False), 24000)
            return None
        return ep.audio()

    def _voice(self, text: str, lang: str | None, gain: float = 1.0):
        mp3 = self.tts.synthesize(text, lang) if lang and lang != "lt" else self.tts.synthesize(text)
        samples, rate = self.decode(mp3)
        return level(samples, gain), rate

    def _start_stream(self, text: str, lang: str | None, gain: float):
        """Pradeda srautinį įgarsinimą (Gemini): grąžina (pirmos ~STREAM_PREBUFFER_S garso, dažnis, likusių gabalų
        iteratorius) arba None – tada įprastas įgarsinimas (talpykla, atsarginis balsas, ne Gemini)."""
        tts = self.tts
        can = getattr(tts, "can_stream", None)
        try:
            if not callable(can) or not can(text, lang):
                return None
            rate = STREAM_RATE
            chunks = iter(tts.stream(text))
            live = LiveFx(rate) if getattr(tts, "fx", False) else None
            head: list[np.ndarray] = []
            have = 0
            ended = False
            while have < STREAM_PREBUFFER_S * rate:
                try:
                    chunk = next(chunks)
                except StopIteration:
                    ended = True
                    break
                out = live.feed(chunk) if live is not None else chunk
                head.append(out)
                have += len(out)
            if ended and live is not None:
                head.append(live.finish())
            first = np.concatenate(head) if head else np.zeros(0, dtype=np.int16)
            if first.size == 0:
                return None
        except Exception as exc:  # pvz. 429 ar nėra interneto – įprastas kelias su atsarginiais balsais
            log.info("Srautinis įgarsinimas nepavyko (%s) – įgarsinu įprastai", exc)
            return None
        factor = level_factor(first, gain)

        def scaled(samples: np.ndarray) -> np.ndarray:
            return np.clip(samples.astype(np.float32) * factor, -32768 * 0.95, 32767 * 0.95).astype(np.int16)

        def rest():
            if ended:
                return
            try:
                for chunk in chunks:
                    out = live.feed(chunk) if live is not None else chunk
                    if out.size:
                        yield scaled(out)
            except Exception as exc:
                log.warning("Srautinis įgarsinimas nutrūko: %s", exc)
            if live is not None:
                yield scaled(live.finish())

        return scaled(first), rate, rest()

    def _play_stream(self, first: np.ndarray, rest, rate: int) -> None:
        play_stream = getattr(self.speaker, "play_stream", None)
        if callable(play_stream):
            play_stream(itertools.chain([first], rest), rate)
        else:
            self.speaker.play_pcm(np.concatenate([first, *rest]), rate)

    def say(self, text: str, state: str = "speaking", lang: str | None = None,
            interruptible: bool | None = None) -> None:
        """Įgarsina ir pasako. „Kalbu“ HUD'e rodoma tik tada, kai garsas tikrai prasideda.
        Ilgas tekstas dalijamas sakiniais: pirmas groja iškart, o kiti tuo metu įgarsinami lygiagrečiai
        (po du), todėl tarp sakinių nebelieka pauzių. Kiekvienas sakinys įsimenamas atskirai.
        Atsakymą („speaking“) galima pertraukti „Jarvis, …“: tada self._interrupted = True."""
        started = time.monotonic()
        if interruptible is None:
            interruptible = state == "speaking"
        barge = self.barge if interruptible else None
        parts = split_sentences(text)
        gain = THINKING_GAIN if state == "thinking" else 1.0
        streamed = self._start_stream(parts[0], lang, gain)
        if streamed is not None:
            samples, rate, rest = streamed
        else:
            rest = None
            try:
                samples, rate = self._voice(parts[0], lang, gain)
            except Exception as exc:  # be interneto balsas neveikia – tekstas lieka ekrane
                log.warning("Nepavyko įgarsinti: %s", exc)
                self.api.state(state, text)
                return
        pool = None
        futures = []
        if len(parts) > 1:
            pool = ThreadPoolExecutor(max_workers=PARALLEL_TTS, thread_name_prefix="jarvis-tts")
            futures = [pool.submit(self._voice, part, lang, gain) for part in parts[1:]]
        log.info("Įgarsinta per %.1f s (%d simb.%s)", time.monotonic() - started, len(parts[0]),
                 ", srautu" if rest is not None else "")
        if barge is not None:
            self.mic.drain()  # kas girdėta kol galvojome – ne pertraukimas
            barge.start(text)
        try:
            if rest is not None:  # trukmė dar nežinoma – apytiksliai pagal teksto ilgį
                self.api.state(state, text, int(len(parts[0]) * 1000 / SPOKEN_CHARS_PER_S))
                self._play_stream(samples, rest, rate)
            else:
                self.api.state(state, text, int(len(samples) * 1000 / rate) if rate else None)
                self.speaker.play_pcm(samples, rate)
            for future in futures:
                if barge is not None and barge.heard.is_set():
                    break
                try:
                    more, more_rate = future.result()
                except Exception as exc:
                    log.warning("Nepavyko įgarsinti sakinio: %s", exc)
                    continue
                self.api.state(state, text, int(len(more) * 1000 / more_rate) if more_rate else None)
                self.speaker.play_pcm(more, more_rate)
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            if barge is not None and barge.stop():
                self._interrupted = True
                self._barge_audio = barge.audio


def level_factor(samples: np.ndarray, gain: float = 1.0) -> float:
    """Kiek kartų pagarsinti (patylinti), kad kalbos dalies RMS būtų TARGET_RMS × gain."""
    x = samples.astype(np.float32) / 32768.0
    loud = np.abs(x) > 0.01  # tylos pradžioje ir pabaigoje neskaičiuojame
    if not loud.any():
        return 1.0
    rms = float(np.sqrt(np.mean(x[loud] ** 2)))
    return min(MAX_BOOST, TARGET_RMS * gain / rms) if rms > 0 else 1.0


def tame_bursts(x: np.ndarray, window: int = 0) -> np.ndarray:
    """Gemini kartais pirmą skiemenį ištaria su šūksniu („GAL-voju“): vidutinis garsumas toks pat, bet ausiai
    frazė skamba garsiai. Švelnus kompresorius: kur trumpas langas garsesnis nei BURST_CAP × įprastas
    (mediana) kalbos lygis, ten tas langas patylinamas iki šios ribos. Ramios kalbos nekeičia."""
    window = window or BURST_WINDOW
    if x.size < window * 3:
        return x
    power = np.convolve(x.astype(np.float64) ** 2, np.ones(window) / window, mode="same")
    env = np.sqrt(power)
    speech = env[env > 0.02]
    if speech.size == 0:
        return x
    cap = float(np.median(speech)) * BURST_CAP
    gain = np.minimum(1.0, cap / np.maximum(env, 1e-9))
    if gain.min() >= 0.999:
        return x
    gain = np.convolve(gain, np.ones(window) / window, mode="same")  # be spragtelėjimų
    return (x * gain).astype(np.float32)


def level(samples: np.ndarray, gain: float = 1.0) -> np.ndarray:
    """Suvienodina garsumą: kalbos dalies RMS -> TARGET_RMS × gain, be perkrovos (smailės ≤ 0,95)."""
    if samples.size == 0 or samples.dtype != np.int16:
        return samples
    x = samples.astype(np.float32) / 32768.0
    if not (np.abs(x) > 0.01).any():
        return samples
    x = tame_bursts(x)
    factor = level_factor((x * 32768.0).astype(np.int16), gain)
    peak = float(np.max(np.abs(x))) * factor
    if peak > 0.95:
        factor *= 0.95 / peak
    return np.clip(x * factor * 32768.0, -32768, 32767).astype(np.int16)


def split_sentences(text: str) -> list[str]:
    """Ilgas tekstas -> pirmas sakinys (skamba iškart) ir likusieji, sujungti į gabalus iki REST_CHUNK_CHARS
    (mažiau Gemini užklausų). Trumpas tekstas lieka vientisas (ir talpykloje)."""
    if len(text) < SPLIT_MIN_CHARS:
        return [text]
    parts: list[str] = []
    for piece in re.split(r"(?<=[.!?…])\s+(?=\S)", text.strip()):
        rest = len(parts) > 1 and len(parts[-1]) + len(piece) < REST_CHUNK_CHARS
        if parts and (len(parts[-1]) < 15 or len(piece) < 15 or rest):
            parts[-1] = f"{parts[-1]} {piece}"
        else:
            parts.append(piece)
    return parts or [text]


def _decode_mp3(data: bytes) -> tuple[np.ndarray, int]:
    import miniaudio

    decoded = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1)
    return np.frombuffer(decoded.samples, dtype=np.int16), decoded.sample_rate
