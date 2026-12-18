"""Žemo lygio Windows valdymas: klavišų paspaudimai, langų sąrašas, fokusas ir gražus uždarymas.

Naudojamas tik standartinis Windows API per ctypes (be papildomų mokamų ar sunkių bibliotekų).
Įrankiai (chrome.py, media.py, windows.py) šį modulį naudoja per Desktop sąsają, todėl testuose
jį lengva pakeisti netikru.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Protocol

from .base import ToolError


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    pid: int
    process: str  # pvz. chrome.exe
    minimized: bool = False


class Desktop(Protocol):
    def press(self, *keys: str) -> None: ...
    def type_text(self, text: str) -> None: ...
    def windows(self) -> list[Window]: ...
    def foreground(self) -> Window | None: ...
    def focus(self, hwnd: int) -> bool: ...
    def close(self, hwnd: int) -> None: ...
    def minimize(self, hwnd: int) -> None: ...
    def maximize(self, hwnd: int) -> None: ...
    # Langų išdėstymas (layout.py): ribos fiziniais pikseliais, visų ekranų koordinatėmis
    def restore(self, hwnd: int) -> None: ...
    def rect(self, hwnd: int) -> tuple[int, int, int, int] | None: ...
    def is_maximized(self, hwnd: int) -> bool: ...
    def place(self, hwnd: int, rect: tuple[int, int, int, int]) -> None: ...


# Virtualūs klavišų kodai (https://learn.microsoft.com/windows/win32/inputdev/virtual-key-codes)
VK = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "space": 0x20, "backspace": 0x08,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "f5": 0x74, "printscreen": 0x2C, "f11": 0x7A, "plus": 0xBB, "minus": 0xBD,
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "media_next": 0xB0, "media_prev": 0xB1, "media_stop": 0xB2, "media_play_pause": 0xB3,
    "delete": 0x2E, "insert": 0x2D, "capslock": 0x14, "apps": 0x5D,
    "comma": 0xBC, "period": 0xBE, "semicolon": 0xBA, "slash": 0xBF, "backslash": 0xDC, "quote": 0xDE,
    "bracketleft": 0xDB, "bracketright": 0xDD, "backquote": 0xC0,
}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VK[_c] = ord(_c.upper())
for _n in range(1, 13):
    VK[f"f{_n}"] = 0x6F + _n

# Šiems klavišams reikia „išplėstinio“ žymeklio, kitaip Windows juos supranta kaip skaičių klaviatūrą
EXTENDED = {"pageup", "pagedown", "end", "home", "left", "up", "right", "down", "win", "delete", "insert",
            "apps"} | {
    k for k in VK if k.startswith(("volume_", "media_"))
}


def key_code(name: str) -> int:
    try:
        return VK[name]
    except KeyError:
        raise ToolError(f"Nežinomas klavišas: {name}") from None


class UnsupportedDesktop:
    """Ne Windows sistemoje: kiekvienas veiksmas paaiškina, kad veikia tik Windows."""

    def _no(self, *_a, **_k):
        raise ToolError("Šis veiksmas veikia tik Windows kompiuteryje.")

    press = type_text = focus = close = minimize = maximize = restore = place = _no
    mouse_move = mouse_button = mouse_scroll = _no

    def windows(self) -> list[Window]:
        return []

    def foreground(self) -> Window | None:
        return None

    def rect(self, hwnd: int):
        return None

    def is_maximized(self, hwnd: int) -> bool:
        return False


def _process_name(pid: int) -> str:
    try:
        import psutil

        return psutil.Process(pid).name()
    except Exception:  # procesas jau baigėsi arba nėra teisių
        return ""


class WinDesktop:
    """Tikras Windows valdymas per user32.dll."""

    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    WM_CLOSE = 0x0010
    SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9
    MASK_KEY = 0xE8  # nepriskirtas virtualus klavišas

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        self.wt = wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.dwmapi = ctypes.WinDLL("dwmapi")
        ulong_ptr = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ulong_ptr)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ulong_ptr)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self.KEYBDINPUT, self.MOUSEINPUT, self.INPUT = KEYBDINPUT, MOUSEINPUT, INPUT
        self.user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        self.user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
        self.user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        self.user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
        self.user32.GetWindow.restype = wintypes.HWND
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self.user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        self.user32.IsWindowVisible.argtypes = (wintypes.HWND,)
        self.user32.IsIconic.argtypes = (wintypes.HWND,)
        self.user32.IsWindow.argtypes = (wintypes.HWND,)

    # ---------- klaviatūra ----------

    def _send(self, events: list) -> None:
        arr = (self.INPUT * len(events))(*events)
        self.user32.SendInput(len(events), arr, self.ctypes.sizeof(self.INPUT))

    def _key(self, vk: int, up: bool, extended: bool) -> object:
        flags = (self.KEYEVENTF_KEYUP if up else 0) | (self.KEYEVENTF_EXTENDEDKEY if extended else 0)
        inp = self.INPUT(type=1)
        inp.u.ki = self.KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        return inp

    def press(self, *keys: str) -> None:
        """Klavišų kombinacija, pvz. press("ctrl", "t")."""
        codes = [(key_code(k), k in EXTENDED) for k in keys]
        down = [self._key(vk, False, ext) for vk, ext in codes]
        up = [self._key(vk, True, ext) for vk, ext in reversed(codes)]
        self._send(down + up)

    def type_text(self, text: str) -> None:
        events = []
        for ch in text:
            for up in (False, True):
                inp = self.INPUT(type=1)
                flags = self.KEYEVENTF_UNICODE | (self.KEYEVENTF_KEYUP if up else 0)
                inp.u.ki = self.KEYBDINPUT(wVk=0, wScan=ord(ch), dwFlags=flags, time=0, dwExtraInfo=0)
                events.append(inp)
        self._send(events)

    # ---------- pelė ----------

    MOUSEEVENTF_MOVE, MOUSEEVENTF_ABSOLUTE = 0x0001, 0x8000
    MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
    _BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}

    def _mouse(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> object:
        inp = self.INPUT(type=0)
        inp.u.mi = self.MOUSEINPUT(dx=dx, dy=dy, mouseData=data & 0xFFFFFFFF, dwFlags=flags, time=0, dwExtraInfo=0)
        return inp

    MOUSEEVENTF_VIRTUALDESK = 0x4000

    def mouse_move(self, fx: float, fy: float, virtual: bool = False) -> None:
        """Perkelia pelę į pagrindinio ekrano tašką (fx, fy – dalis nuo 0 iki 1 pločio ir aukščio).
        virtual=True – dalis nuo visų monitorių kartu (virtualaus darbalaukio), kad pelė pasiektų bet kurį ekraną.

        Absoliučios koordinatės 0–65535 nepriklauso nuo Windows mastelio (DPI), todėl taškas atitinka
        ekrano nuotrauką, kad ir koks būtų mastelis."""
        x = round(min(max(fx, 0.0), 1.0) * 65535)
        y = round(min(max(fy, 0.0), 1.0) * 65535)
        flags = self.MOUSEEVENTF_MOVE | self.MOUSEEVENTF_ABSOLUTE
        if virtual:
            flags |= self.MOUSEEVENTF_VIRTUALDESK
        self._send([self._mouse(flags, x, y)])

    def _per_monitor(self):
        """Gijai įjungia fizinių pikselių koordinates (PER_MONITOR_AWARE_V2). Grąžina ankstesnę reikšmę."""
        fn = self.user32.SetThreadDpiAwarenessContext
        fn.restype, fn.argtypes = self.ctypes.c_void_p, (self.ctypes.c_void_p,)
        return fn(self.ctypes.c_void_p(-4))

    def _restore_dpi(self, old) -> None:
        if old:
            self.user32.SetThreadDpiAwarenessContext(self.ctypes.c_void_p(old))

    def cursor_pos(self) -> tuple[int, int]:
        """Pelės vieta fiziniais pikseliais (visų ekranų koordinatės, kaip ekrano nuotraukose)."""
        old = self._per_monitor()
        try:
            p = self.wt.POINT()
            self.user32.GetCursorPos(self.ctypes.byref(p))
            return p.x, p.y
        finally:
            self._restore_dpi(old)

    def cursor_to(self, px: int, py: int) -> None:
        """Pelė į tikslų fizinį tašką bet kuriame monitoriuje. Skirtingi monitorių masteliai (125 % ir 100 %)
        netrukdo: SendInput su VIRTUALDESK tokiu atveju pataiko šimtu pikselių šalia."""
        old = self._per_monitor()
        try:
            self.user32.SetCursorPos(int(px), int(py))
        finally:
            self._restore_dpi(old)
        # Nulinis judesys: programa (pvz. Chrome) „pamato“ pelę virš mygtuko, kaip ir tikrą judesį
        self._send([self._mouse(self.MOUSEEVENTF_MOVE)])

    def mouse_button(self, button: str = "left", down: bool = True) -> None:
        try:
            flag = self._BUTTONS[button][0 if down else 1]
        except KeyError:
            raise ToolError(f"Nežinomas pelės mygtukas: {button}") from None
        self._send([self._mouse(flag)])

    def mouse_scroll(self, clicks: int, horizontal: bool = False) -> None:
        """clicks > 0 – aukštyn (arba į dešinę), < 0 – žemyn (arba į kairę)."""
        flag = self.MOUSEEVENTF_HWHEEL if horizontal else self.MOUSEEVENTF_WHEEL
        self._send([self._mouse(flag, data=clicks * 120)])

    # ---------- langai ----------

    def _title(self, hwnd) -> str:
        n = self.user32.GetWindowTextLengthW(hwnd)
        buf = self.ctypes.create_unicode_buffer(n + 1)
        self.user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _pid(self, hwnd) -> int:
        pid = self.wt.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, self.ctypes.byref(pid))
        return pid.value

    def _cloaked(self, hwnd) -> bool:
        value = self.ctypes.c_int(0)
        self.dwmapi.DwmGetWindowAttribute(self.wt.HWND(hwnd), 14, self.ctypes.byref(value), 4)
        return bool(value.value)

    def _window(self, hwnd) -> Window:
        pid = self._pid(hwnd)
        return Window(int(hwnd), self._title(hwnd), pid, _process_name(pid), bool(self.user32.IsIconic(hwnd)))

    def windows(self) -> list[Window]:
        """Matomi pagrindiniai programų langai (kaip užduočių juostoje), viršutinis pirmas."""
        found: list[int] = []
        proto = self.ctypes.WINFUNCTYPE(self.wt.BOOL, self.wt.HWND, self.wt.LPARAM)

        def collect(hwnd, _):
            if not self.user32.IsWindowVisible(hwnd) or self.user32.GetWindow(hwnd, 4):  # 4 = GW_OWNER
                return True
            if self.user32.GetWindowLongW(hwnd, -20) & 0x80:  # WS_EX_TOOLWINDOW
                return True
            if self.user32.GetWindowTextLengthW(hwnd) == 0 or self._cloaked(hwnd):
                return True
            found.append(hwnd)
            return True

        self.user32.EnumWindows(proto(collect), 0)
        result = [self._window(h) for h in found]
        return [w for w in result if w.title not in ("Program Manager",)]

    def foreground(self) -> Window | None:
        hwnd = self.user32.GetForegroundWindow()
        return self._window(hwnd) if hwnd else None

    def focus(self, hwnd: int) -> bool:
        h = self.wt.HWND(hwnd)
        if not self.user32.IsWindow(h):
            return False
        if self.user32.IsIconic(h):
            self.user32.ShowWindow(h, self.SW_RESTORE)
        # Windows leidžia perimti fokusą tik laikant Alt. Prieš atleidžiant Alt paspaudžiamas niekam nepriskirtas
        # klavišas (0xE8, kaip AutoHotkey), kitaip vienas Alt paspaudimas naujame lange atidaro meniu juostą ir
        # tolesnis rašymas virsta meniu komandomis
        self._send([self._key(VK["alt"], False, False)])
        self.user32.SetForegroundWindow(h)
        self._send([self._key(self.MASK_KEY, False, False), self._key(self.MASK_KEY, True, False),
                    self._key(VK["alt"], True, False)])
        for _ in range(10):
            if self.user32.GetForegroundWindow() == hwnd:
                return True
            time.sleep(0.03)
        return self.user32.GetForegroundWindow() == hwnd

    def close(self, hwnd: int) -> None:
        # Gražus uždarymas, kaip paspaudus X: programa pati paklaus dėl neišsaugotų duomenų
        self.user32.PostMessageW(self.wt.HWND(hwnd), self.WM_CLOSE, 0, 0)

    def minimize(self, hwnd: int) -> None:
        self.user32.ShowWindow(self.wt.HWND(hwnd), self.SW_MINIMIZE)

    def maximize(self, hwnd: int) -> None:
        self.user32.ShowWindow(self.wt.HWND(hwnd), self.SW_MAXIMIZE)

    def restore(self, hwnd: int) -> None:
        self.user32.ShowWindow(self.wt.HWND(hwnd), self.SW_RESTORE)

    def is_maximized(self, hwnd: int) -> bool:
        return bool(self.user32.IsZoomed(self.wt.HWND(hwnd)))

    def _dpi_aware(self):
        """Fizinės koordinatės (kaip monitors() ir ekrano nuotraukos), kad ir koks Windows mastelis."""
        self.user32.SetThreadDpiAwarenessContext.restype = self.ctypes.c_void_p
        self.user32.SetThreadDpiAwarenessContext.argtypes = (self.ctypes.c_void_p,)
        return self.user32.SetThreadDpiAwarenessContext(self.ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2

    def _dpi_restore(self, old) -> None:
        if old:
            self.user32.SetThreadDpiAwarenessContext(self.ctypes.c_void_p(old))

    def _rects(self, hwnd):
        """(lango ribos, matomos ribos be nematomo šešėlio rėmelio)."""
        r, f = self.wt.RECT(), self.wt.RECT()
        h = self.wt.HWND(hwnd)
        if not self.user32.GetWindowRect(h, self.ctypes.byref(r)):
            return None
        if self.dwmapi.DwmGetWindowAttribute(h, 9, self.ctypes.byref(f), self.ctypes.sizeof(f)):  # EXTENDED_FRAME
            f = r
        return (r.left, r.top, r.right, r.bottom), (f.left, f.top, f.right, f.bottom)

    def rect(self, hwnd: int):
        old = self._dpi_aware()
        try:
            found = self._rects(hwnd)
        finally:
            self._dpi_restore(old)
        return found[1] if found else None

    def place(self, hwnd: int, rect: tuple[int, int, int, int]) -> None:
        """Padeda langą į rect (matomos ribos). Išdidintas ar sumažintas langas pirmiausia atstatomas."""
        h = self.wt.HWND(hwnd)
        if self.user32.IsZoomed(h) or self.user32.IsIconic(h):
            self.user32.ShowWindow(h, self.SW_RESTORE)
        old = self._dpi_aware()
        try:
            found = self._rects(hwnd)
            # Windows 10/11 langai turi nematomą ~7 px rėmelį: be jo pataisos tarp langų liktų tarpai
            if found:
                (wl, wt, wr, wb), (fl, ft, fr, fb) = found
                dl, dt, dr, db = fl - wl, ft - wt, wr - fr, wb - fb
            else:
                dl = dt = dr = db = 0
            left, top, right, bottom = rect
            left, top, right, bottom = left - dl, top - dt, right + dr, bottom + db
            SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
            self.user32.SetWindowPos(h, None, left, top, right - left, bottom - top, SWP_NOZORDER | SWP_NOACTIVATE)
        finally:
            self._dpi_restore(old)


def default_desktop() -> Desktop:
    if sys.platform == "win32":
        try:
            return WinDesktop()
        except OSError:
            pass
    return UnsupportedDesktop()
