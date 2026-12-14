"""python -m jarvis.voice            – laukia „Jarvis“ (ar „Hey Jarvis“) ir klausosi komandos
python -m jarvis.voice --ptt      – vietoj pažadinimo žodžio spauskite Enter (patogu išbandyti)
python -m jarvis.voice --say "…"  – tik ištaria tekstą (išbandyti balsą)
python -m jarvis.voice --devices  – parodo mikrofonus ir garsiakalbius
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from ..config import ConfigError, load_settings
from .settings import load_voice_settings


SERVER_WAIT_TRIES = 30  # 30 × 2 s = 1 min


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jarvis.voice", description="Jarvis balso klientas")
    parser.add_argument("--ptt", action="store_true", help="kalbėti paspaudus Enter, be „Hey Jarvis“")
    parser.add_argument("--say", metavar="TEKSTAS", help="tik ištarti tekstą ir baigti")
    parser.add_argument("--devices", action="store_true", help="parodyti garso įrenginius")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    log = logging.getLogger("jarvis.voice")

    if args.devices:
        import sounddevice as sd

        print(sd.query_devices())
        print("\nĮrenginio numerį ar pavadinimą įrašykite į .env: JARVIS_MIC_DEVICE / JARVIS_SPEAKER_DEVICE")
        return 0

    try:
        vs = load_voice_settings()
        settings = load_settings() if not args.say else None
    except ConfigError as exc:
        print(f"Nustatymų klaida: {exc}", file=sys.stderr)
        return 2

    from .assistant import VoiceAssistant, _decode_mp3
    from .audio import Endpointer, Microphone, Speaker
    from .tts import EdgeTTS

    tts = EdgeTTS(vs.tts_voice, vs.tts_rate, vs.tts_pitch, fx=vs.tts_fx)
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
    stt = WhisperSTT(vs.whisper_model, vs.whisper_device, vs.whisper_compute, beam_size=vs.whisper_beam)

    # „name“ – Whisper nuolat klausosi žodžio „Jarvis“; tam reikia greito atpažinimo (vaizdo plokštės).
    mode = vs.wake_mode
    if mode == "auto":
        mode = "name" if stt.on_gpu else "hey"
    wake = None
    if not args.ptt and mode == "hey":
        from .wake import WakeWord

        wake = WakeWord(vs.wake_model, vs.wake_threshold)

    endpointer = Endpointer(silence_ms=vs.silence_ms, max_s=vs.max_record_s)
    with Microphone(vs.input_device) as mic:
        assistant = VoiceAssistant(api, mic, wake or _NoWake(), stt, tts, speaker, endpointer)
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


def _warm_tts(tts, settings, log) -> None:
    """Fone iš anksto įgarsina dažnus atsakymus, kad jie skambėtų iškart."""
    import threading

    from ..tools.launch_app import load_allowlist
    from .assistant import NOT_HEARD, STT_FAILED

    phrases = [NOT_HEARD, STT_FAILED]
    try:
        for app in load_allowlist(settings.apps_file).values():
            phrases.append(f"Paleidžiu {app.name}.")
            if app.processes:
                phrases.append(f"Uždariau {app.name}.")
    except Exception as exc:  # programų sąrašo klaida neturi sustabdyti balso
        log.warning("Nepavyko perskaityti programų sąrašo: %s", exc)
    threading.Thread(target=tts.warm, args=(phrases,), daemon=True).start()


class _NoWake:
    def heard(self, frame) -> bool:  # noqa: ARG002
        return False

    def reset(self) -> None:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
