"""python -m jarvis.voice            – laukia „Jarvis“ (ar „Hey Jarvis“) ir klausosi komandos
python -m jarvis.voice --ptt      – vietoj pažadinimo žodžio spauskite Enter (patogu išbandyti)
python -m jarvis.voice --say "…"  – tik ištaria tekstą (išbandyti balsą)
python -m jarvis.voice --devices  – parodo mikrofonus ir garsiakalbius
python -m jarvis.voice --enroll   – įrašo jūsų balsą, kad Jarvis reaguotų tik į jus
python -m jarvis.voice --samples  – ištaria tą pačią frazę visais balsais (išsirinkti balsą)
python -m jarvis.voice --compare-tts  – ta pati frazė Gemini Flash, Lite ir Pro modeliais (ausies testas)
python -m jarvis.voice --design-voice – sukuria savo originalų britų liokajaus balsą (Gemini)
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

import numpy as np

from ..config import ConfigError, load_settings
from .settings import load_voice_settings


SERVER_WAIT_TRIES = 30  # 30 × 2 s = 1 min
WARM_LIMIT = 15  # Gemini: kiek naujų frazių iš anksto įgarsinti per vieną paleidimą


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jarvis.voice", description="Jarvis balso klientas")
    parser.add_argument("--ptt", action="store_true", help="kalbėti paspaudus Enter, be „Hey Jarvis“")
    parser.add_argument("--say", metavar="TEKSTAS", help="tik ištarti tekstą ir baigti")
    parser.add_argument("--devices", action="store_true", help="parodyti garso įrenginius")
    parser.add_argument("--enroll", action="store_true", help="įrašyti savo balsą (Jarvis reaguos tik į jus)")
    parser.add_argument("--samples", action="store_true", help="paklausyti visų balsų ir išsirinkti")
    parser.add_argument("--compare-tts", action="store_true",
                        help="ta pati frazė Gemini Flash, Lite ir Pro modeliais (išsirinkti ausimi)")
    parser.add_argument("--design-voice", action="store_true",
                        help="sukurti savo originalų Jarvio balsą (Gemini, reikia GEMINI_API_KEY)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    from ..logfile import setup as setup_file_log

    setup_file_log("jarvis-voice")  # logs/jarvis-voice.log: lieka pėdsakas, net jei konsolė uždaryta
    log = logging.getLogger("jarvis.voice")

    if args.devices:
        import sounddevice as sd

        print(sd.query_devices())
        print("\nĮrenginio numerį ar pavadinimą įrašykite į .env: JARVIS_MIC_DEVICE / JARVIS_SPEAKER_DEVICE")
        return 0

    if args.enroll:
        try:
            return enroll(load_voice_settings())
        except ConfigError as exc:
            print(f"Nustatymų klaida: {exc}", file=sys.stderr)
            return 2

    if args.samples or args.design_voice or args.compare_tts:
        from .samples import compare, design, samples

        try:
            if args.compare_tts:
                return compare()
            return design() if args.design_voice else samples()
        except ConfigError as exc:
            print(f"Nustatymų klaida: {exc}", file=sys.stderr)
            return 2

    try:
        vs = load_voice_settings()
        settings = load_settings() if not args.say else None
    except ConfigError as exc:
        print(f"Nustatymų klaida: {exc}", file=sys.stderr)
        return 2

    from .assistant import VoiceAssistant, _decode_mp3
    from .audio import Endpointer, Microphone, Speaker
    from .tts import make_tts

    tts = make_tts(vs)
    speaker = Speaker(vs.output_device)

    if args.say:
        samples, rate = _decode_mp3(tts.synthesize(args.say))
        speaker.play_pcm(samples, rate)
        return 0

    from .client import JarvisAPI, ServerError
    from .stt import WhisperSTT

    api = JarvisAPI(settings)
    # Paleidus abu langus kartu, serveris gali dar kelias sekundes krautis: palaukiame iki minutės
    for attempt in range(SERVER_WAIT_TRIES):
        try:
            api.health()
            break
        except ServerError as exc:
            if "nepasiekiamas" not in str(exc) or attempt == SERVER_WAIT_TRIES - 1:
                print(exc, file=sys.stderr)
                return 1
            if attempt == 0:
                log.info("Laukiu, kol pasileis Jarvis serveris…")
            time.sleep(2)

    _warm_tts(tts, settings, log)

    log.info("Kraunamas Whisper modelis „%s“ (pirmą kartą atsisiunčiamas, gali užtrukti)…", vs.whisper_model)
    stt = WhisperSTT(vs.whisper_model, vs.whisper_device, vs.whisper_compute, beam_size=vs.whisper_beam,
                     extra_words=_app_names(settings, log))

    # „name“ – Whisper nuolat klausosi žodžio „Jarvis“; tam reikia greito atpažinimo (vaizdo plokštės).
    mode = vs.wake_mode
    if mode == "auto":
        mode = "name" if stt.on_gpu else "hey"
    if mode == "name":
        stt.second_elsewhere = api  # įprastas Whisper vardui patikrinti laikomas serveryje, bendras su telefonu
    wake = None
    if not args.ptt and mode == "hey":
        from .wake import WakeWord

        wake = WakeWord(vs.wake_model, vs.wake_threshold)

    endpointer = Endpointer(silence_ms=vs.silence_ms, max_s=vs.max_record_s)
    verifier = _verifier(vs, log)
    if vs.followup_s:
        log.info("Po atsakymo dar %.0f s klausausi tęsinio be „Jarvis“.", vs.followup_s)
    with Microphone(vs.input_device) as mic:
        barge = None
        if vs.barge_in and not args.ptt:
            from .bargein import BargeIn

            # „name“: Whisper klausosi vardo ir kalbant; „hey“: openWakeWord „Hey Jarvis“
            barge = BargeIn(mic, speaker, stt=stt) if mode == "name" else BargeIn(mic, speaker, wake=wake)
            log.info("Kol kalbu, mane galima pertraukti: „Jarvis, užteks“ ar „Jarvis, o …“.")
        assistant = VoiceAssistant(api, mic, wake or _NoWake(), stt, tts, speaker, endpointer,
                                   verifier=verifier, followup_s=vs.followup_s, barge=barge)
        if not args.ptt:
            from .client import poll_announcements

            poll_announcements(api, assistant.announcements)  # priminimai ir rytinė santrauka
        try:
            if args.ptt:
                api.state("idle")
                while True:
                    input("Spauskite Enter ir sakykite komandą (Ctrl+C – išeiti)…")
                    assistant.turn()
            else:
                if mode == "name":
                    log.info("Pasiruošęs. Sakykite „Jarvis, …“, pvz. „Jarvis, paleisk Raid“ (Ctrl+C – išeiti).")
                else:
                    log.info("Pasiruošęs. Sakykite „Hey Jarvis“, tada komandą (Ctrl+C – išeiti).")
                assistant.run(mode)
        except (KeyboardInterrupt, EOFError):
            print()
        finally:
            api.state("idle")
    return 0


ENROLL_SENTENCES = (
    "Labas, Jarvis. Kaip šiandien sekasi?",
    "Paleisk muziką ir pagarsink iki trisdešimties.",
    "Koks rytoj bus oras Vilniuje?",
    "Primink po dvidešimt minučių išjungti orkaitę.",
    "Atidaryk naršyklę ir surask naujausias žinias.",
    "Šiandien vakare noriu pažiūrėti filmą su draugais.",
)


def _verifier(vs, log):
    """Balso patikra, jei įjungta ir balsas įrašytas."""
    if not vs.speaker_check:
        return None
    from .speaker import SpeakerCheck

    check = SpeakerCheck(vs.voiceprint, vs.speaker_threshold)
    if check.voiceprint is None:
        log.info("Jarvis reaguoja į visus balsus. Kad reaguotų tik į jūsų: python -m jarvis.voice --enroll")
        return None
    try:
        check.embed(np.zeros(16000, dtype=np.int16))  # įkeliamas modelis (ir atsisiunčiamas pirmą kartą)
    except ImportError:
        log.warning("Balso patikrai reikia paketo sherpa-onnx: pip install -r requirements-voice.txt")
        return None
    except Exception as exc:
        log.warning("Nepavyko įkelti balso atpažinimo modelio (%s). Reaguoju į visus balsus.", exc)
        return None
    log.info("Balso patikra įjungta: reaguoju tik į jūsų balsą (riba %.2f).", vs.speaker_threshold)
    return check


def enroll(vs) -> int:
    """Įrašo kelis sakinius jūsų balsu ir išsaugo balso atspaudą (data/voiceprint.npy)."""
    from .audio import Endpointer, Microphone
    from .speaker import SpeakerCheck

    check = SpeakerCheck(vs.voiceprint, vs.speaker_threshold)
    print("Balso įrašymas. Kalbėkite įprastu balsu, kaip kalbate su Jarvis, iš įprastos vietos prie kompiuterio.")
    print(f"Bus {len(ENROLL_SENTENCES)} sakiniai. Matuoju triukšmą, patylėkite sekundę…")
    recordings = []
    with Microphone(vs.input_device) as mic:
        ep = Endpointer(silence_ms=max(vs.silence_ms, 900), max_s=15, wait_s=8)
        for _ in range(15):
            ep.calibrate(mic.read())
        i = 0
        while i < len(ENROLL_SENTENCES):
            input(f"\n[{i + 1}/{len(ENROLL_SENTENCES)}] Spauskite Enter ir perskaitykite:\n   „{ENROLL_SENTENCES[i]}“ ")
            mic.drain()
            ep.reset()
            while not ep.feed(mic.read()):
                pass
            audio = ep.audio()
            if not ep.heard_speech or audio.size < 16000:
                print("Neišgirdau. Pakartokime garsiau.")
                continue
            recordings.append(audio)
            print("Gerai.")
            i += 1
    print("\nSkaičiuoju balso atspaudą (pirmą kartą atsisiunčiamas ~30 MB modelis)…")
    try:
        check.enroll(recordings)
    except ImportError:
        print("Reikia paketo sherpa-onnx: pip install -r requirements-voice.txt", file=sys.stderr)
        return 1
    scores = [check.score(a) for a in recordings]
    print(f"Balsas įrašytas: {vs.voiceprint}")
    print(f"Jūsų sakinių panašumas: {min(scores):.2f}–{max(scores):.2f} (riba {vs.speaker_threshold:.2f}).")
    if min(scores) < vs.speaker_threshold + 0.1:
        print("Kai kurie sakiniai arti ribos. Jei Jarvis kartais jūsų neišgirs, .env sumažinkite JARVIS_SPEAKER_THRESHOLD.")
    print("Perkraukite Jarvis (balso langą ir serverį): dabar jis reaguos tik į jūsų balsą.")
    return 0


def _warm_tts(tts, settings, log) -> None:
    """Fone iš anksto įgarsina dažnus atsakymus, kad jie skambėtų iškart."""
    import threading

    from ..tools.launch_app import load_allowlist
    from ..activity import all_phrases
    from .assistant import NOT_HEARD, STT_FAILED

    # „Galvoju.“, „Ieškau internete.“ ir jų variantai – kad skambėtų iškart, o ne po įgarsinimo. Pirmos – pagrindinės
    # frazės, tada variantai (per kelis paleidimus įgarsinami visi; kol neįgarsinti, sakomi jau paruošti)
    phrases = [*all_phrases()[:2], NOT_HEARD, STT_FAILED, *all_phrases()]
    try:
        for app in load_allowlist(settings.apps_file).values():
            phrases.append(f"Paleidžiu {app.name}.")
            if app.processes:
                phrases.append(f"Uždariau {app.name}.")
    except Exception as exc:  # programų sąrašo klaida neturi sustabdyti balso
        log.warning("Nepavyko perskaityti programų sąrašo: %s", exc)
    # Ką Jarvis dažnai sako („Įjungiu televizorių.“, „Siurbikas grįžta į bazę.“) – įgarsinama iš anksto tuo pačiu
    # balsu, kad kitą kartą nereikėtų laukti 4–6 s Gemini
    from .tts import frequent_replies

    phrases += frequent_replies(getattr(settings, "log_file", None))
    # Gemini leidžia ~10 užklausų per minutę: ruošiame lėtai, kad liktų vietos tikriems atsakymams
    gemini = bool(getattr(tts, "key", None))
    pause = 8.0 if gemini else 0.0
    # Gemini: per paleidimą daugiausia WARM_LIMIT naujų frazių (likusios – kitą kartą), kad dienos limitas
    # (Tier 1 – 100 užklausų modeliui) liktų tikriems atsakymams
    limit = WARM_LIMIT if gemini else None

    def run() -> None:
        made = tts.warm(phrases, pause_s=pause, limit=limit)
        if made:
            log.info("Iš anksto įgarsinau %d dažnų frazių", made)

    threading.Thread(target=run, daemon=True).start()


def _app_names(settings, log) -> list[str]:
    """Programų pavadinimai (Raid, Discord…) – kad Whisper juos užrašytų teisingai."""
    from ..tools.launch_app import load_allowlist

    try:
        return [app.name for app in load_allowlist(settings.apps_file).values()]
    except Exception as exc:
        log.warning("Nepavyko perskaityti programų sąrašo: %s", exc)
        return []


class _NoWake:
    def heard(self, frame) -> bool:  # noqa: ARG002
        return False

    def reset(self) -> None:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
