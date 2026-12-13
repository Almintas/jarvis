"""Paprastas tekstinis klientas: python -m jarvis.cli "paleisk Raid" (be argumento – interaktyvus režimas)."""

from __future__ import annotations

import sys

import httpx

from .config import load_settings


def send(text: str) -> None:
    s = load_settings()
    host = "127.0.0.1" if s.host in ("0.0.0.0", "::") else s.host
    r = httpx.post(
        f"http://{host}:{s.port}/command",
        json={"text": text},
        headers={"Authorization": f"Bearer {s.token}"},
        timeout=120,
    )
    if r.status_code != 200:
        print(f"Klaida {r.status_code}: {r.text}")
        return
    data = r.json()
    print(f"Jarvis: {data['reply']}")
    for a in data["actions"]:
        print(f"  [{'OK' if a.get('ok') else 'KLAIDA'}] {a.get('tool')} {a.get('app_id', '')}")


def main() -> None:
    if len(sys.argv) > 1:
        send(" ".join(sys.argv[1:]))
        return
    print("Rašykite komandą (Ctrl+C – išeiti).")
    try:
        while True:
            text = input("> ").strip()
            if text:
                send(text)
    except (KeyboardInterrupt, EOFError):
        print()


if __name__ == "__main__":
    main()
