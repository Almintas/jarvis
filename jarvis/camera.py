"""Internetinė kamera (OpenCV): bendra apsaugos režimui ir veido atpažinimui.

Kamera įjungiama tik trumpam (kelioms sekundėms) ir iškart atleidžiama, kad ją galėtų naudoti kitos programos.
"""

from __future__ import annotations

import sys
import time


class CameraError(Exception):
    pass


def grab_frames(index: int = 0, count: int = 2, gap_s: float = 1.5, warmup_s: float = 1.2,
                width: int = 1280, height: int = 720):
    """Keli kadrai (numpy BGR) iš kameros. Pirmi kadrai būna tamsūs, todėl palaukiama warmup_s."""
    try:
        import cv2
    except ImportError as exc:
        raise CameraError("Neįdiegtas OpenCV: pip install -r requirements.txt") from exc
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        cap.release()
        raise CameraError("Kamera nepasiekiama (išjungta ar naudojama kitos programos)")
    try:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        out = []
        next_shot = time.monotonic() + warmup_s
        deadline = next_shot + count * gap_s + 3
        while len(out) < count and time.monotonic() < deadline:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            if time.monotonic() >= next_shot:
                out.append(frame)
                next_shot = time.monotonic() + gap_s
        if not out:
            raise CameraError("Kamera negrąžino vaizdo")
        return out
    finally:
        cap.release()


def snapshot_jpeg(source: str, timeout_s: float = 8.0) -> bytes:
    """Vienas kameros kadras JPEG baitais. source – kameros numeris („0“, „1“) arba srauto adresas
    (rtsp://… , http://…/snapshot.jpg), pvz. Wi-Fi kamera, nukreipta į televizorių."""
    source = source.strip()
    if source.isdigit():
        frames = grab_frames(int(source), count=1)
    else:
        if source.lower().startswith("http") and not source.lower().endswith((".mjpg", ".mjpeg")):
            import httpx

            r = httpx.get(source, timeout=timeout_s, verify=False)
            r.raise_for_status()
            if r.headers.get("content-type", "").startswith("image/"):
                return r.content
        try:
            import cv2
        except ImportError as exc:
            raise CameraError("Neįdiegtas OpenCV: pip install -r requirements.txt") from exc
        cap = cv2.VideoCapture(source)
        try:
            deadline = time.monotonic() + timeout_s
            frames = []
            while not frames and time.monotonic() < deadline and cap.isOpened():
                ok, frame = cap.read()
                if ok:
                    frames.append(frame)
            if not frames:
                raise CameraError("Kamera prie televizoriaus negrąžino vaizdo")
        finally:
            cap.release()
    import cv2

    ok, buf = cv2.imencode(".jpg", frames[-1], [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        raise CameraError("Nepavyko paversti kameros kadro JPEG")
    return buf.tobytes()
