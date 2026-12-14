"""Paleidžia ilgą komandą ir praneša Jarvis (balsu ir į telefoną), kai ji baigiasi.

    python -m jarvis.done npm run build
    python -m jarvis.done --name "Video eksportas" ffmpeg -i in.mov out.mp4

Jarvis serveris turi veikti. Adresas ir slaptažodis imami iš .env (JARVIS_HOST, JARVIS_PORT, JARVIS_TOKEN).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

import httpx

from .lt import duration_label


def notify(text: str, kind: str = "job") -> bool:
    from .config import load_settings

    s = load_settings()
    host = "127.0.0.1" if s.host in ("0.0.0.0", "") else s.host
    try:
        r = httpx.post(f"http://{host}:{s.port}/notify", json={"text": text, "kind": kind},
                       headers={"Authorization": f"Bearer {s.token}"}, timeout=10)
        return r.status_code == 200
    except httpx.HTTPError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m jarvis.done", description="Praneša, kai komanda baigiasi.")
    parser.add_argument("--name", default="", help="Kaip pavadinti darbą pranešime")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Komanda ir jos argumentai")
    args = parser.parse_args(argv)
    if not args.command:
        parser.error("nurodykite komandą, pvz.: python -m jarvis.done npm run build")
    label = args.name or os.path.basename(args.command[0])
    start = time.monotonic()
    try:
        code = subprocess.call(args.command, shell=sys.platform == "win32" and len(args.command) == 1)
    except FileNotFoundError:
        print(f"Komanda nerasta: {args.command[0]}", file=sys.stderr)
        code = 127
    except KeyboardInterrupt:
        code = 130
    took = duration_label(time.monotonic() - start)
    text = f"{label} baigtas per {took}." if code == 0 else f"{label} nepavyko (klaidos kodas {code}), užtruko {took}."
    if not notify(text):
        print("Jarvis serveris nepasiekiamas, pranešimas neišsiųstas.", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
