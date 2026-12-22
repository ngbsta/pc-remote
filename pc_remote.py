#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PC Remote - turns your iPhone into a touchpad, keyboard, player remote and live screen for a Windows PC on the same Wi-Fi.

Run:   python pc_remote.py          (for another port: python pc_remote.py 9000)
The touchpad and keyboard need no extra packages. The Screen tab needs dxcam + opencv-python and the
Player tab needs the winrt-* packages; the window offers to install them.
"""
import asyncio
import base64
import hashlib
import http.server
import importlib
import importlib.util
import json
import math
import os
import queue
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
import zlib
from urllib.parse import parse_qs, urlparse

_ARGS = sys.argv[1:]
DEBUG = "--debug" in _ARGS            # python pc_remote.py --debug: print every input sent to the PC
PORT = next((int(a) for a in _ARGS if a.isdigit()), 8765)
FROZEN = getattr(sys, "frozen", False)     # running as an .exe?
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))


def _data_dir():
    """Settings and the key live in the user's app data folder, not next to the .exe."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "PC Remote")
    else:
        d = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config"), "pc-remote")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        return HERE
    # older versions wrote these files next to the .exe: move them (same key, so the phone link keeps working)
    for name in ("pc_remote_key.txt", "pc_remote_settings.json", "pc_remote_no_screen.txt"):
        old, new = os.path.join(HERE, name), os.path.join(d, name)
        try:
            if os.path.isfile(old) and os.path.abspath(old) != os.path.abspath(new):
                if os.path.exists(new):
                    os.remove(old)
                else:
                    import shutil
                    shutil.move(old, new)
        except OSError:
            pass
    return d


DATA_DIR = _data_dir()
KEY_FILE = os.path.join(DATA_DIR, "pc_remote_key.txt")
NOINSTALL_FILE = os.path.join(DATA_DIR, "pc_remote_no_screen.txt")
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
APP_VERSION = "2.0"
IS_WIN = os.name == "nt"
MAX_INFLIGHT = 2          # max frames in flight to the phone (so latency doesn't pile up)

# --------------------------------------------------------------------------
# Language (PC side): Turkish / English
# --------------------------------------------------------------------------
SETTINGS_FILE = os.path.join(DATA_DIR, "pc_remote_settings.json")


def _load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_settings(d):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except OSError:
        pass


def _default_lang():
    try:
        if IS_WIN:
            import ctypes as _c
            return "tr" if (_c.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x1F else "en"
        import locale
        return "tr" if (locale.getlocale()[0] or "").lower().startswith("tr") else "en"
    except Exception:
        return "en"


SETTINGS = _load_settings()
LANG = SETTINGS.get("lang") if SETTINGS.get("lang") in ("tr", "en") else _default_lang()
EN_PC = {
    "Bağlı": "Connected", "Bağlı değil": "Not connected", "iPhone kamerasıyla okut": "Scan with your iPhone camera",
    "Linki Safari'de aç": "Open the link in Safari", "Paylaş → Add to Home Screen": "Share → Add to Home Screen", "Kopyala": "Copy", "Kopyalandı": "Copied",
    "Telefon": "Phone", "Ekran": "Screen", "Oynatıcı": "Player", "Dokunmatik": "Touch",
    "paketler kurulu değil": "packages not installed", "hazır (yavaş yakalama)": "ready (slow capture)", "kuruluyor…": "installing…",
    "Windows bilgi vermedi": "no info from Windows",
    "! Ses düzeyi okunamadı:": "! Couldn't read the volume:",
    "! Şu an çalan bilgisi okunamadı:": "! Couldn't read what's playing:",
    "hazır": "ready", "fare gibi çalışır": "works as a mouse", "Kur": "Install", "Olaylar": "Events", "ayrıntılı": "detailed",
    "Windows açılınca başlat": "Start with Windows", "Çıkış": "Quit",
    "Çarpıya basınca saat yanındaki tepside çalışmaya devam eder.": "Closing the window keeps it running in the system tray.",
    "Aç": "Open", "Linki kopyala": "Copy link", "bağlı: ": "connected: ", "bağlı değil": "not connected",
    "Arka planda çalışıyor. Kapatmak için tepsideki ikona sağ tıkla → Çıkış.":
        "Still running in the background. To quit, right-click the tray icon → Quit.",
    "Port %d açılamadı.": "Couldn't open port %d.", "Hazır. Telefonla QR'ı okut.": "Ready. Scan the QR code with your phone.",
    "Windows açılınca başlatma açık.": "Start with Windows: on.", "Windows açılınca başlatma kapalı.": "Start with Windows: off.",
    "Başlangıç ayarı yapılamadı: %s": "Couldn't change startup setting: %s",
    "Paket kurulumu tamamlandı.": "Packages installed.", "Paket kurulumu başarısız oldu (kod %d).": "Package install failed (code %d).",
    "+ Telefon bağlandı:": "+ Phone connected:", "! GDI de açılamadı:": "! GDI capture failed too:",
    "  [fare] %s tık": "  [mouse] %s click", "  [fare] %s tuş %s": "  [mouse] %s button %s", "sol": "left", "sağ": "right",
    "orta": "middle", "BASILDI": "DOWN", "bırakıldı": "up", "  [dokunma]": "  [touch]", "indi": "down", "hareket": "move",
    "kalktı": "up", "iptal": "cancel", "-> HATA %d": "-> ERROR %d", "- Telefon ayrıldı:": "- Phone disconnected:",
    "! Yanlış anahtarla bağlantı denemesi:": "! Connection attempt with wrong key:", "  Ekran akışı:": "  Screen stream:",
    "! DXGI yakalama açılamadı, GDI kullanılıyor:": "! DXGI capture failed, using GDI:",
    "! Yakalama hatası, GDI'ya geçiliyor:": "! Capture error, switching to GDI:", "! Ekran yakalanamıyor:": "! Can't capture screen:",
    "! Dokunma gönderilemedi (hata %d); açık dokunuşlar iptal ediliyor.": "! Touch injection failed (error %d); active touches cancelled.",
}


def L(text):
    return EN_PC.get(text, text) if LANG == "en" else text


# Console output runs on its own thread, so selecting text in the window doesn't freeze the server.
_log_q = queue.Queue()


class T_:
    """Translatable log text: rendered in the current language every time it is shown."""
    def __init__(self, key, *args):
        self.key, self.args = key, args

    def __str__(self):
        return L(self.key) % self.args if self.args else L(self.key)


def render(parts):
    return " ".join(str(p) for p in parts)


def log(*parts):
    _log_q.put(parts)


def _log_worker():
    while True:
        print(render(_log_q.get()), flush=True)


CLIENTS = {}          # phone IP -> number of open connections (shown in the window)
UI_Q = queue.Queue()  # commands for the window ("show" etc.)


# --------------------------------------------------------------------------
# Optional packages for screen mode
# --------------------------------------------------------------------------
np = cv2 = dxcam = None
SCREEN_WHY = ""


def load_screen_libs():
    global np, cv2, dxcam, SCREEN_WHY
    try:
        import numpy as _np
        import cv2 as _cv2
        np, cv2 = _np, _cv2
        cv2.setNumThreads(max(2, (os.cpu_count() or 4) // 2))
        SCREEN_WHY = ""
    except Exception:
        SCREEN_WHY = "opencv-python is not installed"
        return
    if IS_WIN:
        try:
            import dxcam as _dx
            dxcam = _dx
        except Exception:
            dxcam = None


def ensure_screen_deps():
    load_screen_libs()
    if not IS_WIN or FROZEN:          # the .exe already bundles these packages
        return
    missing = []
    if cv2 is None:
        missing.append("opencv-python")
    if dxcam is None:
        missing.append("dxcam")
    if not missing or os.path.exists(NOINSTALL_FILE):
        return
    print("\n  Screen mode needs these packages: " + ", ".join(missing))
    try:
        ans = input("  Install them now? [Enter = yes / n = no]: ").strip().lower()
    except EOFError:
        ans = "n"
    if ans in ("n", "no", "h", "hayır"):
        try:
            with open(NOINSTALL_FILE, "w", encoding="utf-8") as f:
                f.write("Delete this file to be asked about installing again.\n")
        except OSError:
            pass
        return
    rc = subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade"] + missing)
    if rc != 0:
        print("  Install failed; the touchpad and keyboard still work.")
    importlib.invalidate_caches()
    load_screen_libs()


# --------------------------------------------------------------------------
# Mouse / keyboard / screen (Windows)
# --------------------------------------------------------------------------
VK = {
    "esc": 0x1B, "tab": 0x09, "enter": 0x0D, "back": 0x08, "del": 0x2E, "space": 0x20, "ins": 0x2D,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22, "prtsc": 0x2C,
    "win": 0x5B, "add": 0x6B, "sub": 0x6D,
    "mute": 0xAD, "vdown": 0xAE, "vup": 0xAF, "next": 0xB0, "prev": 0xB1, "play": 0xB3,
}
VK.update({"f%d" % i: 0x6F + i for i in range(1, 13)})
MODS = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C,
            0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}
BTN = {"l": (0x0002, 0x0004), "r": (0x0008, 0x0010), "m": (0x0020, 0x0040)}

if IS_WIN:
    import ctypes
    from ctypes import wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = (("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR))

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = (("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR))

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = (("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD))

    class _U(ctypes.Union):
        _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = (("type", wt.DWORD), ("u", _U))

    user32.SendInput.argtypes = (wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wt.UINT
    user32.VkKeyScanW.argtypes = (wt.WCHAR,)
    user32.VkKeyScanW.restype = ctypes.c_short
    user32.MapVirtualKeyW.argtypes = (wt.UINT, wt.UINT)
    user32.MapVirtualKeyW.restype = wt.UINT
    user32.GetCursorPos.argtypes = (ctypes.POINTER(wt.POINT),)
    user32.GetCursorPos.restype = wt.BOOL
    user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
    user32.SetCursorPos.restype = wt.BOOL

    def _send(items):
        if items:
            arr = (INPUT * len(items))(*items)
            user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))

    def _m(flags, dx=0, dy=0, data=0):
        i = INPUT(type=0)
        i.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
        return i

    def _k(vk, up):
        flags = (0x0002 if up else 0) | (0x0001 if vk in EXTENDED else 0)
        i = INPUT(type=1)
        i.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0) & 0xFF, flags, 0, 0)
        return i

    def _u(unit, up):
        i = INPUT(type=1)
        i.ki = KEYBDINPUT(0, unit, 0x0004 | (0x0002 if up else 0), 0, 0)  # KEYEVENTF_UNICODE
        return i

    class Injector:
        def move(self, dx, dy):
            _send([_m(0x0001, dx, dy)])

        def set_pos(self, x, y):
            user32.SetCursorPos(int(x), int(y))

        def get_pos(self):
            p = wt.POINT()
            user32.GetCursorPos(ctypes.byref(p))
            return p.x, p.y

        def button(self, b, down):
            _send([_m(BTN[b][0 if down else 1])])

        def click(self, b):
            _send([_m(BTN[b][0]), _m(BTN[b][1])])

        def wheel(self, dy, dx):
            items = []
            if dy:
                items.append(_m(0x0800, data=dy))
            if dx:
                items.append(_m(0x1000, data=dx))
            _send(items)

        def replace(self, n, s):
            """Delete the last n characters and type s, all in one SendInput so no other input can get in between.
            An 'x' is typed first: it overwrites the selected text that places like the address bar add as a
            completion; otherwise the first Backspace would delete that text instead of a letter."""
            items = self._chars("x")
            for _ in range(n + 1):
                items += [_k(0x08, False), _k(0x08, True)]
            _send(items + self._chars(s))

        def text(self, s):
            _send(self._chars(s))

        def _chars(self, s):
            items = []
            for ch in s:
                if ch in "\r\n":
                    items += [_k(0x0D, False), _k(0x0D, True)]
                elif ch == "\t":
                    items += [_k(0x09, False), _k(0x09, True)]
                else:
                    b = ch.encode("utf-16-le")
                    for unit in struct.unpack("<%dH" % (len(b) // 2), b):
                        items += [_u(unit, False), _u(unit, True)]
            return items

        def key(self, mods, name):
            mods = [m for m in mods.split("+") if m in MODS]
            vk = VK.get(name)
            if vk is None:
                if len(name) != 1:
                    return
                if not mods:
                    return self.text(name)
                r = user32.VkKeyScanW(name)
                if r == -1:
                    return self.text(name)
                vk = r & 0xFF
                if (r >> 8) & 1 and "shift" not in mods:
                    mods.append("shift")
            seq = [_k(MODS[m], False) for m in mods]
            seq += [_k(vk, False), _k(vk, True)]
            seq += [_k(MODS[m], True) for m in reversed(mods)]
            _send(seq)

    def set_dpi_aware():
        try:
            user32.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):   # PER_MONITOR_AWARE_V2
                return
        except Exception:
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            return
        except Exception:
            pass
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    # --- monitors
    MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = (("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                    ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32))

    user32.EnumDisplayMonitors.argtypes = (wt.HDC, ctypes.c_void_p, MONITORENUMPROC, wt.LPARAM)
    user32.GetMonitorInfoW.argtypes = (wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW))

    def get_monitors():
        res = []

        def cb(hmon, hdc, prc, lp):
            mi = MONITORINFOEXW()
            mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcMonitor
                res.append({"l": r.left, "t": r.top, "w": r.right - r.left, "h": r.bottom - r.top,
                            "primary": bool(mi.dwFlags & 1), "name": mi.szDevice})
            return True

        try:
            user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
        except Exception:
            pass
        res.sort(key=lambda m: (not m["primary"], m["l"], m["t"]))
        return res or [{"l": 0, "t": 0, "w": 1920, "h": 1080, "primary": True, "name": ""}]

    # --- GDI capture (fallback)
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = (("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD))

    class BITMAPINFO(ctypes.Structure):
        _fields_ = (("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3))

    user32.GetDC.argtypes = (wt.HWND,)
    user32.GetDC.restype = wt.HDC
    gdi32.CreateCompatibleDC.argtypes = (wt.HDC,)
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateDIBSection.argtypes = (wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD)
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.SelectObject.argtypes = (wt.HDC, wt.HGDIOBJ)
    gdi32.SelectObject.restype = wt.HGDIOBJ
    gdi32.BitBlt.argtypes = (wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD)
    gdi32.BitBlt.restype = wt.BOOL

    class GdiGrab:
        name = "GDI"
        period = 1 / 60

        def __init__(self, mon):
            self.l, self.t, self.w, self.h = mon["l"], mon["t"], mon["w"], mon["h"]
            self.sdc = user32.GetDC(None)
            self.mdc = gdi32.CreateCompatibleDC(self.sdc)
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = self.w
            bmi.bmiHeader.biHeight = -self.h       # top-down rows
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bits = ctypes.c_void_p()
            self.bmp = gdi32.CreateDIBSection(self.mdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            if not self.bmp or not bits.value:
                raise OSError("CreateDIBSection failed")
            gdi32.SelectObject(self.mdc, self.bmp)
            buf = (ctypes.c_ubyte * (self.w * self.h * 4)).from_address(bits.value)
            self.arr = np.frombuffer(buf, dtype=np.uint8).reshape(self.h, self.w, 4)

        def grab(self):
            if not gdi32.BitBlt(self.mdc, 0, 0, self.w, self.h, self.sdc, self.l, self.t,
                                0x00CC0020 | 0x40000000):   # SRCCOPY | CAPTUREBLT
                raise OSError("BitBlt failed")
            return cv2.cvtColor(self.arr, cv2.COLOR_BGRA2BGR)

    # --- DXGI capture (fast path, dxcam)
    def _dx_outputs():
        try:
            txt = dxcam.output_info()
        except Exception:
            return []
        out = []
        for m in re.finditer(r"Device\[(\d+)\]\s*Output\[(\d+)\]:\s*Res:\((\d+),\s*(\d+)\)\s*Rot:(\d+)\s*Primary:(\w+)",
                             str(txt)):
            out.append({"dev": int(m[1]), "out": int(m[2]), "w": int(m[3]), "h": int(m[4]),
                        "primary": m[6].lower() == "true"})
        return out

    def _dx_target(mon):
        mons = get_monitors()
        outs = _dx_outputs()
        used = set()
        for mm in mons:
            sizes = ((mm["w"], mm["h"]), (mm["h"], mm["w"]))
            cand = [o for o in outs if (o["dev"], o["out"]) not in used and (o["w"], o["h"]) in sizes
                    and o["primary"] == mm["primary"]]
            cand = cand or [o for o in outs if (o["dev"], o["out"]) not in used and (o["w"], o["h"]) in sizes]
            if cand:
                used.add((cand[0]["dev"], cand[0]["out"]))
                if (mm["l"], mm["t"], mm["w"], mm["h"]) == (mon["l"], mon["t"], mon["w"], mon["h"]):
                    return cand[0]["dev"], cand[0]["out"]
        return None

    class DxGrab:
        name = "DXGI"
        period = 0.004

        def __init__(self, mon):
            if mon["primary"]:
                self.cam = dxcam.create(output_color="BGR")
            else:
                t = _dx_target(mon)
                if t is None:
                    raise RuntimeError("this screen does not match any DXGI output")
                self.cam = dxcam.create(device_idx=t[0], output_idx=t[1], output_color="BGR")
            if self.cam is None:
                raise RuntimeError("dxcam.create returned nothing")
            f, t0 = None, time.time()
            while f is None and time.time() - t0 < 1.5:
                f = self.cam.grab()
                if f is None:
                    time.sleep(0.02)
            if f is None:
                try:
                    f = self.cam.grab(new_frame_only=False)
                except TypeError:
                    pass
            if f is not None and (f.shape[1], f.shape[0]) not in ((mon["w"], mon["h"]), (mon["h"], mon["w"])):
                raise RuntimeError("DXGI resolution does not match the screen")
            self.first = f

        def grab(self):
            if self.first is not None:
                f, self.first = self.first, None
                return f
            return self.cam.grab()

    def make_grabber(mon):
        if dxcam is not None:
            try:
                return DxGrab(mon)
            except Exception as e:
                log(T_("! DXGI yakalama açılamadı, GDI kullanılıyor:"), e)
        return GdiGrab(mon)

    def copy_to_clipboard(text):
        try:
            subprocess.run(["clip"], input=text.encode("utf-16-le"), check=True,
                           creationflags=0x08000000)   # CREATE_NO_WINDOW
            return True
        except Exception:
            return False

    def console_tweaks():
        try:
            k32 = ctypes.windll.kernel32
            h = k32.GetStdHandle(-11)
            mode = wt.DWORD()
            if k32.GetConsoleMode(h, ctypes.byref(mode)):
                k32.SetConsoleMode(h, mode.value | 0x0004)   # colored output (QR)
            k32.SetConsoleTitleW("PC Remote")
        except Exception:
            pass

    # --- real touch input (Windows 8+ InjectTouchInput)
    class POINTER_INFO(ctypes.Structure):
        _fields_ = (("pointerType", wt.DWORD), ("pointerId", ctypes.c_uint32), ("frameId", ctypes.c_uint32),
                    ("pointerFlags", ctypes.c_uint32), ("sourceDevice", wt.HANDLE), ("hwndTarget", wt.HWND),
                    ("ptPixelLocation", wt.POINT), ("ptHimetricLocation", wt.POINT),
                    ("ptPixelLocationRaw", wt.POINT), ("ptHimetricLocationRaw", wt.POINT),
                    ("dwTime", wt.DWORD), ("historyCount", ctypes.c_uint32), ("InputData", ctypes.c_int32),
                    ("dwKeyStates", wt.DWORD), ("PerformanceCount", ctypes.c_uint64), ("ButtonChangeType", ctypes.c_int))

    class POINTER_TOUCH_INFO(ctypes.Structure):
        _fields_ = (("pointerInfo", POINTER_INFO), ("touchFlags", ctypes.c_uint32), ("touchMask", ctypes.c_uint32),
                    ("rcContact", wt.RECT), ("rcContactRaw", wt.RECT), ("orientation", ctypes.c_uint32),
                    ("pressure", ctypes.c_uint32))

    def touch_init(maxc):
        try:
            user32.InitializeTouchInjection.argtypes = (ctypes.c_uint32, wt.DWORD)
            user32.InitializeTouchInjection.restype = wt.BOOL
            user32.InjectTouchInput.argtypes = (ctypes.c_uint32, ctypes.POINTER(POINTER_TOUCH_INFO))
            user32.InjectTouchInput.restype = wt.BOOL
            return bool(user32.InitializeTouchInjection(maxc, 1))      # TOUCH_FEEDBACK_DEFAULT
        except Exception:
            return False

    def touch_inject(items):
        """items: [(pointerId, x, y, flags)] -> (ok, error_code)"""
        arr = (POINTER_TOUCH_INFO * len(items))()
        for i, (pid, x, y, fl) in enumerate(items):
            t = arr[i]
            t.pointerInfo.pointerType = 2                               # PT_TOUCH
            t.pointerInfo.pointerId = pid
            t.pointerInfo.pointerFlags = fl
            t.pointerInfo.ptPixelLocation.x = x
            t.pointerInfo.ptPixelLocation.y = y
            t.touchMask = 0x7                                           # contact area | orientation | pressure
            t.rcContact.left, t.rcContact.top, t.rcContact.right, t.rcContact.bottom = x - 2, y - 2, x + 2, y + 2
            t.orientation = 90
            t.pressure = 32000
        err = 0
        for _ in range(40):
            if user32.InjectTouchInput(len(items), arr):
                return True, 0
            err = ctypes.get_last_error()
            if err != 21:                                               # ERROR_NOT_READY -> retry
                break
            time.sleep(0.001)
        return False, err

    # --- is the cursor visible, and which shape
    class CURSORINFO(ctypes.Structure):
        _fields_ = (("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hCursor", wt.HANDLE), ("ptScreenPos", wt.POINT))

    user32.GetCursorInfo.argtypes = (ctypes.POINTER(CURSORINFO),)
    user32.GetCursorInfo.restype = wt.BOOL
    user32.LoadCursorW.argtypes = (wt.HINSTANCE, ctypes.c_void_p)
    user32.LoadCursorW.restype = wt.HANDLE
    CURSOR_SHAPES = {}
    for _idc, _sh in ((32512, 1), (32513, 2), (32514, 3), (32515, 4), (32642, 5), (32643, 6), (32644, 7),
                      (32645, 8), (32646, 9), (32648, 10), (32649, 11), (32650, 1)):
        _h = user32.LoadCursorW(None, ctypes.c_void_p(_idc))
        if _h:
            CURSOR_SHAPES[_h] = _sh

    def cursor_state():
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if not user32.GetCursorInfo(ctypes.byref(ci)):
            x, y = INJ.get_pos()
            return x, y, 1
        shape = CURSOR_SHAPES.get(ci.hCursor or 0, 1) if ci.flags & 1 else 0   # 0 = hidden (Windows hides it while touching)
        return ci.ptScreenPos.x, ci.ptScreenPos.y, shape

else:
    # ---- Not Windows: fake input + fake screen for testing ----
    class Injector:
        def __init__(self):
            self.pos = [1280, 720]

        def move(self, dx, dy):
            self.pos[0] += dx
            self.pos[1] += dy
            print("[input] move", dx, dy, flush=True)

        def set_pos(self, x, y):
            self.pos = [int(x), int(y)]
            print("[input] set_pos", int(x), int(y), flush=True)

        def get_pos(self):
            return tuple(self.pos)

        def __getattr__(self, name):
            return lambda *a: print("[input]", name, *a, flush=True)

    def set_dpi_aware():
        pass

    def get_monitors():
        return [{"l": 0, "t": 0, "w": 2560, "h": 1440, "primary": True, "name": "TEST1"},
                {"l": 2560, "t": 0, "w": 1920, "h": 1080, "primary": False, "name": "TEST2"}]

    class FakeGrab:
        name = "TEST"
        period = 1 / 60

        def __init__(self, mon):
            self.w, self.h, self.i = mon["w"], mon["h"], 0
            base = np.zeros((self.h, self.w, 3), np.uint8)
            base[:] = (40, 28, 22)
            for x in range(0, self.w, 80):
                cv2.line(base, (x, 0), (x, self.h), (60, 50, 45), 1)
            for y in range(0, self.h, 80):
                cv2.line(base, (0, y), (self.w, y), (60, 50, 45), 1)
            for j in range(12):
                cv2.putText(base, "Kucuk yazi testi satir %d - The quick brown fox jumps" % j,
                            (100, 700 + j * 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (230, 230, 230), 1, cv2.LINE_AA)
            cv2.putText(base, mon["name"], (self.w - 400, 120), cv2.FONT_HERSHEY_SIMPLEX, 3, (80, 200, 255), 5)
            self.base = base

        def grab(self):
            self.i += 1
            f = self.base.copy()
            x = (self.i * 14) % (self.w - 300)
            cv2.rectangle(f, (x, 260), (x + 300, 520), (255, 140, 30), -1)
            cv2.putText(f, "frame %d" % self.i, (80, 160), cv2.FONT_HERSHEY_SIMPLEX, 3, (255, 255, 255), 6)
            return f

    def make_grabber(mon):
        return FakeGrab(mon)

    def copy_to_clipboard(text):
        return False

    def console_tweaks():
        pass

    def touch_init(maxc):
        return True

    def touch_inject(items):
        names = {0x10006: "down", 0x20006: "move", 0x40000: "up", 0x48000: "cancel"}
        print("[touch]", " ".join("%d:%s@%d,%d" % (p, names.get(f, hex(f)), x, y) for p, x, y, f in items), flush=True)
        return True, 0

    def cursor_state():
        x, y = INJ.get_pos()
        return x, y, 1


INJ = Injector()


# --------------------------------------------------------------------------
# Touchscreen: fingers on the phone reach the PC as real touches
# --------------------------------------------------------------------------
P_DOWN = 0x2 | 0x4 | 0x10000       # INRANGE | INCONTACT | DOWN
P_MOVE = 0x2 | 0x4 | 0x20000       # INRANGE | INCONTACT | UPDATE
P_UP = 0x40000                     # UP
P_CANCEL = 0x40000 | 0x8000        # UP | CANCELED


class TouchInjector:
    MAX = 10

    def __init__(self):
        self.ok = touch_init(self.MAX)
        self.lock = threading.Lock()
        self.c = {}        # pointerId -> [x, y, last_client_time, key, update_sent]
        self.keys = {}     # (connection, phone_slot) -> pointerId
        self.last = 0.0
        self.warned = False
        if self.ok:
            threading.Thread(target=self._keepalive, daemon=True).start()

    def apply(self, owner, events):
        if not self.ok:
            return
        now = time.perf_counter()
        with self.lock:
            downs, moved, ends = [], False, {}
            for kind, slot, x, y in events:
                key = (owner, slot)
                pid = self.keys.get(key)
                if kind == "d" and pid is None:
                    free = [p for p in range(self.MAX) if p not in self.c]
                    if not free:
                        continue
                    pid = free[0]
                    self.keys[key] = pid
                    self.c[pid] = [x, y, now, key, False, None, None]   # ..., last injected x, y
                    downs.append(pid)
                elif pid is None or pid not in self.c:
                    continue
                elif kind in ("d", "m"):
                    ct = self.c[pid]
                    ct[0], ct[1], ct[2] = x, y, now
                    moved = True
                elif kind in ("u", "c"):
                    ends[pid] = P_UP if kind == "u" else P_CANCEL
            if any(not self.c[p][4] for p in ends if p in self.c):
                # Windows: at least one UPDATE frame must be sent at the same spot before the finger lifts
                self._frame({p: P_DOWN for p in downs})
                downs = []
            touched = {p: P_DOWN for p in downs}
            touched.update(ends)
            if touched or moved:
                self._frame(touched)

    def release(self, owner):
        """When the connection drops, cancel that phone's fingers (so no touch stays stuck)."""
        evs = [("c", slot, 0, 0) for (o, slot) in list(self.keys) if o == owner]
        if evs:
            self.apply(owner, evs)

    def _frame(self, touched):
        # Every frame must include ALL active touches on the desktop; unchanged ones go as UPDATE.
        # When a finger lifts (UP), use the last position that was sent to Windows.
        items = []
        for pid, ct in sorted(self.c.items()):
            fl = touched.get(pid, P_MOVE)
            if fl & P_UP and ct[5] is not None:
                items.append((pid, ct[5], ct[6], fl))
            else:
                items.append((pid, ct[0], ct[1], fl))
        if not items:
            return
        ok, err = touch_inject(items)
        if DEBUG:
            names = {P_DOWN: "indi", P_MOVE: "hareket", P_UP: "kalktı", P_CANCEL: "iptal"}
            parts = [T_("  [dokunma]")]
            for pid_, x_, y_, f_ in items:
                parts += ["#%d" % pid_, T_(names.get(f_, str(f_))), "%d,%d" % (x_, y_)]
            if not ok:
                parts.append(T_("-> HATA %d", err))
            log(*parts)
        if ok:
            self.last = time.perf_counter()
            for pid, x, y, fl in items:
                ct = self.c[pid]
                ct[5], ct[6] = x, y
                if fl == P_MOVE:
                    ct[4] = True
            ended = [pid for pid, x, y, fl in items if fl & P_UP]
        else:
            if not self.warned:
                self.warned = True
                log(T_("! Dokunma gönderilemedi (hata %d); açık dokunuşlar iptal ediliyor.", err))
            # cancel every touch Windows may still hold, at its last known position
            clean = [(pid, ct[5], ct[6], P_CANCEL) for pid, ct in sorted(self.c.items()) if ct[5] is not None]
            if clean:
                touch_inject(clean)
            ended = list(self.c)
        for pid in ended:
            ct = self.c.pop(pid, None)
            if ct:
                self.keys.pop(ct[3], None)

    def _keepalive(self):
        # Keep sending frames while a finger is still (so press-and-hold isn't cancelled); cancel touches
        # the phone stopped reporting after 1.5 s (so nothing stays stuck on the PC if the phone locks).
        while True:
            time.sleep(0.04)
            with self.lock:
                if not self.c:
                    continue
                now = time.perf_counter()
                stale = {pid: P_CANCEL for pid, ct in self.c.items() if now - ct[2] > 1.5}
                if stale or now - self.last > 0.06:
                    self._frame(stale)


TOUCH = None


def mon_key(m):
    return (m["l"], m["t"], m["w"], m["h"])


# --------------------------------------------------------------------------
# Screen capture hub: one grabber per monitor, shared by all viewers
# --------------------------------------------------------------------------
class Hub:
    def __init__(self, mon):
        self.mon = mon
        self.cv = threading.Condition()
        self.frame, self.seq = None, 0
        self.users, self.running = 0, False
        self.grabber = make_grabber(mon)
        self.backend = self.grabber.name

    def acquire(self):
        with self.cv:
            self.users += 1
            if not self.running:
                self.running = True
                threading.Thread(target=self._run, daemon=True).start()

    def release(self):
        with self.cv:
            self.users -= 1

    def _run(self):
        fails = 0
        while True:
            with self.cv:
                if self.users <= 0:
                    self.running = False
                    return
            t = time.perf_counter()
            try:
                f = self.grabber.grab()
                fails = 0
            except Exception as e:
                f = None
                fails += 1
                if fails == 5 and IS_WIN and self.backend != "GDI":
                    log(T_("! Yakalama hatası, GDI'ya geçiliyor:"), e)
                    try:
                        self.grabber = GdiGrab(self.mon)
                        self.backend = "GDI"
                    except Exception as e2:
                        log(T_("! GDI de açılamadı:"), e2)
                time.sleep(0.1)
            if f is not None:
                with self.cv:
                    self.frame = f
                    self.seq += 1
                    self.cv.notify_all()
            d = self.grabber.period - (time.perf_counter() - t)
            if d > 0:
                time.sleep(d)


HUBS = {}
HUBS_LOCK = threading.Lock()


def get_hub(mon):
    with HUBS_LOCK:
        k = mon_key(mon)
        if k not in HUBS:
            HUBS[k] = Hub(mon)
        return HUBS[k]


def encode(frame, region, maxw, quality):
    """Crop the visible region, scale it to fit the phone, encode as JPEG."""
    H, W = frame.shape[:2]
    x0 = min(max(int(region[0] * W), 0), W - 16)
    y0 = min(max(int(region[1] * H), 0), H - 16)
    x1 = min(max(int(math.ceil(region[2] * W)), x0 + 16), W)
    y1 = min(max(int(math.ceil(region[3] * H)), y0 + 16), H)
    sub = frame[y0:y1, x0:x1]
    sw, sh = x1 - x0, y1 - y0
    s = min(1.0, maxw / sw, maxw / sh)
    if s < 1.0:
        tw, th = max(16, int(sw * s)), max(16, int(sh * s))
        k = min(sw // tw, sh // th)
        if k >= 2:   # fast integer-ratio downscale first (INTER_AREA fast path), then fine adjustment
            sw2, sh2 = (sw // k) * k, (sh // k) * k
            sub = cv2.resize(sub[:sh2, :sw2], (sw2 // k, sh2 // k), interpolation=cv2.INTER_AREA)
            x1, y1 = x0 + sw2, y0 + sh2
        if (sub.shape[1], sub.shape[0]) != (tw, th):
            sub = cv2.resize(sub, (tw, th), interpolation=cv2.INTER_LINEAR)
    params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
    if quality >= 80 and hasattr(cv2, "IMWRITE_JPEG_SAMPLING_FACTOR"):
        params += [cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444]
    ok, buf = cv2.imencode(".jpg", sub, params)
    return buf.tobytes(), (x0 / W, y0 / H, x1 / W, y1 / H)


# --------------------------------------------------------------------------
# Connection state
# --------------------------------------------------------------------------
CONNS = set()                                    # connected phones
INST = secrets.token_hex(8)                      # id of this run: lets the phone verify that the permanent address is this PC


def local_host():
    """Permanent address: stays the same when the IP changes (mDNS: PCNAME.local)."""
    n = socket.gethostname().split(".")[0].lower()
    return n + ".local" if re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", n) else ""


class Conn:
    def __init__(self, handler):
        self.h = handler
        self.alive = True
        self.out = queue.Queue()
        self.cv = threading.Condition()
        self.held = set()
        self.streaming, self.gen = False, 0
        self.mon = get_monitors()[0]
        self.region = (0.0, 0.0, 1.0, 1.0)
        self.maxw, self.quality, self.fps = 1600, 70, 60
        self.inflight, self.force = 0, True
        self.cursor = None
        threading.Thread(target=self._writer, daemon=True).start()

    def _writer(self):
        try:
            while True:
                item = self.out.get()
                if item is None:
                    return
                self.h._ws_send(item[0], item[1])
        except OSError:
            self.alive = False

    def send(self, data, op=1):
        if self.alive:
            self.out.put((data, op))

    def close(self):
        self.alive = False
        self.streaming = False
        with self.cv:
            self.cv.notify_all()
        self.out.put(None)

    def cursor_msg(self, force=False):
        x, y, shape = cursor_state()
        m = self.mon
        if m["l"] <= x < m["l"] + m["w"] and m["t"] <= y < m["t"] + m["h"]:
            c = ((x - m["l"]) * 10000 // m["w"], (y - m["t"]) * 10000 // m["h"], shape)
        else:
            c = (-1, -1, 0)
        if force or c != self.cursor:
            self.cursor = c
            return b"c,%d,%d,%d" % c
        return None

    def info(self, backend=""):
        mons = get_monitors()
        idx = next((i for i, m in enumerate(mons) if mon_key(m) == mon_key(self.mon)), 0)
        d = {"ok": cv2 is not None, "why": SCREEN_WHY, "be": backend, "mon": idx,
             "touch": bool(TOUCH and TOUCH.ok), "mw": MEDIA.why, "id": INST, "host": local_host(),
             "mons": [{"w": m["w"], "h": m["h"], "p": m["primary"]} for m in mons]}
        return ("i," + json.dumps(d, separators=(",", ":"))).encode()

    def start_stream(self):
        if self.streaming or cv2 is None:
            return
        self.streaming = True
        self.gen += 1
        with self.cv:
            self.inflight = 0
        self.force = True
        threading.Thread(target=stream_loop, args=(self, self.gen), daemon=True).start()


def stream_loop(conn, gen):
    hub, key = None, None
    last_seq, last_crc, last_r, next_t = -1, None, None, 0.0
    try:
        while conn.alive and conn.streaming and conn.gen == gen:
            mon = conn.mon
            if mon_key(mon) != key:
                if hub:
                    hub.release()
                try:
                    hub = get_hub(mon)
                except Exception as e:
                    log(T_("! Ekran yakalanamıyor:"), e)
                    conn.send(conn.info("hata"))
                    return
                hub.acquire()
                key, last_seq, conn.force = mon_key(mon), -1, True
                conn.send(conn.info(hub.backend))
                log(T_("  Ekran akışı:"), "%dx%d" % (mon["w"], mon["h"]), "-", hub.backend)
            c = conn.cursor_msg()
            if c:
                conn.send(c)
            with conn.cv:
                if conn.inflight >= MAX_INFLIGHT:
                    conn.cv.wait(0.02)
                    continue
            now = time.perf_counter()
            if now < next_t and not conn.force:
                time.sleep(min(next_t - now, 0.008))
                continue
            with hub.cv:
                if hub.seq == last_seq and not conn.force:
                    hub.cv.wait(0.008)
                frame, seq = hub.frame, hub.seq
            if frame is None or (seq == last_seq and not conn.force):
                continue
            force, conn.force = conn.force, False
            t0 = time.perf_counter()
            jpg, r = encode(frame, conn.region, conn.maxw, conn.quality)
            last_seq = seq
            crc = zlib.crc32(jpg)
            if not force and crc == last_crc and r == last_r:
                continue
            last_crc, last_r = crc, r
            hdr = struct.pack(">BBHHHHHHH", 0x46, 0, *(int(round(v * 65535)) for v in r), 0, 0, 0)
            with conn.cv:
                conn.inflight += 1
            conn.send(hdr + jpg, 2)
            next_t = t0 + 1.0 / conn.fps
    finally:
        if hub:
            hub.release()


def _clamp(v, a, b):
    return max(a, min(b, v))


def handle(msg, conn):
    """Handle one message from the phone; returns the reply (bytes) or None."""
    c = msg[:1]
    try:
        if c == "f":                                    # frame acknowledged
            with conn.cv:
                conn.inflight = max(0, conn.inflight - 1)
                conn.cv.notify_all()
            return None
        if c == "m":
            _, x, y = msg.split(",")
            INJ.move(_clamp(int(x), -3000, 3000), _clamp(int(y), -3000, 3000))
            return conn.cursor_msg(True) if conn.streaming else b""
        if c == "a":                                    # absolute position (tapping the screen)
            _, x, y = msg.split(",")
            m = conn.mon
            INJ.set_pos(m["l"] + _clamp(int(x), 0, 9999) * m["w"] // 10000,
                        m["t"] + _clamp(int(y), 0, 9999) * m["h"] // 10000)
            return conn.cursor_msg(True) if conn.streaming else b""
        if c == "T":                                    # touchscreen: "T,d:slot:x:y;m:...;u:..."
            if TOUCH is not None and TOUCH.ok:
                m = conn.mon
                ev = []
                for part in msg[2:].split(";"):
                    k, sl, x, y = part.split(":")
                    px = m["l"] + _clamp(int(x), 0, 9999) * m["w"] // 10000
                    py = m["t"] + _clamp(int(y), 0, 9999) * m["h"] // 10000
                    ev.append((k, _clamp(int(sl), 0, 31),
                               _clamp(px, m["l"] + 2, m["l"] + m["w"] - 3), _clamp(py, m["t"] + 2, m["t"] + m["h"] - 3)))
                TOUCH.apply(id(conn), ev)
            return b""
        if c == "w":
            _, y, x = msg.split(",")
            INJ.wheel(_clamp(int(y), -2400, 2400), _clamp(int(x), -2400, 2400))
        elif c == "c":
            if msg[2:3] in BTN:
                if DEBUG:
                    log(T_("  [fare] %s tık", T_({"l": "sol", "r": "sağ", "m": "orta"}[msg[2:3]])))
                INJ.click(msg[2:3])
        elif c == "b":
            _, b, d = msg.split(",")
            if b in BTN:
                down = d == "1"
                if DEBUG:
                    log(T_("  [fare] %s tuş %s", T_({"l": "sol", "r": "sağ", "m": "orta"}[b]), T_("BASILDI" if down else "bırakıldı")))
                INJ.button(b, down)
                (conn.held.add if down else conn.held.discard)(b)
        elif c == "t":
            INJ.text(msg[2:])
        elif c == "R":
            _, n, s = msg.split(",", 2)
            INJ.replace(_clamp(int(n), 0, 500), s)
        elif c == "k":
            _, mods, name = msg.split(",", 2)
            INJ.key(mods, name)
        elif c == "P":
            MEDIA.command(msg[2:])
        elif c == "V":
            VOLUME.command(msg[2:])
        elif c == "p":
            return msg.encode()
        elif c == "s":
            if msg[2:3] == "1":
                conn.start_stream()
            else:
                conn.streaming = False
        elif c == "q":
            _, w, q, fps = msg.split(",")
            conn.maxw, conn.quality, conn.fps = _clamp(int(w), 320, 3840), _clamp(int(q), 20, 95), _clamp(int(fps), 5, 120)
            conn.force = True
        elif c == "v":
            v = [_clamp(int(p), 0, 10000) / 10000 for p in msg.split(",")[1:5]]
            if v[2] - v[0] >= 0.02 and v[3] - v[1] >= 0.02:
                conn.region = tuple(v)
                conn.force = True
        elif c == "n":
            mons = get_monitors()
            i = int(msg[2:])
            if 0 <= i < len(mons):
                conn.mon = mons[i]
                conn.region = (0.0, 0.0, 1.0, 1.0)
                conn.force = True
            return conn.info(HUBS[mon_key(conn.mon)].backend if mon_key(conn.mon) in HUBS else "")
    except ValueError:
        pass
    return b""


# --------------------------------------------------------------------------
# HTTP + WebSocket server (standard library only)
# --------------------------------------------------------------------------
def load_key():
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            k = f.read().strip()
        if k:
            return k
    except OSError:
        pass
    k = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(6))
    try:
        with open(KEY_FILE, "w", encoding="utf-8") as f:
            f.write(k)
    except OSError:
        pass
    return k


KEY = load_key()
ICON_ICO = base64.b64decode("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")   # icon for the .exe (build_exe.bat writes it from here)
ICON_PNG = base64.b64decode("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")


def _unmask(data, mask):
    n = len(data)
    m = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big")


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PCRemote"

    def log_message(self, *args):
        pass

    def _reply(self, code, body, ctype="text/html; charset=utf-8", extra=()):
        body = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for h, v in extra:
            self.send_header(h, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        k = parse_qs(u.query).get("k", [""])[0]
        ok = secrets.compare_digest(k.encode(), KEY.encode())
        if u.path == "/ws":
            if ok and self.headers.get("Upgrade", "").lower() == "websocket":
                return self._websocket()
            log(T_("! Yanlış anahtarla bağlantı denemesi:"), self.client_address[0])
            return self._reply(403, "forbidden", "text/plain")
        if u.path in ("/_show", "/_hello", "/_quit"):   # started a second time on the same PC
            if not (ok and self.client_address[0] == "127.0.0.1"):
                return self._reply(403, "forbidden", "text/plain")
            if u.path == "/_show":
                UI_Q.put("show")
            elif u.path == "/_quit":
                UI_Q.put("quit")
            return self._reply(200, APP_VERSION, "text/plain")
        if u.path == "/_id":                             # phone: is PCNAME.local really this program?
            return self._reply(200, INST, "text/plain", (("Access-Control-Allow-Origin", "*"),))
        if u.path == "/art":
            a = MEDIA.art.get(parse_qs(u.query).get("v", [""])[0]) if ok else None
            return self._reply(200, a[1], a[0]) if a else self._reply(404, "not found", "text/plain")
        if u.path in ("/icon.png", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
            return self._reply(200, ICON_PNG, "image/png")
        if u.path == "/manifest.webmanifest":
            if not ok:
                return self._reply(403, "forbidden", "text/plain")
            man = {"name": "PC Remote", "short_name": "PC Remote", "start_url": "/?k=" + KEY, "scope": "/",
                   "display": "standalone", "background_color": "#171a18", "theme_color": "#171a18",
                   "icons": [{"src": "/icon.png?v=" + APP_VERSION, "sizes": "180x180", "type": "image/png"}]}
            return self._reply(200, json.dumps(man), "application/manifest+json")
        if u.path in ("/", "/index.html"):
            if not ok:
                return self._reply(403, BAD_PAGE)
            return self._reply(200, PAGE)
        self._reply(404, "not found", "text/plain")

    def _ws_send(self, payload=b"", op=1):
        n = len(payload)
        if n < 126:
            hdr = bytes((0x80 | op, n))
        elif n < 65536:
            hdr = bytes((0x80 | op, 126)) + struct.pack(">H", n)
        else:
            hdr = bytes((0x80 | op, 127)) + struct.pack(">Q", n)
        self.wfile.write(hdr + payload)

    def _websocket(self):
        acc = base64.b64encode(hashlib.sha1(
            (self.headers.get("Sec-WebSocket-Key", "") + WS_GUID).encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", acc)
        self.end_headers()
        self.close_connection = True
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        peer = self.client_address[0]
        CLIENTS[peer] = CLIENTS.get(peer, 0) + 1
        log(T_("+ Telefon bağlandı:"), peer)
        conn = Conn(self)
        conn.send(conn.info())
        CONNS.add(conn)
        conn.send(MEDIA.message())
        if VOLUME.state:
            conn.send(VOLUME.message())
        buf, rf = b"", self.rfile
        try:
            while conn.alive:
                h = rf.read(2)
                if len(h) < 2:
                    break
                fin, op, n = h[0] & 0x80, h[0] & 0x0F, h[1] & 0x7F
                if n == 126:
                    n = struct.unpack(">H", rf.read(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", rf.read(8))[0]
                if n > 1 << 20:
                    break
                mask = rf.read(4) if h[1] & 0x80 else None
                data = rf.read(n)
                if len(data) < n:
                    break
                if mask:
                    data = _unmask(data, mask)
                if op == 8:
                    conn.send(b"", 8)
                    break
                if op == 9:
                    conn.send(data, 10)
                    continue
                if op in (0, 1):
                    buf += data
                    if not fin:
                        continue
                    msg, buf = buf.decode("utf-8", "replace"), b""
                    reply = handle(msg, conn)
                    # Tiny reply to every message, so the phone's TCP doesn't queue messages while waiting for an ACK.
                    if reply is not None:
                        conn.send(reply)
        except (OSError, ValueError, struct.error):
            pass
        finally:
            CONNS.discard(conn)
            conn.close()
            if TOUCH is not None:
                TOUCH.release(id(conn))
            for b in list(conn.held):                # don't leave a button pressed if the connection drops
                INJ.button(b, False)
            CLIENTS[peer] = CLIENTS.get(peer, 1) - 1
            if CLIENTS[peer] <= 0:
                CLIENTS.pop(peer, None)
            log(T_("- Telefon ayrıldı:"), peer)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not IS_WIN


def lan_ips():
    ips = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ips.append(s.getsockname()[0])
    except OSError:
        pass
    finally:
        s.close()
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips and not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.append(ip)
    except OSError:
        pass
    return ips or ["127.0.0.1"]




# --------------------------------------------------------------------------
# Now playing: passes Windows media sessions (SMTC) to the phone
# Optional packages: winrt-Windows.Media.Control etc. Without them only the now playing info is off.
# --------------------------------------------------------------------------
MEDIA_PKGS = ["winrt-runtime", "winrt-Windows.Media.Control", "winrt-Windows.Media", "winrt-Windows.Foundation",
              "winrt-Windows.Foundation.Collections", "winrt-Windows.Storage.Streams"]
MEDIA_APPS = (("spotify", "Spotify"), ("chrome", "Chrome"), ("msedge", "Edge"), ("308046b0af4a39cb", "Firefox"),
              ("firefox", "Firefox"), ("opera", "Opera"), ("brave", "Brave"), ("vlc", "VLC"), ("netflix", "Netflix"),
              ("zunevideo", "Media Player"), ("zunemusic", "Media Player"))


def _img_type(b):
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:2] == b"\xff\xd8":
        return "image/jpeg"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:3] == b"GIF":
        return "image/gif"
    return "image/bmp" if b[:2] == b"BM" else None


class Media:
    def __init__(self):
        self.ok, self.why = False, "off"        # why: off | pkg | err
        self.state, self.sent, self.sent_at = None, None, 0.0
        self.art = {}                           # id -> (type, data), last few covers
        self.session, self.start_ms, self.sources = None, 0, []
        self.key, self.polls, self.art_id = None, 0, ""
        self.fast_until = 0.0
        self.loop = self.q = None
        self.err = ""
        self.pin = None                         # source picked on the phone (app id)

    def start(self):
        if self.loop is not None:
            return
        try:
            import winrt.windows.foundation             # noqa: F401  (returned types need these)
            import winrt.windows.foundation.collections  # noqa: F401
            import winrt.windows.media as wmedia
            import winrt.windows.media.control as control
            import winrt.windows.storage.streams as streams
        except Exception as e:
            self.why, self.err = "pkg", str(e)
            return
        self.control, self.streams, self.media = control, streams, wmedia
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self._thread, daemon=True).start()

    def _thread(self):
        try:
            from winrt.runtime import ApartmentType, init_apartment
            init_apartment(ApartmentType.MULTI_THREADED)
        except Exception:
            pass                                        # Windows initializes it when needed
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._main())

    async def _main(self):
        self.q = asyncio.Queue()
        mgr, wait = None, 0.0
        while True:
            try:
                cmd = await asyncio.wait_for(self.q.get(), max(0.05, wait))
            except asyncio.TimeoutError:
                cmd = None
            try:
                if mgr is None:
                    M = self.control.GlobalSystemMediaTransportControlsSessionManager
                    mgr = await self._to(M.request_async())
                    self.ok, self.why = True, ""
                if cmd:
                    await self._command(cmd)
                    self.fast_until = time.monotonic() + 2.0
                    wait = 0.25
                    continue
                if CONNS:
                    await self._poll(mgr)
                    self.ok, self.why = True, ""
                wait = 0.3 if time.monotonic() < self.fast_until else 1.0
            except Exception as e:
                txt = "%s: %s" % (type(e).__name__, e)
                if txt != self.err:                     # don't log the same error every second
                    self.err = txt
                    log(T_("! Şu an çalan bilgisi okunamadı:"), txt)
                self.ok, self.why, mgr, wait = False, "err", None, 5.0
                self.session = None
                self._publish(None)

    @staticmethod
    async def _to(op, sec=4):
        async def run():
            return await op
        return await asyncio.wait_for(run(), sec)

    def _pick(self, mgr):
        P = self.control.GlobalSystemMediaTransportControlsSessionPlaybackStatus
        cur = mgr.get_current_session()
        found = {}                                      # app id -> (session, info, playing)
        for s in ([cur] if cur is not None else []) + list(mgr.get_sessions()):
            try:
                info = s.get_playback_info()
                st = info.playback_status
                aid = (s.source_app_user_model_id or "").lower()
            except Exception:                           # the app may have just closed
                continue
            if st in (P.PLAYING, P.PAUSED, P.CHANGING, P.OPENED) and (aid not in found or (st == P.PLAYING and not found[aid][2])):
                found[aid] = (s, info, st == P.PLAYING)
        self.sources = [["%08x" % zlib.crc32(a.encode()), self._app(a), int(f[2])] for a, f in found.items()]
        if not found:
            return None, None, False
        for a, f in found.items():
            if self.pin == "%08x" % zlib.crc32(a.encode()):
                return f
        self.pin = None
        return next((f for f in found.values() if f[2]), next(iter(found.values())))

    @staticmethod
    def _app(aid):
        n = next((n for k, n in MEDIA_APPS if k in aid), "")
        if not n:                                       # unknown app: "player.exe" -> "Player"
            n = re.split(r"[\\\\/]", aid.split("!")[0])[-1].split("_")[0].replace(".exe", "").split(".")[-1][:24].title()
        return n

    async def _poll(self, mgr):
        s, info, playing = self._pick(mgr)
        self.session = s
        if s is None:
            return self._publish(None)
        try:
            pr = await self._to(s.try_get_media_properties_async())
        except Exception:
            pr = None
        app_id = (s.source_app_user_model_id or "").lower()
        app = self._app(app_id)
        title = (pr.title if pr else "") or ""
        artist = (pr.artist if pr else "") or ""
        album = (pr.album_title if pr else "") or ""
        if not title:
            title, artist = app, ""
        if not title:
            return self._publish(None)
        pos = dur = 0
        rate = 1.0
        try:
            tl = s.get_timeline_properties()
            t0 = tl.start_time.total_seconds()
            self.start_ms = int(t0 * 1000)
            dur = max(0.0, tl.end_time.total_seconds() - t0)
            pos = tl.position.total_seconds() - t0
            rate = float(info.playback_rate or 1.0)
            if playing and tl.last_updated_time:
                age = time.time() - tl.last_updated_time.timestamp()
                if 0 < age < 12 * 3600:                 # apps report the position rarely: work out the time in between
                    pos += age * rate
        except Exception:
            pass
        if dur > 48 * 3600:                             # live stream: meaningless length
            dur = 0.0
        pos = max(0.0, min(pos, dur) if dur else pos)
        c = info.controls
        sh, rp = info.is_shuffle_active, info.auto_repeat_mode
        key = (app_id, title, artist)
        if key != self.key:
            self.key, self.polls, self.art_id = key, 0, ""
        # the cover can arrive after the title: check a few times in the first seconds, then now and then
        if pr and (self.polls < 5 or self.polls % 15 == 0):
            try:
                await self._art(pr.thumbnail)
            except Exception:
                pass
        self.polls += 1
        self._publish({"t": title[:200], "a": artist[:200], "app": app, "st": int(playing), "pos": int(pos * 1000),
                       "dur": int(dur * 1000), "rate": round(rate, 3), "sk": int(bool(c.is_playback_position_enabled and dur)),
                       "nx": int(bool(c.is_next_enabled)), "pv": int(bool(c.is_previous_enabled)), "art": self.art_id,
                       "al": album[:200], "id": "%08x" % zlib.crc32(app_id.encode()), "src": self.sources,
                       "sh": int(bool(sh)) if c.is_shuffle_enabled else None,
                       "rp": int(rp or 0) if c.is_repeat_enabled else None, "rs": int(bool(c.is_playback_rate_enabled))})

    async def _art(self, ref):
        if ref is None:
            return
        S = self.streams
        st = await self._to(ref.open_read_async())
        try:
            n = int(st.size)
            if not 0 < n <= 6 << 20:
                return
            buf = await self._to(st.read_async(S.Buffer(n), n, S.InputStreamOptions.READ_AHEAD))
        finally:
            try:
                st.close()
            except Exception:
                pass
        try:
            data = bytes(memoryview(buf))[:buf.length]
        except TypeError:                               # older winrt versions
            data = bytearray(buf.length)
            S.DataReader.from_buffer(buf).read_bytes(data)
            data = bytes(data)
        typ = _img_type(data)
        if not typ:
            return
        aid = "%08x%x" % (zlib.crc32(data), len(data))
        if aid not in self.art:
            while len(self.art) >= 4:
                self.art.pop(next(iter(self.art)))
            self.art[aid] = (typ, data)
        self.art_id = aid

    def _publish(self, st):
        now = time.monotonic()
        old = self.sent
        same = (st is None) == (old is None)
        if same and st is not None:
            same = all(st[k] == old[k] for k in st if k != "pos")
            if same:
                exp = old["pos"] + ((now - self.sent_at) * 1000 * old["rate"] if old["st"] else 0)
                if old["dur"]:
                    exp = min(exp, old["dur"])
                same = abs(exp - st["pos"]) < 1200 and now >= self.fast_until
        self.state, self.state_at = st, now
        if same:
            return
        self.sent, self.sent_at = st, now
        m = self.message()
        for c in list(CONNS):
            c.send(m)

    def message(self):
        st = self.state
        if st and st["st"]:                             # current position for a newly connected phone
            p = st["pos"] + int((time.monotonic() - self.state_at) * 1000 * st["rate"])
            st = dict(st, pos=min(p, st["dur"]) if st["dur"] else p)
        return ("M," + json.dumps(st, separators=(",", ":"), ensure_ascii=False)).encode()

    def command(self, txt):
        if self.loop is not None and self.q is not None:
            self.loop.call_soon_threadsafe(self.q.put_nowait, txt)

    async def _command(self, txt):
        s = self.session
        op, _, arg = txt.partition(",")
        if op == "src":
            self.pin = arg
            return
        if s is None:
            if op in ("play", "next", "prev"):
                INJ.key("", op)
            return
        done = True
        if op == "play":
            done = await self._to(s.try_toggle_play_pause_async())
        elif op == "next":
            done = await self._to(s.try_skip_next_async())
        elif op == "prev":
            done = await self._to(s.try_skip_previous_async())
        elif op == "seek":
            ms = _clamp(int(arg), 0, 48 * 3600 * 1000)
            await self._to(s.try_change_playback_position_async((ms + self.start_ms) * 10000))   # 100 ns units
        elif op == "shuffle":
            await self._to(s.try_change_shuffle_active_async(arg == "1"))
        elif op == "repeat":
            m = self.media.MediaPlaybackAutoRepeatMode
            await self._to(s.try_change_auto_repeat_mode_async((m.NONE, m.TRACK, m.LIST)[_clamp(int(arg), 0, 2)]))
        elif op == "rate":
            await self._to(s.try_change_playback_rate_async(_clamp(float(arg), 0.25, 4.0)))
        if not done and op in ("play", "next", "prev"):
            INJ.key("", op)                             # if the app didn't accept it, try the media key


MEDIA = Media()


# --- master volume: level of the default output (Core Audio, no extra package)
if IS_WIN:
    class _GUID(ctypes.Structure):
        _fields_ = (("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8))

        def __init__(self, s):
            super().__init__()
            ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p("{%s}" % s), ctypes.byref(self))

    class _PKEY(ctypes.Structure):
        _fields_ = (("fmtid", _GUID), ("pid", wt.DWORD))

    class _PROPVARIANT(ctypes.Structure):
        _fields_ = (("vt", wt.WORD), ("r1", wt.WORD), ("r2", wt.WORD), ("r3", wt.WORD), ("p", ctypes.c_void_p), ("p2", ctypes.c_void_p))

    def _com(ptr, idx, *args):
        """Call method number idx of a COM object; args: (type, value) pairs."""
        vt = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *[a[0] for a in args])(vt[idx])
        hr = fn(ptr, *[a[1] for a in args])
        if hr < 0:
            raise OSError("COM %d: 0x%08X" % (idx, hr & 0xFFFFFFFF))

    def _release(ptr):
        if ptr:
            vt = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
            ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vt[2])(ptr)

    def vol_thread_init():
        ctypes.windll.ole32.CoInitializeEx(None, 0)

    def vol_access(level=None, mute=None):
        """(percent, muted, device name); applies level/mute first if given."""
        P = ctypes.c_void_p
        PP = ctypes.POINTER(P)
        ole = ctypes.windll.ole32
        en, dev, ep, st = P(), P(), P(), P()
        try:
            hr = ole.CoCreateInstance(ctypes.byref(_GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 23,
                                      ctypes.byref(_GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(en))
            if hr < 0:
                raise OSError("MMDeviceEnumerator 0x%08X" % (hr & 0xFFFFFFFF))
            _com(en, 4, (ctypes.c_int, 0), (ctypes.c_int, 1), (PP, ctypes.byref(dev)))      # eRender, eMultimedia
            _com(dev, 3, (P, ctypes.addressof(VOL_IID)), (wt.DWORD, 23), (P, None), (PP, ctypes.byref(ep)))
            if level is not None:
                _com(ep, 7, (ctypes.c_float, level / 100.0), (P, None))
            if mute is not None:
                _com(ep, 14, (wt.BOOL, int(mute)), (P, None))
            v, m = ctypes.c_float(), wt.BOOL()
            _com(ep, 9, (ctypes.POINTER(ctypes.c_float), ctypes.byref(v)))
            _com(ep, 15, (ctypes.POINTER(wt.BOOL), ctypes.byref(m)))
            name = ""
            try:
                _com(dev, 4, (wt.DWORD, 0), (PP, ctypes.byref(st)))
                key = _PKEY(_GUID("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)              # FriendlyName
                pv = _PROPVARIANT()
                _com(st, 5, (P, ctypes.addressof(key)), (P, ctypes.addressof(pv)))
                if pv.vt == 31 and pv.p:
                    name = ctypes.wstring_at(pv.p)
                ole.PropVariantClear(ctypes.byref(pv))
            except OSError:
                pass
            return int(round(v.value * 100)), bool(m.value), name
        finally:
            for x in (st, ep, dev, en):
                _release(x)

    VOL_IID = _GUID("5CDF2C82-841E-4546-9722-0CF74078229A")
else:
    _fake_vol = [40, False]

    def vol_thread_init():
        pass

    def vol_access(level=None, mute=None):
        if level is not None:
            _fake_vol[0] = level
        if mute is not None:
            _fake_vol[1] = mute
        if level is not None or mute is not None:
            print("[vol]", *_fake_vol, flush=True)
        return _fake_vol[0], _fake_vol[1], "Samsung TV (NVIDIA High Definition Audio)"


class Volume:
    def __init__(self):
        self.q, self.state, self.err, self.started = queue.Queue(), None, "", False

    def start(self):
        if not self.started:
            self.started = True
            threading.Thread(target=self._run, daemon=True).start()

    def command(self, txt):
        self.q.put(txt)

    def _run(self):
        vol_thread_init()
        while True:
            cmds = []
            try:
                cmds.append(self.q.get(timeout=1.0))
                while True:
                    cmds.append(self.q.get_nowait())
            except queue.Empty:
                pass
            if not cmds and not CONNS:
                continue
            level = mute = None
            for c in cmds:                              # while dragging, only the latest queued value matters
                if c in ("m0", "m1"):
                    mute = c == "m1"
                elif c.isdigit():
                    level = _clamp(int(c), 0, 100)
            try:
                v, m, name = vol_access(level, mute)
                st = {"v": v, "m": int(m), "d": name[:80]}
            except Exception as e:
                st = None
                if str(e) != self.err:
                    self.err = str(e)
                    log(T_("! Ses düzeyi okunamadı:"), e)
            if st != self.state or cmds:
                self.state = st
                for c in list(CONNS):
                    c.send(self.message())

    def message(self):
        return ("A," + json.dumps(self.state, separators=(",", ":"), ensure_ascii=False)).encode()


VOLUME = Volume()


def media_status():
    if MEDIA.ok:
        return True, L("hazır")
    return False, L({"pkg": "paketler kurulu değil", "err": "Windows bilgi vermedi"}.get(MEDIA.why, "—"))
# --------------------------------------------------------------------------
# QR code (no extra package; byte mode, level M, versions 1-6)
# --------------------------------------------------------------------------
_ECC_M = [0, 10, 16, 26, 18, 24, 16]      # error correction codewords per block
_BLK_M = [0, 1, 1, 1, 2, 2, 4]            # number of blocks


def _gf_mul(x, y):
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(deg):
    res = [0] * (deg - 1) + [1]
    root = 1
    for _ in range(deg):
        for j in range(deg):
            res[j] = _gf_mul(res[j], root)
            if j + 1 < deg:
                res[j] ^= res[j + 1]
        root = _gf_mul(root, 0x02)
    return res


def _rs_remainder(data, div):
    res = [0] * len(div)
    for b in data:
        f = b ^ res.pop(0)
        res.append(0)
        for i, c in enumerate(div):
            res[i] ^= _gf_mul(c, f)
    return res


def _raw_modules(ver):
    r = (16 * ver + 128) * ver + 64
    if ver >= 2:
        n = ver // 7 + 2
        r -= (25 * n - 10) * n - 55
    return r


def qr_matrix(text):
    data = text.encode("utf-8")
    for ver in range(1, 7):
        cap = _raw_modules(ver) // 8 - _ECC_M[ver] * _BLK_M[ver]
        if 4 + 8 + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("metin QR icin cok uzun")
    # --- data bits
    bits = [0, 1, 0, 0] + [(len(data) >> i) & 1 for i in range(7, -1, -1)]
    for b in data:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, cap * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    cw = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(cw) < cap:
        cw.append(pad)
        pad ^= 0xEC ^ 0x11
    # --- error correction + interleaving blocks
    nblk, ecl = _BLK_M[ver], _ECC_M[ver]
    raw = _raw_modules(ver) // 8
    nshort, shortlen = nblk - raw % nblk, raw // nblk
    div = _rs_divisor(ecl)
    blocks, k = [], 0
    for i in range(nblk):
        dat = cw[k:k + shortlen - ecl + (0 if i < nshort else 1)]
        k += len(dat)
        ecc = _rs_remainder(dat, div)
        if i < nshort:
            dat = dat + [0]
        blocks.append(dat + ecc)
    final = [blk[i] for i in range(len(blocks[0])) for j, blk in enumerate(blocks)
             if i != shortlen - ecl or j >= nshort]
    # --- matrix
    size = ver * 4 + 17
    mod = [[False] * size for _ in range(size)]
    fun = [[False] * size for _ in range(size)]

    def setf(x, y, dark):
        mod[y][x] = dark
        fun[y][x] = True

    for i in range(size):
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    if ver >= 2:
        a = size - 7
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                setf(a + dx, a + dy, max(abs(dx), abs(dy)) != 1)

    def format_bits(mask):
        d = (0 << 3) | mask                       # level M = 00
        rem = d
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        fb = ((d << 10) | rem) ^ 0x5412
        g = lambda i: (fb >> i) & 1 == 1
        for i in range(6):
            setf(8, i, g(i))
        setf(8, 7, g(6))
        setf(8, 8, g(7))
        setf(7, 8, g(8))
        for i in range(9, 15):
            setf(14 - i, 8, g(i))
        for i in range(8):
            setf(size - 1 - i, 8, g(i))
        for i in range(8, 15):
            setf(8, size - 15 + i, g(i))
        setf(8, size - 8, True)

    format_bits(0)
    i, right = 0, size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                y = size - 1 - vert if ((right + 1) & 2) == 0 else vert
                if not fun[y][x] and i < len(final) * 8:
                    mod[y][x] = (final[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
        right -= 2

    masks = [
        lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0,
        lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
        lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
        lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
    ]

    def apply(m):
        f = masks[m]
        for y in range(size):
            for x in range(size):
                if not fun[y][x] and f(x, y):
                    mod[y][x] = not mod[y][x]

    def penalty():
        p = 0
        lines = ["".join("1" if v else "0" for v in row) for row in mod]
        lines += ["".join("1" if mod[y][x] else "0" for y in range(size)) for x in range(size)]
        for ln in lines:
            run, prev = 0, None
            for ch in ln:
                run = run + 1 if ch == prev else 1
                prev = ch
                if run == 5:
                    p += 3
                elif run > 5:
                    p += 1
            p += 40 * (ln.count("10111010000") + ln.count("00001011101"))
        for y in range(size - 1):
            for x in range(size - 1):
                if mod[y][x] == mod[y][x + 1] == mod[y + 1][x] == mod[y + 1][x + 1]:
                    p += 3
        dark = sum(map(sum, mod))
        p += 10 * (abs(dark * 20 - size * size * 10) // (size * size))
        return p

    best, best_p = 0, None
    for m in range(8):
        apply(m)
        format_bits(m)
        pm = penalty()
        if best_p is None or pm < best_p:
            best, best_p = m, pm
        apply(m)                                  # undo
    apply(best)
    format_bits(best)
    return mod


def qr_text(text, border=2):
    """Draw the QR in the console with half-block characters (white on black)."""
    m = qr_matrix(text)
    n = len(m) + 2 * border
    light = lambda x, y: not (border <= x < n - border and border <= y < n - border
                              and m[y - border][x - border])
    out = []
    for y in range(0, n + (n % 2), 2):
        row = ""
        for x in range(n):
            top = light(x, y)
            bot = light(x, y + 1) if y + 1 < n else True
            row += "█" if top and bot else "▀" if top else "▄" if bot else " "
        out.append("  \x1b[97;40m" + row + "\x1b[0m")
    return "\n".join(out)


# --------------------------------------------------------------------------
# Startup: desktop window (default) or console (--console)
# --------------------------------------------------------------------------
def start_server():
    MEDIA.start()
    VOLUME.start()
    try:
        srv = Server(("0.0.0.0", PORT), Handler)
    except OSError as e:
        return None, str(e)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, None


def screen_status():
    if cv2 is None:
        return False, L("paketler kurulu değil")
    if not IS_WIN:
        return True, L("hazır")
    return True, L("hazır") if dxcam is not None else L("hazır (yavaş yakalama)")


# --- start with Windows (registry, this user only)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_cmd():
    if FROZEN:
        return '"%s" --min' % sys.executable
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return '"%s" "%s" --min' % (pyw if os.path.exists(pyw) else sys.executable, os.path.abspath(__file__))


def autostart_get():
    if not IS_WIN:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "PC Remote")
            return True
    except OSError:
        return False


def autostart_set(on):
    if not IS_WIN:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "PC Remote", 0, winreg.REG_SZ, autostart_cmd())
        else:
            try:
                winreg.DeleteValue(k, "PC Remote")
            except OSError:
                pass


def _dwm_titlebar(root, bg_hex, fg_hex):
    """Windows 10/11: paint the title bar in the window color (no white bar)."""
    if not IS_WIN:
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        dwm = ctypes.windll.dwmapi
        one = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(one), 4)            # dark mode (Win10 20H1+)
        cref = lambda h: ctypes.c_int(int(h[5:7], 16) << 16 | int(h[3:5], 16) << 8 | int(h[1:3], 16))
        for attr, col in ((35, bg_hex), (34, bg_hex), (36, fg_hex)):         # caption, border, text color (Win11)
            c = cref(col)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(c), 4)
    except Exception:
        pass


def _make_tray(cmd):
    """System tray icon. None without pystray (then the close button quits the program)."""
    try:
        import io
        import pystray
        from PIL import Image
    except Exception:
        return None
    try:
        img = Image.open(io.BytesIO(ICON_PNG))
        menu = pystray.Menu(
            pystray.MenuItem(lambda item: L("Aç"), lambda: cmd("show"), default=True),
            pystray.MenuItem(lambda item: L("Linki kopyala"), lambda: cmd("copy")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda item: L("Çıkış"), lambda: cmd("quit")))
        icon = pystray.Icon("PC Remote", img, "PC Remote", menu)
        icon.run_detached()
        return icon
    except Exception:
        return None


def run_gui():
    import tkinter as tk
    import tkinter.font
    from tkinter import messagebox

    # Same colors as the phone UI (:root in PAGE)
    BG, CARD, KEY_BG, KEY_ON, LINE = "#171a18", "#1f2321", "#292e2b", "#3b423d", "#2b302d"
    TX, MUTE, FAINT = "#e8e6df", "#a9ada1", "#8a8f83"
    SAGE, SAGE_DIM, INK, ROSE = "#a9c9a4", "#2f3b2e", "#171a18", "#dba29e"
    root = tk.Tk()
    root.withdraw()
    root.title("PC Remote")
    root.configure(bg=BG)
    root.resizable(False, True)
    sc = max(1.0, root.winfo_fpixels("1i") / 96.0)
    px = lambda v: int(round(v * sc))
    fams = set(root.tk.call("font", "families"))
    SANS = next((f for f in ("Segoe UI Variable Text", "Segoe UI", "DejaVu Sans") if f in fams), "TkDefaultFont")
    DISP = next((f for f in ("Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI", "DejaVu Sans") if f in fams), SANS)
    try:
        icon = tk.PhotoImage(data=base64.b64encode(ICON_PNG).decode())
        root.iconphoto(True, icon)
    except tk.TclError:
        icon = None

    srv, err = start_server()
    if srv is None:
        messagebox.showerror("PC Remote", (L("Port %d açılamadı.") % PORT) + "\n\n(%s)" % err)
        root.destroy()
        return
    ips = lan_ips()
    url = f"http://{ips[0]}:{PORT}/?k={KEY}"
    ui = {}                      # UI parts that are rebuilt when the language changes
    history = []                 # event log (kept across rebuilds)
    installing = [False]
    auto = tk.BooleanVar(value=autostart_get())
    dbg = tk.BooleanVar(value=DEBUG)

    def rrect(c, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return c.create_polygon(pts, smooth=True, **kw)

    def pill_button(parent, text, cmd, bg_parent, fill=KEY_BG, fg=TX, hover=KEY_ON, width_of=None):
        f = (SANS, 10)
        meas = tk.font.Font(root, font=f)
        w = px(14) * 2 + max(meas.measure(t) for t in ([text] + (width_of or [])))
        h = px(32)
        c = tk.Canvas(parent, width=w, height=h, bg=bg_parent, highlightthickness=0, cursor="hand2")
        shape = rrect(c, 1, 1, w - 1, h - 1, px(10), fill=fill, outline="")
        label = c.create_text(w // 2, h // 2, text=text, fill=fg, font=f)
        c.bind("<Enter>", lambda e: c.itemconfig(shape, fill=hover))
        c.bind("<Leave>", lambda e: c.itemconfig(shape, fill=fill))
        c.bind("<Button-1>", lambda e: cmd())
        c.set_text = lambda t: c.itemconfig(label, text=t)
        return c

    def switch(parent, var, cmd, bg_parent=BG):
        w, h = px(36), px(20)
        c = tk.Canvas(parent, width=w, height=h, bg=bg_parent, highlightthickness=0, cursor="hand2")

        def draw():
            c.delete("all")
            on = var.get()
            rrect(c, 1, 1, w - 1, h - 1, h // 2, fill=SAGE if on else KEY_ON, outline="")
            r = h // 2 - px(3)
            cx = w - h // 2 - 1 if on else h // 2 + 1
            c.create_oval(cx - r, h // 2 - r, cx + r, h // 2 + r, fill=INK if on else MUTE, outline="")

        def flip(e=None):
            var.set(not var.get())
            draw()
            cmd()
        c.bind("<Button-1>", flip)
        draw()
        return c

    def mix(a, b, t):
        ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
        cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
        return "#%02x%02x%02x" % tuple(int(x + (y - x) * t) for x, y in zip(ca, cb))

    def copy():
        root.clipboard_clear()
        root.clipboard_append(url)
        if "cbtn" in ui:
            ui["cbtn"].set_text(L("Kopyalandı"))
            root.after(1400, lambda: ui["cbtn"].winfo_exists() and ui["cbtn"].set_text(L("Kopyala")))

    def add_log(*parts):
        if len(parts) == 1 and isinstance(parts[0], tuple):
            parts = parts[0]
        item = (time.strftime("%H:%M  "), parts)
        history.append(item)
        del history[:-200]
        box = ui.get("log")
        if box is not None and box.winfo_exists():
            box.config(state="normal")
            box.insert("end", item[0], "t", render(parts).strip() + "\n")
            box.see("end")
            box.config(state="disabled")

    def set_auto():
        try:
            autostart_set(auto.get())
            add_log(T_("Windows açılınca başlatma açık.") if auto.get() else T_("Windows açılınca başlatma kapalı."))
        except OSError as e:
            add_log(T_("Başlangıç ayarı yapılamadı: %s", e))

    def set_dbg():
        global DEBUG
        DEBUG = dbg.get()

    def install_libs():
        installing[0] = True
        for r, _ in ui["rows"].values():
            if getattr(r, "btn", None):
                r.btn.pack_forget()

        def job():
            rc = subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade", "dxcam", "opencv-python",
                                  "pystray", "pillow"], creationflags=0x08000000 if IS_WIN else 0)
            flags = 0x08000000 if IS_WIN else 0
            subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade"] + MEDIA_PKGS, creationflags=flags)
            importlib.invalidate_caches()
            load_screen_libs()
            MEDIA.start()
            installing[0] = False
            log(T_("Paket kurulumu tamamlandı.") if rc == 0 else T_("Paket kurulumu başarısız oldu (kod %d).", rc))
        threading.Thread(target=job, daemon=True).start()

    def set_lang(lang):
        global LANG
        if lang == LANG:
            return
        LANG = lang
        SETTINGS["lang"] = lang
        _save_settings(SETTINGS)
        build()
        if tray:
            try:
                tray.update_menu()
            except Exception:
                pass

    def build():
        if "wrap" in ui:
            ui["wrap"].destroy()
        ui.clear()
        wrap = tk.Frame(root, bg=BG, padx=px(14), pady=px(18))
        wrap.pack(fill="both", expand=True)
        ui["wrap"] = wrap

        W, pad = px(436), px(18)

        # --- top: logo, name, connection status
        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x", padx=(pad - px(4), 0))
        if icon is not None:
            small = icon.subsample(5 if sc < 1.4 else 4)
            tk.Label(head, image=small, bg=BG).pack(side="left")
            head.small = small
        tk.Label(head, text="PC Remote", bg=BG, fg=TX, font=(DISP, 16, "bold")).pack(side="left", padx=(px(10), 0))
        f10 = tk.font.Font(root, font=(SANS, 10, "bold"))
        sw_, sh_ = px(40) + max(f10.measure(L("Bağlı değil")), f10.measure(L("Bağlı"))), px(30)
        st = tk.Canvas(head, width=sw_, height=sh_, bg=BG, highlightthickness=0)
        st.pack(side="right")
        dr = px(4)
        ui["st"] = (st, rrect(st, 1, 1, sw_ - 1, sh_ - 1, px(10), fill=CARD, outline=""),
                    st.create_oval(px(14) - dr, sh_ // 2 - dr, px(14) + dr, sh_ // 2 + dr, fill=FAINT, outline=""),
                    st.create_text(px(26), sh_ // 2, text=L("Bağlı değil"), anchor="w", fill=MUTE, font=(SANS, 10)))
        ui["st_on"] = None

        # --- connect card: QR on the left, steps on the right, link below
        m = qr_matrix(url)
        n = len(m)
        cell = max(4, px(186) // n)
        qside, edge = cell * n, px(12)
        tile = qside + 2 * edge
        ch = pad + tile + px(14) + px(34) + px(12)
        qc = tk.Canvas(wrap, width=W, height=ch, bg=BG, highlightthickness=0)
        qc.pack(pady=(px(18), px(10)))
        rrect(qc, 0, 0, W, ch, px(18), fill=CARD, outline="")
        rrect(qc, pad, pad, pad + tile, pad + tile, px(12), fill=TX, outline="")
        for y in range(n):
            for x in range(n):
                if m[y][x]:
                    x0, y0 = pad + edge + x * cell, pad + edge + y * cell
                    qc.create_rectangle(x0, y0, x0 + cell, y0 + cell, fill=INK, width=0)
        sx, sw = pad + tile + px(22), W - tile - 2 * pad - px(22) - px(22)
        items, y = [], 0
        for i, step in enumerate((L("iPhone kamerasıyla okut"), L("Linki Safari'de aç"), L("Paylaş → Add to Home Screen"))):
            items.append(qc.create_text(sx, y, text=str(i + 1), anchor="nw", fill=SAGE, font=(DISP, 11, "bold")))
            t = qc.create_text(sx + px(22), y, text=step, anchor="nw", fill=TX, font=(SANS, 11), width=sw)
            items.append(t)
            y = qc.bbox(t)[3] + px(16)
        for it in items:                                  # center the steps vertically against the QR
            qc.move(it, 0, pad + (tile - (y - px(16))) // 2)
        ly = pad + tile + px(14) + px(17)
        qc.create_text(pad, ly, text=url.replace("http://", ""), anchor="w", fill=MUTE, font=(SANS, 10))
        ui["cbtn"] = pill_button(qc, L("Kopyala"), copy, CARD, width_of=[L("Kopyalandı")])
        qc.create_window(W - px(12), ly, window=ui["cbtn"], anchor="e")

        # --- status
        rows = {}
        stf = tk.Frame(wrap, bg=BG)
        stf.pack(fill="x", padx=pad, pady=(px(6), 0))
        for key, title in (("dev", L("Telefon")), ("scr", L("Ekran")), ("tch", L("Dokunmatik")), ("med", L("Oynatıcı"))):
            r = tk.Frame(stf, bg=BG)
            r.pack(fill="x", pady=px(4))
            tk.Label(r, text=title, bg=BG, fg=MUTE, font=(SANS, 10)).pack(side="left")
            v = tk.Label(r, text="", bg=BG, fg=TX, font=(SANS, 10))
            v.pack(side="right")
            rows[key] = (r, v)
        ui["rows"] = rows
        if (not screen_status()[0] or MEDIA.why == "pkg") and not FROZEN and IS_WIN and not installing[0]:
            row = rows["scr"][0] if not screen_status()[0] else rows["med"][0]
            row.btn = pill_button(row, L("Kur"), install_libs, BG, fill=SAGE, fg=INK, hover="#bfd8ba")
            row.btn.pack(side="right", padx=(0, px(10)))
        tk.Frame(wrap, bg=LINE, height=1).pack(fill="x", padx=pad, pady=px(12))

        # --- events
        lh = tk.Frame(wrap, bg=BG)
        lh.pack(fill="x", padx=pad, pady=(0, px(4)))
        tk.Label(lh, text=L("Olaylar"), bg=BG, fg=MUTE, font=(SANS, 10)).pack(side="left")
        switch(lh, dbg, set_dbg).pack(side="right")
        tk.Label(lh, text=L("ayrıntılı"), bg=BG, fg=FAINT, font=(SANS, 9)).pack(side="right", padx=(0, px(8)))
        box = tk.Text(wrap, height=5, width=20, bg=BG, fg=MUTE, font=(SANS, 9), bd=0, highlightthickness=0,
                      wrap="word", padx=0, pady=px(2), spacing1=px(2), cursor="arrow")
        box.pack(fill="both", expand=True, padx=pad)
        box.tag_config("t", foreground=FAINT)
        for tm, p in history:
            box.insert("end", tm, "t", render(p).strip() + "\n")
        box.see("end")
        box.config(state="disabled")
        ui["log"] = box
        tk.Frame(wrap, bg=LINE, height=1).pack(fill="x", padx=pad, pady=(px(8), px(14)))

        # --- bottom: autostart, language, quit
        foot = tk.Frame(wrap, bg=BG)
        foot.pack(fill="x", padx=(pad, 0))
        if IS_WIN:
            switch(foot, auto, set_auto).pack(side="left")
            tk.Label(foot, text=L("Windows açılınca başlat"), bg=BG, fg=TX, font=(SANS, 10)).pack(side="left", padx=(px(9), 0))
        pill_button(foot, L("Çıkış"), quit_app, BG).pack(side="right")
        lg = tk.Frame(foot, bg=BG)
        lg.pack(side="right", padx=(0, px(12)))
        for code in ("en", "tr"):
            lab = tk.Label(lg, text=code.upper(), bg=BG, font=(SANS, 9, "bold" if LANG == code else "normal"),
                           fg=SAGE if LANG == code else FAINT, cursor="hand2", padx=px(3))
            lab.pack(side="right")
            lab.bind("<Button-1>", lambda e, c=code: set_lang(c))
        if tray:
            tk.Label(wrap, text=L("Çarpıya basınca saat yanındaki tepside çalışmaya devam eder."), bg=BG, fg=FAINT,
                     font=(SANS, 9)).pack(anchor="w", padx=pad, pady=(px(12), 0))
        refresh()

    def breathe():
        st = ui.get("st")
        if st and ui.get("st_on") and st[0].winfo_exists():
            t = (1 - math.cos(time.time() * 2 * math.pi / 3.2)) / 2      # soft 3.2 s wave
            st[0].itemconfig(st[1], fill=mix(SAGE_DIM, "#3a4a39", t))
            st[0].itemconfig(st[2], fill=mix(SAGE, "#d8ead2", t))
        root.after(60, breathe)

    def refresh():
        peers = [p for p, k in CLIENTS.items() if k > 0]
        on = bool(peers)
        st = ui.get("st")
        if st and ui.get("st_on") != on:
            ui["st_on"] = on
            if on:
                st[0].itemconfig(st[3], text=L("Bağlı"), fill=SAGE, font=(SANS, 10, "bold"))
            else:
                st[0].itemconfig(st[1], fill=CARD)
                st[0].itemconfig(st[2], fill=FAINT)
                st[0].itemconfig(st[3], text=L("Bağlı değil"), fill=MUTE, font=(SANS, 10))
        rows = ui.get("rows")
        if rows:
            rows["dev"][1].config(text=", ".join(peers) if peers else "—", fg=SAGE if on else MUTE)
            ok, txt = screen_status()
            rows["scr"][1].config(text=L("kuruluyor…") if installing[0] else txt,
                                  fg=SAGE if ok else (MUTE if installing[0] else ROSE))
            t_ok = bool(TOUCH and TOUCH.ok)
            rows["tch"][1].config(text=L("hazır") if t_ok else L("fare gibi çalışır"), fg=SAGE if t_ok else MUTE)
            m_ok, m_txt = media_status()
            rows["med"][1].config(text=m_txt, fg=SAGE if m_ok else MUTE)
        if tray:
            try:
                tray.title = "PC Remote — " + (L("bağlı: ") + ", ".join(peers) if peers else L("bağlı değil"))
            except Exception:
                pass

    # --- tray
    tray_note = [False]

    def show():
        root.deiconify()
        root.state("normal")
        root.lift()
        root.focus_force()
        root.after(50, lambda: _dwm_titlebar(root, BG, TX))

    def quit_app():
        if tray:
            try:
                tray.stop()
            except Exception:
                pass
        root.destroy()
    tray = _make_tray(lambda c: UI_Q.put(c))

    def hide():
        if not tray:
            return quit_app()
        root.withdraw()
        if not tray_note[0]:
            tray_note[0] = True
            try:
                tray.notify(L("Arka planda çalışıyor. Kapatmak için tepsideki ikona sağ tıkla → Çıkış."), "PC Remote")
            except Exception:
                pass
    root.protocol("WM_DELETE_WINDOW", hide)

    def tick():
        while True:
            try:
                add_log(_log_q.get_nowait())
            except queue.Empty:
                break
        while True:
            try:
                c = UI_Q.get_nowait()
            except queue.Empty:
                break
            if c == "show":
                show()
            elif c == "copy":
                copy()
            elif c == "quit":
                return quit_app()
        refresh()
        root.after(250, tick)

    build()
    add_log(T_("Hazır. Telefonla QR'ı okut."))
    breathe()
    tick()
    root.update_idletasks()
    if not ("--min" in _ARGS and tray):          # started with Windows: go straight to the tray
        root.deiconify()
        root.after(30, lambda: _dwm_titlebar(root, BG, TX))
        if "--min" in _ARGS:
            root.iconify()
    root.mainloop()
    try:
        srv.shutdown()
    except Exception:
        pass


def _port_free():
    t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        t.bind(("0.0.0.0", PORT))
        return True
    except OSError:
        return False
    finally:
        t.close()


def handover():
    """If the program is already running: bring its window forward when it is the same version (False = we exit).
    Close it and take over when it is an older version (True)."""
    import urllib.request
    base = "http://127.0.0.1:%d/%%s?k=%s" % (PORT, KEY)
    try:
        ver = urllib.request.urlopen(base % "_hello", timeout=0.7).read().decode()
    except Exception:
        ver = None
    if ver == APP_VERSION:
        try:
            urllib.request.urlopen(base % "_show", timeout=0.7).read()
        except Exception:
            pass
        return False
    if _port_free():
        return True
    try:
        urllib.request.urlopen(base % "_quit", timeout=0.7).read()
    except Exception:
        pass
    for _ in range(15):
        if _port_free():
            return True
        time.sleep(0.2)
    if IS_WIN and FROZEN:    # very old version (doesn't know _quit): close other copies with the same name
        me = {os.getpid(), os.getppid()}
        try:
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq " + os.path.basename(sys.executable)],
                                 capture_output=True, text=True, creationflags=0x08000000).stdout
            for line in out.splitlines():
                parts = [x.strip('"') for x in line.split('","')]
                if len(parts) > 1 and parts[1].isdigit() and int(parts[1]) not in me:
                    subprocess.run(["taskkill", "/F", "/PID", parts[1]], capture_output=True, creationflags=0x08000000)
        except Exception:
            pass
        for _ in range(15):
            if _port_free():
                return True
            time.sleep(0.2)
    return True


def main_console():
    threading.Thread(target=_log_worker, daemon=True).start()
    console_tweaks()
    ensure_screen_deps()
    srv, err = start_server()
    if srv is None:
        print(f"Couldn't open port {PORT} ({err}). The program may already be running.")
        input("Press Enter to close...")
        return
    ips = lan_ips()
    url = f"http://{ips[0]}:{PORT}/?k={KEY}"
    print()
    try:
        print(qr_text(url))
    except Exception:
        pass
    print("  PC Remote is running")
    print("  Scan the QR code with your iPhone camera and tap the link, or open it by hand:\n")
    print(f"     {url}\n")
    if copy_to_clipboard(url):
        print("  (The link is also on the clipboard.)")
    print("  Screen: " + screen_status()[1])
    print("  Touch: " + (L("hazır") if TOUCH.ok else L("fare gibi çalışır")))
    print("  Close this window to quit.\n", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def main():
    global TOUCH
    if "--write-icon" in _ARGS:          # build_exe.bat: write the current logo as .ico
        with open(_ARGS[_ARGS.index("--write-icon") + 1], "wb") as f:
            f.write(ICON_ICO)
        return
    set_dpi_aware()
    use_console = "--console" in _ARGS
    if not use_console:
        try:
            use_console = importlib.util.find_spec("tkinter") is None
        except Exception:
            use_console = True
    if use_console:
        TOUCH = TouchInjector()
        return main_console()
    if not handover():
        return
    if IS_WIN and FROZEN:                # tell Explorer the icons changed (so the old logo doesn't stay cached)
        try:
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x1000, None, None)
        except Exception:
            pass
    load_screen_libs()
    TOUCH = TouchInjector()
    run_gui()


# --------------------------------------------------------------------------
#  Phone UI
# --------------------------------------------------------------------------
BAD_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>PC Remote</title></head>
<body style="margin:0;min-height:100vh;display:grid;place-content:center;gap:28px;text-align:center;background:#171a18;color:#a9ada1;
font:16px/1.5 ui-rounded,-apple-system,sans-serif;padding:32px;box-sizing:border-box">
<div><b style="color:#e8e6df;font-size:22px">Bu link eksik</b><br>PC Remote penceresindeki QR'ı telefonun kamerasıyla okut.</div>
<div><b style="color:#e8e6df;font-size:22px">This link is incomplete</b><br>Scan the QR code in the PC Remote window with your phone camera.</div>
</body></html>"""

PAGE = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="PC Remote">
<meta name="theme-color" content="#171a18">
<link rel="apple-touch-icon" sizes="180x180" href="/icon.png?v=1.6">
<link rel="icon" type="image/png" href="/icon.png?v=1.6">
<title>PC Remote</title>
<style>
/* ===== design system: same colors as the PC window (run_gui) =====
   color: background < surface < key < pressed; one accent (sage), one warning (rose)
   type: 12 / 14 / 16 / 22    radius: 12 / 16 / 26    base spacing: 4 */
:root{--bg:#171a18;--s1:#1f2321;--s2:#292e2b;--s3:#3b423d;
  --tx:#e8e6df;--tx2:#a9ada1;--tx3:#8a8f83;--ac:#a9c9a4;--acd:#2f3b2e;--ink:#171a18;--bad:#dba29e;
  --glass:rgba(31,35,33,.86);--track:rgba(232,230,223,.15);
  --r1:12px;--r2:16px;--r3:26px;
  --font:ui-rounded,"SF Pro Rounded",-apple-system,BlinkMacSystemFont,system-ui,sans-serif;
  --st:env(safe-area-inset-top);--sb:env(safe-area-inset-bottom);--sl:env(safe-area-inset-left);--sr:env(safe-area-inset-right)}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
*:not(input):not(textarea){-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
html,body{margin:0;height:100%;background:var(--bg);color:var(--tx);overflow:hidden;overscroll-behavior:none;font:500 14px/1.35 var(--font)}
[hidden]{display:none!important}
button{font:inherit;font-weight:600;color:inherit;border:0;background:none;padding:0;margin:0;touch-action:manipulation;cursor:pointer}
button *{pointer-events:none}                 /* keep the touch on the button while its icon changes */
svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;display:block}
i[data-ic]{display:grid;place-items:center}

/* ---- layout ---- */
#app{position:fixed;inset:0;gap:10px;padding:calc(var(--st) + 6px) calc(var(--sr) + 10px) calc(var(--sb) + 8px) calc(var(--sl) + 10px)}
#app.port{display:flex;flex-direction:column}
#app.port>*{flex:none}
/* portrait: everything sits a bit lower so the top bar is closer to the thumb */
#app.port:not(.screen):not(.kbo){padding-top:calc(var(--st) + clamp(10px,5.6vh,46px));padding-bottom:calc(var(--sb) + 18px)}
#app.port.kbo{gap:8px;padding-bottom:8px}
#app.port>#pad,#app.port>#player{flex:1;min-height:0}
#app.land{display:grid;column-gap:14px;row-gap:8px;grid-template-columns:minmax(290px,44%) minmax(0,1fr);
  grid-template-rows:auto minmax(0,2.1fr) minmax(0,1.1fr) minmax(0,1.3fr);grid-template-areas:"top top" "keys pad" "deck pad" "btns pad"}
#app.land.typing:not(.screen){grid-template-rows:auto minmax(0,1fr);grid-template-areas:"tbar tbar" "keys pad"}
#app.land.typing:not(.screen)>#top,#app.typing:not(.screen)>#deck,#app.land.typing:not(.screen)>#btns{display:none}
#top{grid-area:top}#keys{grid-area:keys}#pad{grid-area:pad}#deck{grid-area:deck}#btns{grid-area:btns}
#app:not(.screen)>#vbox,#player,#ltb,#skeys{display:none}
#app.player>#keys,#app.player>#pad,#app.player>#deck,#app.player>#btns,#app.player>#tbar{display:none}
#app.player>#player{display:flex}
#app.player.land{grid-template-columns:minmax(0,1fr);grid-template-rows:auto minmax(0,1fr);grid-template-areas:"top" "player"}
#app.screen{display:block;padding:0;background:#000}
#app.screen>#top,#app.screen>#keys,#app.screen>#pad,#app.screen>#deck,#app.screen>#btns{display:none}
#app.screen>#ltb{display:grid}
#app.screen.kbo>#ltb{display:none}
#app.screen.kbo>#skeys{display:grid}
/* tab change: short, never delays a touch */
@keyframes in{from{opacity:.25;transform:translateY(6px)}}
#app.sw>#keys,#app.sw>#pad,#app.sw>#deck,#app.sw>#btns,#app.sw>#player{animation:in .18s ease-out}

/* ---- shared parts: instant on press, soft on release ---- */
.k,.mb,.ib,.pb,.pk,.tile,.pbtn,.chip,#acb{transition:background-color .2s,color .2s,transform .2s}
.k.on,.mb.on,.pb.on,.pk.on,.tile.on,.ib:active,.pbtn:active,.chip:active,#acb:active{transition-duration:0s;transform:scale(.95)}
.k,.mb,.pk,.tile{background:var(--s2);color:var(--tx);display:grid;place-items:center}
.k.on,.mb.on,.pk.on,.tile.on,.ib:active{background:var(--s3)}
.ib{width:44px;height:44px;border-radius:var(--r2);display:grid;place-items:center;color:var(--tx2)}
.kbb.on,.ib.on,.k.act,#skb.on{background:var(--ac)!important;color:var(--ink)!important}
.seg{position:relative;display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);background:var(--s1);border-radius:var(--r2);padding:4px}
.seg button{height:36px;border-radius:var(--r1);font-size:14px;color:var(--tx2);padding:0 10px;white-space:nowrap;transition:color .2s,background-color .2s;position:relative}
.seg button.sel{color:var(--ac);background:var(--acd)}

/* ---- top bar ---- */
#top{display:grid;grid-template-columns:52px minmax(0,1fr) 44px;align-items:center;gap:6px}
#pill{display:flex;align-items:center;gap:7px;font-size:12px;color:var(--tx3);font-variant-numeric:tabular-nums;white-space:nowrap}
#dot{width:8px;height:8px;border-radius:50%;background:var(--bad);animation:br 1.6s ease-in-out infinite;flex:none}
#dot.on{background:var(--ac);animation:none}
@keyframes br{50%{opacity:.3}}
#modeseg{justify-self:center;width:100%;max-width:330px}
#modeseg::before{content:'';position:absolute;top:4px;bottom:4px;left:4px;width:calc((100% - 8px)/3);border-radius:var(--r1);background:var(--acd);
  transform:translateX(calc(var(--i,0)*100%));transition:transform .2s cubic-bezier(.3,.8,.3,1)}
#modeseg button{padding:0}
#modeseg button.sel{background:none}
#gear{justify-self:end}

/* ---- touchpad ---- */
#keys{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:6px}
.k{height:44px;border-radius:var(--r1);font-size:14px}
#keys .w2{grid-column:span 2}
#deck{display:grid;grid-template-columns:1fr 1fr 1.3fr 1fr 1fr;gap:6px}
#deck .k{height:54px;border-radius:var(--r2)}
#deck svg{width:24px;height:24px}
#btns{display:grid;grid-template-columns:1fr 78px 1fr;gap:6px;height:68px}
.mb{border-radius:var(--r2);font-size:16px}
.kbb svg{width:26px;height:26px}
#app.land #keys .k,#app.land #deck .k,#app.land .mb,#app.land #btns{height:auto;min-height:0}
#app.land #keys{grid-auto-rows:minmax(0,1fr)}
#pad{position:relative;border-radius:var(--r3);background:radial-gradient(110% 80% at 50% 45%,#232825,var(--s1) 70%);touch-action:none;overflow:hidden;min-height:60px}
#hint{position:absolute;inset:0;display:grid;place-content:center;text-align:center;line-height:1.9;color:var(--tx3);padding:0 14px;pointer-events:none;transition:opacity .25s}
#hint b{color:var(--tx2);font-weight:600}
.lg{display:grid;grid-template-columns:auto auto;gap:0 14px;text-align:left}
.lg b{text-align:right}
#pad.used #hint,#app.typing #hint,#app.off #hint{opacity:0}
.dotf{position:absolute;left:-38px;top:-38px;width:76px;height:76px;border-radius:50%;pointer-events:none;opacity:0;
  background:radial-gradient(circle,rgba(169,201,164,.34),rgba(169,201,164,0) 68%);transition:opacity .2s}
.ring{position:absolute;left:-32px;top:-32px;width:64px;height:64px;pointer-events:none;z-index:3}
.ring::after{content:'';position:absolute;inset:0;border-radius:50%;border:2.5px solid var(--ac);opacity:0;transform:scale(.3)}
.ring.charge::after{animation:chg .36s ease-out .12s both}
.ring.armed::after{opacity:1;transform:scale(1);background:rgba(169,201,164,.2);transition:background .2s}
.ring.tap::after{animation:tap .38s ease-out both}
@keyframes chg{to{opacity:.85;transform:scale(1)}}
@keyframes tap{from{opacity:.9;transform:scale(.35)}to{opacity:0;transform:scale(1.25)}}

/* ---- offline: waits a moment so short drops don't flicker, goes away at once ---- */
#off{position:absolute;left:24px;right:24px;top:50%;transform:translateY(-50%);z-index:15;display:grid;justify-items:center;gap:6px;text-align:center;
  opacity:0;pointer-events:none}
#off b{font-size:16px;font-weight:600}
#off p{margin:0;max-width:290px;color:var(--tx2)}
#off i{width:44px;height:44px;margin-bottom:10px;border-radius:50%;border:2.5px solid var(--bad)}
#app.off #off i{animation:pul 1.8s ease-out infinite}
@keyframes pul{from{transform:scale(.35);opacity:1}to{transform:scale(1.2);opacity:0}}
#app.off #off{opacity:1;transition:opacity .3s .8s}
#app.off>#keys,#app.off>#pad,#app.off>#deck,#app.off>#btns,#app.off>#vbox,#app.off #pl,#app.off #pr{opacity:.07;transition:opacity .3s .8s}

/* ---- typing bar ---- */
#tbar{display:none;grid-area:tbar;align-items:center;gap:6px;min-width:0}
#app.typing>#tbar{display:flex}
#tw{position:relative;flex:1;min-width:0;height:44px;border-radius:var(--r1);background:var(--s2);overflow:hidden}
#txc{width:100%;height:100%;border:0;border-radius:0;background:none;color:var(--tx);caret-color:var(--ac);font:500 16px/1.25 var(--font);
  padding:0 12px 0 8px;margin:0;outline:none;-webkit-appearance:none;appearance:none}
#tw span{position:absolute;left:16px;right:8px;top:0;line-height:44px;color:var(--tx3);pointer-events:none;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#tph1.has,#app.corr #tph0,#app:not(.corr) #tph1,#app:not(.corr) #txc{display:none}
#acb{flex:none;height:44px;padding:0 14px;border-radius:var(--r1);background:var(--s2);color:var(--tx2);font-size:14px}
#app.corr #acb{background:var(--acd);color:var(--ac)}
#tbx{display:none}
#app.land.typing:not(.screen) #tbx{display:grid;background:var(--s2)}
#txt{position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;border:0;padding:0;font-size:16px;caret-color:transparent}
#hapl{position:fixed;left:-200px;top:0;opacity:0;pointer-events:none}

/* ---- player ---- */
#player{grid-area:player;min-height:0;min-width:0;position:relative;gap:16px;flex-direction:column}
#pbg{position:fixed;inset:-60px;z-index:-1;background-size:cover;background-position:center;filter:blur(60px) saturate(1.1);opacity:0;transition:opacity .6s;
  pointer-events:none;-webkit-transform:translateZ(0);-webkit-mask-image:linear-gradient(#000 25%,transparent 80%);mask-image:linear-gradient(#000 25%,transparent 80%)}
#app.player #pbg.on{opacity:.3}
#pl{flex:1;min-height:0;min-width:0;display:flex;flex-direction:column;gap:16px}
#pab{flex:1;min-height:0;min-width:0;display:grid;place-items:end center}
#part{display:block;object-fit:cover;border-radius:var(--r2);background:var(--s2)}
#pno{width:104px;height:104px;border-radius:50%;background:var(--s1);display:grid;place-items:center;color:var(--tx3)}
#pno svg{width:44px;height:44px;stroke-width:1.6}
#player.empty #pl{justify-content:center;text-align:center;align-items:center}
#player.empty #pab{flex:none}
#psrc{display:flex;gap:6px;justify-content:center;flex-wrap:wrap}
.chip{height:36px;padding:0 14px;border-radius:var(--r1);background:var(--glass);font-size:14px;color:var(--tx2);display:flex;align-items:center;gap:8px}
.chip::before{content:'';width:6px;height:6px;border-radius:50%;background:currentColor;opacity:.4}
.chip.run::before{background:var(--ac);opacity:1}
.chip.sel{background:var(--acd);color:var(--ac)}
#ptt{min-width:0;max-width:100%}
#pt{font-size:22px;font-weight:600;line-height:1.25;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
#pa{color:var(--tx2);margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#pr{display:flex;flex-direction:column;gap:14px;min-width:0}
.sl{position:relative;height:36px;touch-action:none}
.sl::before,.sl .fi{content:'';position:absolute;left:0;top:15px;height:6px;border-radius:6px;background:var(--track);transition:height .12s,top .12s}
.sl::before{right:0}
.sl .fi{background:var(--ac);width:0}
.sl.on::before,.sl.on .fi{height:10px;top:13px}
.sl .do{position:absolute;top:18px;left:0;width:18px;height:18px;margin:-9px 0 0 -9px;border-radius:50%;background:var(--tx);transition:transform .12s}
.sl.on .do{transform:scale(1.3)}
#pbub{position:absolute;bottom:40px;left:0;transform:translateX(-50%);padding:6px 12px;border-radius:var(--r1);background:var(--ac);color:var(--ink);font-size:16px;font-weight:600;
  opacity:0;transition:opacity .12s;pointer-events:none;font-variant-numeric:tabular-nums}
#pbar.on #pbub{opacity:1}
#ptm{display:grid;grid-template-columns:1fr auto 1fr;color:var(--tx2);font-variant-numeric:tabular-nums}
#ptm span:last-child{text-align:right}
#pend{color:var(--tx3)}
#pct{display:flex;align-items:center;justify-content:space-between}
.pb{flex:none;width:46px;height:56px;border-radius:var(--r2);display:grid;place-items:center;position:relative}
.pb svg{width:26px;height:26px}
.pb.sm{width:40px;color:var(--tx3)}.pb.sm svg{width:20px;height:20px}
.pb.on{background:var(--track)}
.pb.ac{color:var(--ac)}
.pb.ac::after{content:attr(data-n);position:absolute;bottom:3px;font-size:12px;line-height:1}
.pb[disabled]{opacity:.28;pointer-events:none}
.pb.j svg{width:36px;height:36px;stroke-width:1.6}.pb.j b{position:absolute;font-size:12px;font-weight:600;line-height:1;top:23px}
#pp{width:76px;height:76px;border-radius:50%;background:var(--ac);color:var(--ink)}
#pp svg{width:36px;height:36px}
#pp.on{background:#bfd8ba}
#pvl{display:grid;grid-template-columns:44px minmax(0,1fr) 42px;align-items:center;column-gap:8px}
#pvl .pb{width:44px;height:44px;place-items:center start}#pvl .pb.on{background:none;color:var(--ac)}#pvl .pb svg{width:24px;height:24px}
#pvn{text-align:right;color:var(--tx2);font-variant-numeric:tabular-nums}
#pvd{grid-column:2/4;font-size:12px;color:var(--tx3);margin-top:-6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#pvl.off{opacity:.3;pointer-events:none}
#pks{display:flex;gap:6px}
.pk{flex:1 1 auto;min-width:0;height:58px;border-radius:var(--r2);font-size:12px;align-content:center;gap:4px}
#pks .pk:not(.on){background:var(--glass)}
.pk span{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pk b{font-size:14px;font-weight:600;line-height:20px}
#app.land #player{flex-direction:row;gap:24px;align-items:stretch}
#app.land #pl{gap:8px}
#app.land #pr{flex:1.15;justify-content:space-between;gap:2px}
#app.land .empty #pr{justify-content:center;gap:12px}
#app.land #pt{font-size:16px;-webkit-line-clamp:1}
#app.land .sl{height:30px}#app.land .sl::before,#app.land .sl .fi{top:12px}#app.land .sl.on::before,#app.land .sl.on .fi{top:10px}#app.land .sl .do{top:15px}
#app.land #pp{width:62px;height:62px}#app.land .pb:not(#pp){height:44px}#app.land .pb.j b{top:17px}
#app.land .pk{height:46px;gap:1px}

/* ---- screen mode ---- */
#vbox{position:relative;background:#000;overflow:hidden;touch-action:none}
#app.screen #vbox{position:absolute;inset:0}
#cv{position:absolute;inset:0;width:100%;height:100%;display:block}
#cur{position:absolute;left:0;top:0;width:24px;height:24px;pointer-events:none;opacity:0;z-index:2;will-change:transform;filter:drop-shadow(0 1px 1.5px rgba(0,0,0,.55))}
#cur svg{width:24px;height:24px;overflow:visible}
#cur .cw{transform-origin:12px 12px;animation:sp .9s linear infinite}
#vmsg{position:absolute;inset:0;display:grid;place-content:center;justify-items:center;gap:14px;text-align:center;padding:20px;color:var(--tx2);line-height:1.9;pointer-events:none;z-index:4}
#vmsg.hint{background:rgba(10,12,11,.72)}
#vmsg b{color:var(--tx);font-weight:600}
.vmc{max-width:340px}
.spin{width:28px;height:28px;border-radius:50%;border:2.5px solid var(--track);border-top-color:var(--ac);animation:sp .8s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
#zchip,#rot{background:var(--glass);border-radius:var(--r1);align-items:center;gap:8px}
#zchip{position:absolute;left:calc(var(--sl) + 10px);top:calc(var(--st) + 10px);z-index:5;display:none;height:40px;padding:0 14px;font-variant-numeric:tabular-nums}
#zchip.on{display:flex}
#rot{position:absolute;left:50%;top:calc(var(--st) + 14px);transform:translateX(-50%);z-index:8;display:flex;padding:11px 16px;pointer-events:none;opacity:0;transition:opacity .4s;white-space:nowrap}
#rot.on{opacity:1}
#app.typing #rot{display:none}
#ltb{position:absolute;z-index:6;transition:opacity .45s}
#ltb.idle{opacity:.4}
#ltb .ib{color:var(--tx)}
#ltb small{display:none}
#lst{font-size:12px;color:var(--tx3);text-align:center;font-variant-numeric:tabular-nums;white-space:nowrap}
#app.port #ltb{left:10px;right:10px;bottom:calc(var(--sb) + 14px);grid-template-columns:repeat(5,auto);gap:4px 0;padding:4px;border-radius:var(--r2)}
#app.port #ltb .ib{width:auto;height:62px;align-content:center;gap:5px;border-radius:var(--r1)}
#app.port #ltb::before{content:'';position:absolute;inset:21px 0 0;z-index:-1;border-radius:var(--r2);background:var(--glass)}
#app.port #ltb .ib svg{width:24px;height:24px}
#app.port #ltb small{display:block;font-size:12px;font-weight:500;color:var(--tx2)}
#app.port #ltb .ib.on small{color:inherit}
#app.port #lst{grid-column:1/-1}
/* landscape: in the black strip beside the picture, on the side without the notch */
#app.land #ltb{right:10px;top:50%;transform:translateY(-50%);gap:6px;justify-items:center}
#app.land.nr #ltb{right:auto;left:10px}
#app.land #ltb .ib{width:48px;height:48px;background:var(--glass)}
#app.land #lst{width:52px}
/* typing in screen mode */
#app.screen #tbar{position:absolute;z-index:7}
#app.screen.port #tbar{left:10px;right:10px;top:calc(var(--st) + 8px)}
#app.screen.port.typing #vbox{top:calc(var(--st) + 60px)}
#app.screen.land #tbar{left:calc(var(--sl) + 8px);right:calc(var(--sr) + 8px);top:8px;justify-content:space-between;pointer-events:none}
#app.screen.land #tbar>*{pointer-events:auto}
#app.screen.land #tw{flex:0 1 32%}
#skeys{position:absolute;left:0;right:0;bottom:0;gap:6px;z-index:7;background:var(--bg);padding:6px calc(var(--sr) + 8px) 6px calc(var(--sl) + 8px)}
#app.land #skeys{grid-template-columns:repeat(12,minmax(0,1fr))}
#app.port #skeys{grid-template-columns:repeat(6,minmax(0,1fr))}
#skeys .k{height:42px}
#app.screen.kbo.land #vbox{bottom:54px}
#app.screen.kbo.port #vbox{bottom:102px}

/* ---- bottom sheets ---- */
#scrim{position:absolute;inset:0;background:rgba(10,12,11,.6);opacity:0;pointer-events:none;transition:opacity .22s;z-index:20}
#scrim.on{opacity:1;pointer-events:auto}
.sheet{position:absolute;left:0;right:0;bottom:0;margin:0 auto;width:min(640px,100%);max-height:82%;overflow-y:auto;-webkit-overflow-scrolling:touch;overscroll-behavior:contain;
  z-index:21;background:var(--s1);border-radius:var(--r3) var(--r3) 0 0;padding:0 16px calc(var(--sb) + 20px);transform:translateY(105%);
  transition:transform .26s cubic-bezier(.2,.85,.25,1),visibility 0s .26s;visibility:hidden}
.sheet.open{transform:none;visibility:visible;transition-delay:0s}
#app.land .sheet{max-height:94%}
.sh-h{position:sticky;top:0;z-index:2;background:var(--s1);margin:0 -4px;padding:0 4px 6px;display:grid;grid-template-columns:1fr auto;align-items:center}
.grab{grid-column:1/-1;display:grid;place-items:center;height:24px}
.grab::before{content:'';width:40px;height:4px;border-radius:4px;background:var(--s3)}
.sh-h h2{margin:0;font-size:22px;font-weight:600}
.sh-h .ib{background:var(--s2)}
.sec{color:var(--tx2);font-weight:600;margin:20px 2px 8px}
.tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}
.tile{border-radius:var(--r1);padding:10px 6px;min-height:62px;align-content:center;gap:3px;text-align:center;line-height:1.25}
.tile b{font-weight:600}
.tile small{font-size:12px;font-weight:500;color:var(--tx2)}
.tile small svg{width:18px;height:18px}
.tiles .tile:last-child:nth-child(3n+1){grid-column:1/-1}
.mini{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px}   /* F1-F4, F5-F8, F9-F12: like on a keyboard */
.mini .tile{min-height:44px;padding:4px 0}
.sh-h+.group{margin-top:8px}
.group{background:var(--s2);border-radius:var(--r2);padding:4px 14px}
.row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 0;min-height:52px}
.row+.row{border-top:1px solid rgba(232,230,223,.07)}
.row.col{flex-direction:column;align-items:stretch;gap:4px}
.row.col>span{display:flex;justify-content:space-between}
.row>span{font-size:16px}
.row b{color:var(--tx2);font-size:14px;font-weight:500;font-variant-numeric:tabular-nums}
.row .seg{flex:none;border-radius:var(--r1);padding:3px;grid-auto-columns:auto}
.row .seg button{border-radius:9px;height:36px;min-width:44px}
input[type=range]{-webkit-appearance:none;appearance:none;width:100%;height:36px;margin:0;background:none;outline:none}
input[type=range]::-webkit-slider-runnable-track{height:6px;border-radius:6px;background:linear-gradient(90deg,var(--ac) var(--f,50%),var(--track) var(--f,50%))}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:26px;height:26px;margin-top:-10px;border-radius:50%;background:var(--tx)}
.sw{appearance:none;-webkit-appearance:none;width:52px;height:32px;border-radius:32px;background:var(--s3);position:relative;transition:background-color .2s;flex:none;margin:0;cursor:pointer}
.sw::after{content:'';position:absolute;top:4px;left:4px;width:24px;height:24px;border-radius:50%;background:var(--tx2);transition:transform .2s cubic-bezier(.3,.8,.3,1),background-color .2s}
.sw:checked{background:var(--ac)}
.sw:checked::after{transform:translateX(20px);background:var(--ink)}
textarea{width:100%;min-height:80px;resize:none;border:0;border-radius:var(--r2);background:var(--s2);color:var(--tx);caret-color:var(--ac);font:500 16px/1.35 var(--font);padding:12px 14px;outline:none}
::placeholder{color:var(--tx3);opacity:1}
.sendrow{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:8px}
.sendrow label{display:flex;align-items:center;gap:12px}
.pbtn{height:48px;padding:0 20px;border-radius:var(--r2);background:var(--ac);color:var(--ink);font-size:16px}
.foot{font-size:12px;color:var(--tx3);margin:14px 2px 0;line-height:1.5}

/* ---- add to home screen info ---- */
#inst{position:absolute;left:10px;right:10px;bottom:calc(var(--sb) + 10px);z-index:19;display:flex;gap:12px;align-items:center;padding:14px;border-radius:var(--r3);
  background:var(--s2);box-shadow:0 12px 40px rgba(0,0,0,.45);max-width:560px;margin:0 auto}
#app.screen #inst{display:none}
#inst img{width:48px;height:48px;border-radius:var(--r1);flex:none}
#inst div{flex:1;line-height:1.45;color:var(--tx2)}
#inst b{color:var(--tx);font-weight:600}
#inst svg{display:inline;width:16px;height:16px;vertical-align:-3px;color:var(--ac)}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation-duration:.01s!important;transition-duration:.01s!important}.spin,#dot{animation-duration:1.6s!important}}
</style>
</head>
<body>
<div id="app" class="port">
  <header id="top">
    <div id="pill"><span id="dot"></span><span id="ptx"></span></div>
    <div class="seg" id="modeseg">
      <button data-m="pad">Touchpad</button>
      <button data-m="player"><span data-t>Oynatıcı</span></button>
      <button data-m="screen"><span data-t>Ekran</span></button>
    </div>
    <button class="ib" id="gear" aria-label="Ayarlar"><i data-ic="set"></i></button>
  </header>

  <div id="tbar">
    <div id="tw">
      <input id="txc" type="text" autocomplete="off" autocorrect="on" autocapitalize="off" spellcheck="true" enterkeyhint="enter">
      <span id="tph1" data-t>Yaz, PC'ye gider</span><span id="tph0" data-t>Düzeltme kapalı</span>
    </div>
    <button id="acb" aria-label="Otomatik düzeltme"><span data-t>Düzeltme</span></button>
    <button id="tbx" class="ib" aria-label="Klavyeyi kapat"><i data-ic="kbdx"></i></button>
  </div>

  <div id="vbox">
    <canvas id="cv"></canvas>
    <div id="cur"></div>
    <div class="ring" id="vring"></div>
    <div id="vmsg" hidden></div>
    <button id="zchip"><i data-ic="zoomout"></i><span id="ztx">1.0×</span></button>
  </div>

  <div id="keys">
    <button class="k" data-k="tab">Tab</button>
    <button class="k" data-k="win" aria-label="Windows"><i data-ic="win"></i></button>
    <button class="k" data-mod="ctrl">Ctrl</button>
    <button class="k" data-mod="alt">Alt</button>
    <button class="k" data-mod="shift" aria-label="Shift"><i data-ic="shift"></i></button>
    <button class="k" data-k="back" data-r aria-label="Backspace"><i data-ic="bksp"></i></button>
    <button class="k" data-k="left" data-r aria-label="←"><i data-ic="left"></i></button>
    <button class="k" data-k="up" data-r aria-label="↑"><i data-ic="up"></i></button>
    <button class="k" data-k="down" data-r aria-label="↓"><i data-ic="down"></i></button>
    <button class="k" data-k="right" data-r aria-label="→"><i data-ic="right"></i></button>
    <button class="k w2" data-k="enter" aria-label="Enter"><i data-ic="enter"></i></button>
  </div>

  <section id="player">
    <div id="pbg"></div>
    <div id="pl">
      <div id="psrc" hidden></div>
      <div id="pab"><img id="part" alt="" hidden><div id="pno"><i data-ic="note"></i></div></div>
      <div id="ptt"><div id="pt"></div><div id="pa"></div></div>
    </div>
    <div id="pr">
      <div id="psk">
        <div class="sl" id="pbar"><div class="fi"></div><div class="do"></div><div id="pbub"></div></div>
        <div id="ptm"><span id="p0">0:00</span><span id="pend"></span><span id="p1">0:00</span></div>
      </div>
      <div id="pct">
        <button class="pb sm" id="psh" aria-label="Karıştır"><i data-ic="shuf"></i></button>
        <button class="pb" id="ppv" aria-label="Önceki"><i data-ic="prev"></i></button>
        <button class="pb j" id="pbk" aria-label="10 saniye geri"><i data-ic="b10"></i><b>10</b></button>
        <button class="pb" id="pp" aria-label="Oynat / Duraklat"><i data-ic="pl"></i></button>
        <button class="pb j" id="pfw" aria-label="10 saniye ileri"><i data-ic="f10"></i><b>10</b></button>
        <button class="pb" id="pnx" aria-label="Sonraki"><i data-ic="next"></i></button>
        <button class="pb sm" id="prp" aria-label="Tekrarla"><i data-ic="rep"></i></button>
      </div>
      <div id="pvl" class="off">
        <button class="pb" id="pmu" aria-label="Sessiz"><i data-ic="vup"></i></button>
        <div class="sl" id="pvs"><div class="fi"></div><div class="do"></div></div>
        <span id="pvn">–</span>
        <div id="pvd"></div>
      </div>
      <div id="pks">
        <button class="pk" data-pk="f"><i data-ic="full"></i><span data-t>Tam ekran</span></button>
        <button class="pk" data-pk="c"><i data-ic="cc"></i><span data-t>Altyazı</span></button>
        <button class="pk" data-pk="esc"><i data-ic="x"></i><span>Esc</span></button>
        <button class="pk" id="pout"><i data-ic="spk"></i><span data-t>Ses çıkışı</span></button>
        <button class="pk" id="prt" hidden><b>1×</b><span data-t>Hız</span></button>
      </div>
    </div>
  </section>

  <div id="pad">
    <div class="ring" id="pring"></div>
    <div id="hint" data-rich="hint"></div>
  </div>

  <div id="deck">
    <button class="k" data-k="esc">Esc</button>
    <button class="k" data-k="vdown" data-r aria-label="Ses −"><i data-ic="vdown"></i></button>
    <button class="k" data-k="play" aria-label="Oynat / Duraklat"><i data-ic="play"></i></button>
    <button class="k" data-k="vup" data-r aria-label="Ses +"><i data-ic="vup"></i></button>
    <button class="k" id="morebtn" aria-label="Kısayollar"><i data-ic="more"></i></button>
  </div>

  <div id="btns">
    <button class="mb" id="lb"><span data-t>Sol</span></button>
    <button class="mb kbb" id="kb" aria-label="Klavye"><i data-ic="kbd"></i></button>
    <button class="mb" id="rb"><span data-t>Sağ</span></button>
  </div>

  <nav id="ltb">
    <span id="lst"></span>
    <button class="ib" data-act="kb"><i data-ic="kbd"></i><small data-t>Klavye</small></button>
    <button class="ib" data-act="vs"><i data-ic="hand"></i><small id="vsl"></small></button>
    <button class="ib" data-act="more"><i data-ic="more"></i><small data-t>Kısayollar</small></button>
    <button class="ib" data-act="set"><i data-ic="set"></i><small data-t>Ayarlar</small></button>
    <button class="ib" data-act="pad"><i data-ic="pad"></i><small>Touchpad</small></button>
  </nav>

  <div id="skeys">
    <button class="k" data-k="esc">Esc</button>
    <button class="k" data-k="tab">Tab</button>
    <button class="k" data-mod="ctrl">Ctrl</button>
    <button class="k" data-mod="alt">Alt</button>
    <button class="k" data-mod="shift"><i data-ic="shift"></i></button>
    <button class="k" data-k="enter"><i data-ic="enter"></i></button>
    <button class="k" data-k="left" data-r><i data-ic="left"></i></button>
    <button class="k" data-k="up" data-r><i data-ic="up"></i></button>
    <button class="k" data-k="down" data-r><i data-ic="down"></i></button>
    <button class="k" data-k="right" data-r><i data-ic="right"></i></button>
    <button class="k" data-k="back" data-r><i data-ic="bksp"></i></button>
    <button class="k" id="skb" aria-label="Klavyeyi kapat"><i data-ic="kbdx"></i></button>
  </div>
  <div id="rot"><i data-ic="rot"></i><span data-t>Daha büyük görüntü için telefonu yan çevir</span></div>
  <div id="off"><i></i><b></b><p></p></div>

  <div id="scrim"></div>
  <div id="inst" hidden>
    <img src="/icon.png" alt="">
    <div data-rich="inst"></div>
    <button class="ib" id="instx" aria-label="Kapat"><i data-ic="x"></i></button>
  </div>

  <section class="sheet" id="sh-more">
    <div class="sh-h"><div class="grab"></div><h2 data-t>Kısayollar</h2><button class="ib" data-close><i data-ic="x"></i></button></div>
    <div class="sec" data-t>Metin gönder</div>
    <textarea id="ta" data-tp="Uzun metni buraya yaz"></textarea>
    <div class="sendrow">
      <label><input type="checkbox" class="sw" id="taEnter"><span data-t>Sonra Enter'a bas</span></label>
      <button class="pbtn" id="taSend" data-t>Gönder</button>
    </div>
    <div class="sec" data-t>Düzen</div>
    <div class="tiles">
      <button class="tile" data-sc="ctrl,c"><b data-t>Kopyala</b><small>Ctrl+C</small></button>
      <button class="tile" data-sc="ctrl,v"><b data-t>Yapıştır</b><small>Ctrl+V</small></button>
      <button class="tile" data-sc="ctrl,x"><b data-t>Kes</b><small>Ctrl+X</small></button>
      <button class="tile" data-sc="ctrl,z"><b data-t>Geri al</b><small>Ctrl+Z</small></button>
      <button class="tile" data-sc="ctrl,a"><b data-t>Tümünü seç</b><small>Ctrl+A</small></button>
      <button class="tile" data-sc="ctrl,f"><b data-t>Bul</b><small>Ctrl+F</small></button>
    </div>
    <div class="sec" data-t>Pencere</div>
    <div class="tiles">
      <button class="tile" data-sc="win,d"><b data-t>Masaüstü</b><small>Win+D</small></button>
      <button class="tile" data-sc="alt,tab"><b data-t>Pencere değiştir</b><small>Alt+Tab</small></button>
      <button class="tile" data-sc="win,tab"><b data-t>Görev görünümü</b><small>Win+Tab</small></button>
      <button class="tile" data-sc="alt,f4"><b data-t>Kapat</b><small>Alt+F4</small></button>
      <button class="tile" data-sc="ctrl+shift,esc"><b data-t>Görev Yöneticisi</b><small>Ctrl+Shift+Esc</small></button>
      <button class="tile" data-sc="win,p"><b data-t>Ekranı yansıt</b><small>Win+P</small></button>
      <button class="tile" data-sc="win,e"><b data-t>Dosya Gezgini</b><small>Win+E</small></button>
      <button class="tile" data-sc="win,s"><b data-t>Ara</b><small>Win+S</small></button>
      <button class="tile" data-sc="win,up"><b data-t>Büyüt</b><small>Win+↑</small></button>
    </div>
    <div class="sec" data-t>Tarayıcı</div>
    <div class="tiles">
      <button class="tile" data-sc="alt,left" data-keep><b data-t>Geri</b><small>Alt+←</small></button>
      <button class="tile" data-sc="alt,right" data-keep><b data-t>İleri</b><small>Alt+→</small></button>
      <button class="tile" data-sc=",f5"><b data-t>Yenile</b><small>F5</small></button>
      <button class="tile" data-sc="ctrl,t"><b data-t>Yeni sekme</b><small>Ctrl+T</small></button>
      <button class="tile" data-sc="ctrl,w" data-keep><b data-t>Sekmeyi kapat</b><small>Ctrl+W</small></button>
      <button class="tile" data-sc="ctrl,l"><b data-t>Adres çubuğu</b><small>Ctrl+L</small></button>
      <button class="tile" data-sc="ctrl,add" data-keep><b data-t>Yakınlaştır</b><small>Ctrl +</small></button>
      <button class="tile" data-sc="ctrl,sub" data-keep><b data-t>Uzaklaştır</b><small>Ctrl −</small></button>
      <button class="tile" data-sc=",f11"><b data-t>Tam ekran</b><small>F11</small></button>
    </div>
    <div class="sec" data-t>Medya</div>
    <div class="tiles">
      <button class="tile" data-sc=",prev" data-keep><b data-t>Önceki</b><small><i data-ic="prev"></i></small></button>
      <button class="tile" data-sc=",play" data-keep><b data-t>Oynat / Duraklat</b><small><i data-ic="play"></i></small></button>
      <button class="tile" data-sc=",next" data-keep><b data-t>Sonraki</b><small><i data-ic="next"></i></small></button>
      <button class="tile" data-sc=",mute" data-keep><b data-t>Sessiz</b><small><i data-ic="mut"></i></small></button>
      <button class="tile" data-sc=",vdown" data-keep><b data-t>Ses −</b><small><i data-ic="vdown"></i></small></button>
      <button class="tile" data-sc=",vup" data-keep><b data-t>Ses +</b><small><i data-ic="vup"></i></small></button>
      <button class="tile" data-sc="win+ctrl,v"><b data-t>Ses çıkışı</b><small>Win+Ctrl+V</small></button>
    </div>
    <div class="sec" data-t>Tuşlar</div>
    <div class="mini">
      <button class="tile" data-sc=",f1" data-keep><b>F1</b></button><button class="tile" data-sc=",f2" data-keep><b>F2</b></button>
      <button class="tile" data-sc=",f3" data-keep><b>F3</b></button><button class="tile" data-sc=",f4" data-keep><b>F4</b></button>
      <button class="tile" data-sc=",f5" data-keep><b>F5</b></button><button class="tile" data-sc=",f6" data-keep><b>F6</b></button>
      <button class="tile" data-sc=",f7" data-keep><b>F7</b></button><button class="tile" data-sc=",f8" data-keep><b>F8</b></button>
      <button class="tile" data-sc=",f9" data-keep><b>F9</b></button><button class="tile" data-sc=",f10" data-keep><b>F10</b></button>
      <button class="tile" data-sc=",f11" data-keep><b>F11</b></button><button class="tile" data-sc=",f12" data-keep><b>F12</b></button>
      <button class="tile" data-sc=",del" data-keep><b>Del</b></button><button class="tile" data-sc=",home" data-keep><b>Home</b></button>
      <button class="tile" data-sc=",end" data-keep><b>End</b></button><button class="tile" data-sc=",pgup" data-keep><b>PgUp</b></button>
      <button class="tile" data-sc=",pgdn" data-keep><b>PgDn</b></button><button class="tile" data-sc=",space" data-keep><b data-t>Boşluk</b></button>
      <button class="tile" data-sc=",ins" data-keep><b>Ins</b></button><button class="tile" data-sc=",prtsc" data-keep><b>PrtSc</b></button>
    </div>
  </section>

  <section class="sheet" id="sh-set">
    <div class="sh-h"><div class="grab"></div><h2 data-t>Ayarlar</h2><button class="ib" data-close><i data-ic="x"></i></button></div>
    <div class="group"><div class="row"><span>Dil · Language</span>
      <div class="seg" id="sg-lang"><button data-v="tr">Türkçe</button><button data-v="en">English</button></div></div></div>
    <div class="sec" data-t>Ekran</div>
    <div class="group">
      <div class="row"><span data-t>Kalite</span>
        <div class="seg" id="sg-q"><button data-v="0" data-t>Akıcı</button><button data-v="1" data-t>Dengeli</button><button data-v="2" data-t>Net</button></div></div>
      <div class="row" id="row-mon"><span data-t>Monitör</span><div class="seg" id="sg-mon"></div></div>
      <div class="row"><span data-t>Dokunuş</span>
        <div class="seg" id="sg-vs"><button data-v="direct" data-t>Dokunmatik</button><button data-v="pointer" data-t>İmleç</button></div></div>
    </div>
    <div class="sec" data-t>İmleç ve kaydırma</div>
    <div class="group">
      <label class="row col"><span><span data-t>İmleç hızı</span><b id="v-sens"></b></span><input type="range" id="sens" min="0.5" max="5" step="0.1"></label>
      <label class="row col"><span><span data-t>Kaydırma hızı</span><b id="v-scr"></b></span><input type="range" id="scr" min="1" max="12" step="0.5"></label>
      <label class="row"><span data-t>Doğal kaydırma</span><input type="checkbox" class="sw" id="nat"></label>
      <label class="row"><span data-t>Kaydırma yumuşak dursun</span><input type="checkbox" class="sw" id="ine"></label>
      <label class="row"><span data-t>Titreşim</span><input type="checkbox" class="sw" id="hap"></label>
    </div>
    <p class="foot" id="foot"></p>
    <p class="foot" id="faddr"></p>
  </section>
</div>
<input id="txt" type="text" autocomplete="off" autocorrect="off" autocapitalize="off" spellcheck="false" aria-hidden="true">
<label id="hapl" aria-hidden="true"><input type="checkbox" switch tabindex="-1"></label>
<script>
(() => {
'use strict';
const $ = id => document.getElementById(id), $$ = s => document.querySelectorAll(s);
const KEY = new URLSearchParams(location.search).get('k') || '';
const S = { sens: 1.8, scroll: 4, natural: true, inertia: true, haptic: true, quality: 1, vstyle: 'direct', mode: 'pad', mon: 0, vhint: 0, corr: true };
try { Object.assign(S, JSON.parse(localStorage.getItem('pcr2') || '{}')); } catch (e) {}
const save = () => { try { localStorage.setItem('pcr2', JSON.stringify(S)); } catch (e) {} };
const QUALITY = [[1280, 55, 60], [1600, 70, 60], [2560, 82, 45]];
const opt = { passive: false }, TAP = 8;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const now = () => performance.now();
const app = $('app'), txt = $('txt'), txc = $('txc');
const kbActive = () => document.activeElement === txt || document.activeElement === txc;
if (S.lang !== 'tr' && S.lang !== 'en') S.lang = /^tr/i.test(navigator.language || '') ? 'tr' : 'en';
/* ---------- language ---------- */
const EN = {
  'Oynatıcı': 'Player', 'Ekran': 'Screen', 'Sol': 'Left', 'Sağ': 'Right', 'Klavye': 'Keyboard', 'Ayarlar': 'Settings',
  'Bağlanıyor…': 'Connecting…', "PC'ye ulaşılamıyor": "Can't reach the PC",
  "PC açık, PC Remote çalışıyor ve telefon aynı Wi‑Fi'da olmalı. Kendisi yeniden dener.": 'The PC has to be on with PC Remote running, and the phone on the same Wi‑Fi. It keeps retrying.',
  'yok': 'off', 'Görüntü bekleniyor…': 'Waiting for the picture…', 'Daha büyük görüntü için telefonu yan çevir': 'Rotate the phone for a bigger picture',
  "Yaz, PC'ye gider": 'Type, it goes to the PC', 'Düzeltme': 'Autocorrect', 'Düzeltme kapalı': 'Autocorrect off',
  'Kısayollar': 'Shortcuts', 'Metin gönder': 'Send text', 'Uzun metni buraya yaz': 'Type longer text here',
  "Sonra Enter'a bas": 'Then press Enter', 'Gönder': 'Send',
  'Düzen': 'Edit', 'Kopyala': 'Copy', 'Yapıştır': 'Paste', 'Kes': 'Cut', 'Geri al': 'Undo', 'Tümünü seç': 'Select all', 'Bul': 'Find',
  'Pencere': 'Window', 'Masaüstü': 'Desktop', 'Pencere değiştir': 'Switch window', 'Görev görünümü': 'Task view', 'Kapat': 'Close',
  'Görev Yöneticisi': 'Task Manager', 'Ekranı yansıt': 'Project', 'Dosya Gezgini': 'File Explorer', 'Ara': 'Search', 'Büyüt': 'Maximize',
  'Tarayıcı': 'Browser', 'Geri': 'Back', 'İleri': 'Forward', 'Yenile': 'Reload', 'Yeni sekme': 'New tab', 'Sekmeyi kapat': 'Close tab',
  'Adres çubuğu': 'Address bar', 'Yakınlaştır': 'Zoom in', 'Uzaklaştır': 'Zoom out', 'Tam ekran': 'Full screen',
  'Medya': 'Media', 'Önceki': 'Previous', 'Oynat / Duraklat': 'Play / Pause', 'Sonraki': 'Next', 'Sessiz': 'Mute', 'Ses çıkışı': 'Output',
  'Ses −': 'Volume −', 'Ses +': 'Volume +', 'Tuşlar': 'Keys', 'Boşluk': 'Space',
  'Kalite': 'Quality', 'Akıcı': 'Smooth', 'Dengeli': 'Balanced', 'Net': 'Sharp', 'Monitör': 'Monitor', 'Dokunuş': 'Touch mode',
  'Dokunmatik': 'Touch', 'İmleç': 'Pointer', 'İmleç ve kaydırma': 'Pointer and scrolling', 'İmleç hızı': 'Pointer speed', 'Kaydırma hızı': 'Scroll speed',
  'Doğal kaydırma': 'Natural scrolling', 'Kaydırma yumuşak dursun': 'Momentum scrolling', 'Titreşim': 'Haptics',
  'Altyazı': 'Subtitles', 'Hız': 'Speed', 'Bitiş ': 'Ends ', 'Şu an bir şey çalmıyor': 'Nothing is playing',
  "PC'de bir video ya da müzik başlat, burada çıkar.": 'Start a video or music on the PC and it shows up here.',
  "PC'de ek paket kurulu değil. PC Remote penceresindeki Oynatıcı satırına bak.": 'An extra package is missing on the PC. See the Player row in the PC Remote window.',
  'Karıştır': 'Shuffle', 'Tekrarla': 'Repeat', '10 saniye geri': 'Back 10 seconds', '10 saniye ileri': 'Forward 10 seconds',
  'Klavyeyi kapat': 'Close keyboard', 'Otomatik düzeltme': 'Autocorrect',
  'Adres: ': 'Address: ', ' (kalıcı)': ' (permanent)', ' (değişebilir)': ' (may change)', ' (ana)': ' (main)', 'Monitör ': 'Monitor ', ' · Yakalama: ': ' · Capture: '
};
const LG = rows => '<div class="lg">' + rows.map(x => '<b>' + x[0] + '</b><span>' + x[1] + '</span>').join('') + '</div>';   // gesture -> what it does
const RICH = {
  hint: [LG([['Kaydır', 'imleç'], ['Dokun', 'tık'], ['Basılı tut', 'sağ tık'], ['Tut, sonra kaydır', 'sürükle'], ['İki parmakla kaydır', 'sayfa'], ['İki parmakla dokun', 'sağ tık']]),
         LG([['Slide', 'pointer'], ['Tap', 'click'], ['Hold', 'right-click'], ['Hold, then slide', 'drag'], ['Slide two fingers', 'scroll'], ['Tap two fingers', 'right-click']])],
  hdirect: [LG([['Dokun', 'tık'], ['Kaydır', 'sayfa'], ['Basılı tut', 'sağ tık'], ['İki parmakla dokun', 'sağ tık'], ['İki parmakla aç', 'yakınlaştır'], ['İki parmakla kaydır', 'gezin']]),
            LG([['Tap', 'click'], ['Slide', 'scroll'], ['Hold', 'right-click'], ['Tap two fingers', 'right-click'], ['Pinch', 'zoom'], ['Slide two fingers', 'move around']])],
  hpointer: [LG([['Kaydır', 'imleç'], ['Dokun', 'tık'], ['Tut, sonra kaydır', 'sürükle'], ['İki parmakla kaydır', 'sayfa'], ['İki parmakla aç', 'yakınlaştır']]),
             LG([['Slide', 'pointer'], ['Tap', 'click'], ['Hold, then slide', 'drag'], ['Slide two fingers', 'scroll'], ['Pinch', 'zoom']])],
  inst: ['<b>Tam ekran kullan.</b> Paylaş %S düğmesine bas, <b>Add to Home Screen</b> de, sonra ana ekrandaki PC Remote ikonundan aç.',
         '<b>Use it full screen.</b> Tap Share %S, choose <b>Add to Home Screen</b>, then open PC Remote from your home screen.'],
  needpkg: ["<b>PC'de ek paket kurulu değil</b><br>PC Remote penceresindeki Ekran satırında <b>Kur</b> düğmesine bas.",
            '<b>An extra package is missing on the PC</b><br>In the PC Remote window, press <b>Install</b> on the Screen row.'],
  perm: ["<b>Kalıcı adres hazır.</b> Modem PC'nin adresini değiştirirse bu kısayol açılmaz. PC'deki QR'ı bir kez daha okut, yeni kısayol ekle, bunu sil.",
         "<b>Permanent address ready.</b> This shortcut stops working if the router changes the PC's address. Scan the QR on the PC again, add a new shortcut and delete this one."],
  vsdirect: ['<b>Dokunmatik</b><br>Dokunduğun yer tıklanır', '<b>Touch</b><br>Clicks where you tap'],
  vspointer: ['<b>İmleç</b><br>Ekran touchpad gibi çalışır', '<b>Pointer</b><br>The screen works like a touchpad']
};
const SHARE_SVG = '<svg viewBox="0 0 24 24"><path d="M12 15V3M7.5 7.5 12 3l4.5 4.5M5 11v8a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-8"/></svg>';
const t = k => (S.lang === 'en' ? (EN[k] !== undefined ? EN[k] : (EN[k.trim()] !== undefined ? EN[k.trim()] + (k.endsWith(' ') ? ' ' : '') : k)) : k);
const R = k => RICH[k][S.lang === 'en' ? 1 : 0].replace('%S', SHARE_SVG);
$$('[data-t]').forEach(el => { el.dataset.t = el.textContent; });
$$('[aria-label]').forEach(el => { el.dataset.a = el.getAttribute('aria-label'); });
function applyLang() {
  document.documentElement.lang = S.lang;
  $$('[data-t]').forEach(el => { el.textContent = t(el.dataset.t); });
  $$('[data-rich]').forEach(el => { el.innerHTML = R(el.dataset.rich); });
  $$('[data-tp]').forEach(el => { el.placeholder = t(el.dataset.tp); });
  $$('[data-a]').forEach(el => { el.setAttribute('aria-label', t(el.dataset.a)); });
}

/* ---------- icons ---------- */
const IC = {
  pad: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 15h18M12 15v5"/>',
  set: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>',
  kbd: '<rect x="2" y="5.5" width="20" height="13" rx="2.5"/><path d="M6 9.5h.01M9.5 9.5h.01M13 9.5h.01M16.5 9.5h.01M6 12.5h.01M18 12.5h.01M9.5 12.5h5M7.5 15.5h9"/>',
  more: '<circle cx="5.5" cy="12" r="1.6" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.6" fill="currentColor" stroke="none"/><circle cx="18.5" cy="12" r="1.6" fill="currentColor" stroke="none"/>',
  win: '<path d="M3.5 5.6l7-1v6.9h-7zM12 4.4L20.5 3v8.5H12zM3.5 12.5h7v6.9l-7-1zM12 12.5h8.5V21L12 19.6z" fill="currentColor" stroke="none"/>',
  shift: '<path d="M12 4l7.5 7.5H16V19H8v-7.5H4.5z"/>',
  bksp: '<path d="M21 5H9.5L3 12l6.5 7H21a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1z"/><path d="M12.5 9.5l5 5M17.5 9.5l-5 5"/>',
  enter: '<path d="M20 5v6.5a3 3 0 0 1-3 3H5"/><path d="M9 10.5l-4 4 4 4"/>',
  left: '<path d="M19 12H5M11 6l-6 6 6 6"/>', right: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  up: '<path d="M12 19V5M6 11l6-6 6 6"/>', down: '<path d="M12 5v14M6 13l6 6 6-6"/>',
  vdown: '<path d="M11 5L6.5 9H3v6h3.5l4.5 4z"/><path d="M15.5 9.5a3.5 3.5 0 0 1 0 5"/>',
  vup: '<path d="M11 5L6.5 9H3v6h3.5l4.5 4z"/><path d="M15.5 9.5a3.5 3.5 0 0 1 0 5M18.5 6.5a7.8 7.8 0 0 1 0 11"/>',
  pl: '<path d="M8 5.5l10.5 6.5L8 18.5z" fill="currentColor"/>', pa: '<path d="M8 5.5v13M16 5.5v13" stroke-width="3.4"/>',
  prev: '<path d="M18 6l-8.5 6 8.5 6z" fill="currentColor"/><path d="M6 6v12"/>', next: '<path d="M6 6l8.5 6L6 18z" fill="currentColor"/><path d="M18 6v12"/>',
  note: '<path d="M9 18V5.5l11-2V16"/><circle cx="6.2" cy="18" r="2.8"/><circle cx="17.2" cy="16" r="2.8"/>',
  shuf: '<path d="M3 7h3.5c5 0 6 10 11 10H21M3 17h3.5c1.8 0 3-1.200 4-2.900M13.500 9.900C14.500 8.200 15.700 7 17.500 7H21M18 4l3 3-3 3M18 14l3 3-3 3"/>',
  rep: '<path d="M17 2.500l3.500 3.500L17 9.500M3.500 11.500V9.500A3.500 3.500 0 0 1 7 6h13.500M7 21.500L3.500 18 7 14.500M20.500 12.500v2A3.500 3.500 0 0 1 17 18H3.500"/>',
  b10: '<path d="M8.200 4.200A9 9 0 1 1 3 12.500M9.500 1.500L7 4.500l3 2.600"/>', f10: '<path d="M15.800 4.200A9 9 0 1 0 21 12.500M14.500 1.500l2.500 3-3 2.600"/>',
  full: '<path d="M4 9V5a1 1 0 0 1 1-1h4M15 4h4a1 1 0 0 1 1 1v4M20 15v4a1 1 0 0 1-1 1h-4M9 20H5a1 1 0 0 1-1-1v-4"/>',
  cc: '<rect x="2.500" y="5" width="19" height="14" rx="3"/><path d="M10.500 10.500a2.200 2.200 0 1 0 0 3M17.500 10.500a2.200 2.200 0 1 0 0 3"/>',
  spk: '<rect x="5" y="2.500" width="14" height="19" rx="3"/><circle cx="12" cy="14.500" r="3.500"/><path d="M12 6.500h.01"/>',
  mut: '<path d="M11 5L6.500 9H3v6h3.500l4.500 4zM16 9.500l5 5M21 9.500l-5 5"/>',
  play: '<path d="M4 5.5l8 6.5-8 6.5z" fill="currentColor"/><path d="M16 6v12M20 6v12"/>',
  hand: '<path d="M9 11.5V5.2a1.7 1.7 0 0 1 3.4 0V11M12.4 10.5V8.7a1.7 1.7 0 0 1 3.4 0v2.8M15.8 11.2a1.7 1.7 0 0 1 3.4 0v3.3a6.8 6.8 0 0 1-6.8 6.8h-.8a6.8 6.8 0 0 1-5.4-2.7l-2.4-3.2a1.8 1.8 0 0 1 2.8-2.3L9 15"/>',
  ptr: '<path d="M5 3.5l13 7.4-5.6 1.7-2.9 5.9z"/>',
  zoomout: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M7.5 10.5h6M20 20l-4.6-4.6"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  rot: '<rect x="7.5" y="3" width="9" height="15" rx="2" transform="rotate(-90 12 10.5)"/><path d="M5 17.5a8 8 0 0 0 6 3.5M3.5 15.5l1.5 2 2-1.5"/>',
  kbdx: '<rect x="2" y="3.5" width="20" height="11" rx="2.5"/><path d="M6 7.5h.01M10 7.5h.01M14 7.5h.01M18 7.5h.01M8 11h8M9 18.5l3 2.5 3-2.5"/>'
};
function icon(el, n) { el.innerHTML = '<svg viewBox="0 0 24 24">' + (IC[n] || '') + '</svg>'; }
$$('[data-ic]').forEach(el => icon(el, el.dataset.ic));

/* ---------- haptics (iOS 18+: hidden switch trick) ---------- */
const hapl = $('hapl');
function haptic() { if (!S.haptic || kbActive() || document.activeElement === $('ta')) return; try { hapl.click(); } catch (e) {} }

/* ---------- connection ---------- */
let ws = null, retry = 0, lastSeen = 0, rtt = 0, fps = 0, fcount = 0, online = false;
let INFO = { ok: true, mons: [], mon: 0, be: '' };
const raw = m => { if (ws && ws.readyState === 1) ws.send(m); };
// clicks, touches and keys can move the caret on the PC: reset correction tracking so the wrong text isn't deleted
const send = m => { if (/^[cbTkt],/.test(m)) { flushEnter(); resetC(); } raw(m); };
let offAt = now(), wasOn = false;
function pill() {
  $('dot').className = online ? 'on' : '';
  $('ptx').textContent = online ? rtt + ' ms' : t('yok');
  $('lst').textContent = online ? fps + ' fps' : '';
  if (online) wasOn = true; else if (!app.classList.contains('off')) offAt = now();
  app.classList.toggle('off', !online);
  if (!online) {
    const wait = !wasOn && now() - offAt < 4000;
    $('off').querySelector('b').textContent = t(wait ? 'Bağlanıyor…' : "PC'ye ulaşılamıyor");
    $('off').querySelector('p').textContent = wait ? '' : t("PC açık, PC Remote çalışıyor ve telefon aynı Wi‑Fi'da olmalı. Kendisi yeniden dener.");
  }
}
function connect() {
  clearTimeout(retry);
  if (ws && ws.readyState <= 1) return;
  const s = new WebSocket('ws://' + location.host + '/ws?k=' + encodeURIComponent(KEY));
  s.binaryType = 'arraybuffer';
  ws = s;
  s.onopen = () => {
    online = true; lastSeen = now(); pill(); resetC();
    send('p,' + now().toFixed(1));
    if (S.mode === 'screen') startStream();
  };
  s.onmessage = e => {
    lastSeen = now();
    if (typeof e.data !== 'string') return onFrame(e.data);
    const d = e.data;
    if (!d) return;
    const c = d[0];
    if (c === 'c') onCursor(d);
    else if (c === 'p') { rtt = Math.round(now() - parseFloat(d.slice(2))); pill(); }
    else if (c === 'i') onInfo(d.slice(2));
    else if (c === 'M') onMedia(d.slice(2));
    else if (c === 'A') onVol(d.slice(2));
  };
  s.onclose = () => {
    if (ws !== s) return;
    ws = null; online = false; hideMsg(); pill(); retry = setTimeout(connect, 800);
  };
}
setInterval(() => {
  fps = fcount; fcount = 0; pill();
}, 1000);
setInterval(() => {
  if (!ws || ws.readyState !== 1) return;
  if (now() - lastSeen > 7000) {
    const s = ws; ws = null; online = false; s.onclose = null; try { s.close(); } catch (e) {}
    connect(); return;
  }
  send('p,' + now().toFixed(1));
}, 2000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) { connect(); if (S.mode === 'screen') wake(true); } });
window.addEventListener('pageshow', connect);

/* ---------- live screen: drawing and view ---------- */
const vbox = $('vbox'), cv = $('cv'), ctx = cv.getContext('2d', { alpha: false }), curEl = $('cur');
let bw = 1, bh = 1, cur = null, bg = null, decoding = false, pending = null, cpos = null, need = false, vgest = false;
const view = { z: 1, L: 0, T: 0 };
function aspect() { const m = INFO.mons && INFO.mons[INFO.mon]; return m ? m.w / m.h : 16 / 9; }
function baseSize() { const A = aspect(); return bw / bh > A ? [bh * A, bh] : [bw, bw / A]; }
function imgSize() { const b = baseSize(); return [b[0] * view.z, b[1] * view.z]; }
function clampView() {
  const [iw, ih] = imgSize();
  view.L = iw >= bw ? clamp(view.L, bw - iw, 0) : (bw - iw) / 2;
  view.T = ih >= bh ? clamp(view.T, bh - ih, 0) : (bh - ih) / 2;
}
function toScreen(nx, ny) { const [iw, ih] = imgSize(); return [view.L + nx * iw, view.T + ny * ih]; }
function toNorm(sx, sy) { const [iw, ih] = imgSize(); return [(sx - view.L) / iw, (sy - view.T) / ih]; }
function zchip() { $('ztx').textContent = view.z.toFixed(1) + '×'; $('zchip').classList.toggle('on', view.z > 1.02); }
function resetView() { view.z = 1; clampView(); zchip(); dirty(); viewChanged(); }
function zoomAt(c, f) {
  const n = toNorm(c[0], c[1]);
  view.z = clamp(view.z * f, 1, 6);
  const [iw, ih] = imgSize();
  view.L = c[0] - n[0] * iw; view.T = c[1] - n[1] * ih;
  clampView(); zchip(); dirty(); viewChanged();
}
function panBy(d) { view.L += d[0]; view.T += d[1]; clampView(); dirty(); viewChanged(); }
function measure() {
  const r = vbox.getBoundingClientRect();
  const nw = Math.max(1, r.width), nh = Math.max(1, r.height);
  if (nw === bw && nh === bh) return;
  const c = toNorm(bw / 2, bh / 2);
  bw = nw; bh = nh;
  const dpr = window.devicePixelRatio || 1;
  cv.width = Math.round(bw * dpr); cv.height = Math.round(bh * dpr);
  const [iw, ih] = imgSize();
  view.L = bw / 2 - c[0] * iw; view.T = bh / 2 - c[1] * ih;
  clampView(); dirty(); viewChanged();
}
function dirty() { if (!need) { need = true; requestAnimationFrame(render); } }
function drawPart(f) {
  const a = toScreen(f.r[0], f.r[1]), b = toScreen(f.r[2], f.r[3]);
  ctx.drawImage(f.bmp, a[0], a[1], b[0] - a[0], b[1] - a[1]);
}
function render() {
  need = false;
  const dpr = window.devicePixelRatio || 1;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.fillStyle = '#000'; ctx.fillRect(0, 0, cv.width, cv.height);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
  if (bg && bg !== cur) drawPart(bg);
  if (cur) drawPart(cur);
  placeCursor();
}
const DBL = 'M4 12h16M4 12l3.5-3.5M4 12l3.5 3.5M20 12l-3.5-3.5M20 12l-3.5 3.5';
const outl = (d, rot) => '<g transform="rotate(' + (rot || 0) + ' 12 12)"><path d="' + d + '" fill="none" stroke="#000" stroke-width="4.2" stroke-linecap="round" stroke-linejoin="round"/><path d="' + d + '" fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></g>';
const CUR = {
  1: [4, 2.5, '<path d="M4 2.5v17l4.5-4.3 3 6.6 3.1-1.4-2.9-6.5h6.3z" fill="#fff" stroke="#000" stroke-width="1.3" stroke-linejoin="round"/>'],
  2: [12, 12, outl('M9 3.5h6M12 3.5v17M9 20.5h6')],
  3: [12, 12, '<circle cx="12" cy="12" r="7" fill="none" stroke="#000" stroke-width="4.5"/><circle class="cw" cx="12" cy="12" r="7" fill="none" stroke="#0a84ff" stroke-width="2.6" stroke-dasharray="15 30" stroke-linecap="round"/>'],
  4: [12, 12, outl('M12 4v16M4 12h16')],
  5: [12, 12, outl(DBL, 45)], 6: [12, 12, outl(DBL, -45)], 7: [12, 12, outl(DBL, 0)], 8: [12, 12, outl(DBL, 90)],
  9: [12, 12, outl(DBL, 0) + outl(DBL, 90)],
  10: [12, 12, '<circle cx="12" cy="12" r="7.5" fill="none" stroke="#000" stroke-width="4.5"/><path d="M6.7 6.7l10.6 10.6" stroke="#000" stroke-width="4.5"/><circle cx="12" cy="12" r="7.5" fill="none" stroke="#ff453a" stroke-width="2.4"/><path d="M6.7 6.7l10.6 10.6" stroke="#ff453a" stroke-width="2.4"/>'],
  11: [10.2, 2.5, '<path d="M8.6 3.6a1.6 1.6 0 0 1 3.2 0v6.6l.9-.2a1.6 1.6 0 0 1 1.9 1.1l.9-.2a1.6 1.6 0 0 1 1.9 1.2l.8-.1a1.6 1.6 0 0 1 1.8 1.5v3.4a5.6 5.6 0 0 1-5.6 5.6h-1.6a5.2 5.2 0 0 1-4.2-2.1L4.1 15a1.6 1.6 0 0 1 2.5-2l2 1.9z" fill="#fff" stroke="#000" stroke-width="1.2" stroke-linejoin="round"/>']
};
let curShape = -1;
function setShape(s) {
  if (s === curShape) return;
  curShape = s;
  if (s <= 0) return;
  const c = CUR[s] || CUR[1];
  curEl.innerHTML = '<svg viewBox="0 0 24 24">' + c[2] + '</svg>';
  curEl.style.left = -c[0] + 'px'; curEl.style.top = -c[1] + 'px';
}
function placeCursor() {
  if (!cpos || curShape <= 0 || S.mode !== 'screen' || (!cur && !bg)) { curEl.style.opacity = 0; return; }
  const p = toScreen(cpos[0], cpos[1]);
  if (p[0] < -2 || p[1] < -2 || p[0] > bw + 2 || p[1] > bh + 2) { curEl.style.opacity = 0; return; }
  curEl.style.opacity = 1;
  curEl.style.transform = 'translate3d(' + p[0] + 'px,' + p[1] + 'px,0)';
}
function onCursor(d) {
  const p = d.split(','), x = +p[1], y = +p[2], sh = p.length > 3 ? +p[3] : 1;
  cpos = x < 0 ? null : [x / 10000, y / 10000];
  setShape(x < 0 ? 0 : sh);
  autoFollow(); placeCursor();
}
function autoFollow() {
  if (view.z <= 1.02 || !cpos || vgest) return;
  const p = toScreen(cpos[0], cpos[1]), mx = bw * 0.07, my = bh * 0.07;
  let dx = 0, dy = 0;
  if (p[0] < mx) dx = mx - p[0]; else if (p[0] > bw - mx) dx = bw - mx - p[0];
  if (p[1] < my) dy = my - p[1]; else if (p[1] > bh - my) dy = bh - my - p[1];
  if (dx || dy) panBy([dx, dy]);
}
let vt = 0, lastView = '';
function viewChanged() { clearTimeout(vt); vt = setTimeout(sendView, 90); }
function sendView() {
  if (S.mode !== 'screen') return;
  const a = toNorm(0, 0), b = toNorm(bw, bh);
  let r = [clamp(a[0], 0, 1), clamp(a[1], 0, 1), clamp(b[0], 0, 1), clamp(b[1], 0, 1)];
  if (view.z > 1.02) {
    const mx = (r[2] - r[0]) * 0.08, my = (r[3] - r[1]) * 0.08;
    r = [Math.max(0, r[0] - mx), Math.max(0, r[1] - my), Math.min(1, r[2] + mx), Math.min(1, r[3] + my)];
  } else r = [0, 0, 1, 1];
  const s = 'v,' + r.map(v => Math.round(v * 10000)).join(',');
  if (s !== lastView) { lastView = s; send(s); }
}
function onFrame(buf) {
  if (decoding) { if (pending) send('f'); pending = buf; return; }
  decode(buf);
}
async function decode(buf) {
  decoding = true;
  try {
    const dv = new DataView(buf);
    const r = [dv.getUint16(2) / 65535, dv.getUint16(4) / 65535, dv.getUint16(6) / 65535, dv.getUint16(8) / 65535];
    const bmp = await createImageBitmap(new Blob([new Uint8Array(buf, 16)], { type: 'image/jpeg' }));
    if (S.mode !== 'screen') bmp.close();
    else {
      const full = r[0] < 0.005 && r[1] < 0.005 && r[2] > 0.995 && r[3] > 0.995;
      const old = cur;
      cur = { bmp, r };
      if (full) { if (bg && bg !== old) bg.bmp.close(); bg = cur; }
      if (old && old !== bg) old.bmp.close();
      fcount++;
      if (!vmsgHint) hideMsg();
      dirty();
    }
  } catch (e) {}
  send('f');
  decoding = false;
  if (pending) { const p = pending; pending = null; decode(p); }
}
function dropFrames() {
  if (cur && cur !== bg) cur.bmp.close();
  if (bg) bg.bmp.close();
  cur = bg = null; dirty();
}
let vmsgHint = false, hintT = 0;
function showMsg(html, isHint, spin) { const m = $('vmsg'); m.innerHTML = (spin ? '<div class="spin"></div>' : '') + '<div class="vmc">' + html + '</div>'; m.className = isHint ? 'hint' : ''; m.hidden = false; vmsgHint = !!isHint; }
function hideMsg() { $('vmsg').hidden = true; vmsgHint = false; }
function onInfo(js) {
  try { INFO = JSON.parse(js); } catch (e) { return; }
  S.mon = INFO.mon; save();
  checkAddr();
  buildMonitors(); drawMedia();
  if (S.mode === 'screen' && !INFO.ok)
    showMsg(R('needpkg') + (INFO.why ? '<br><small>(' + INFO.why + ')</small>' : ''));
  layout();
}
function buildMonitors() {
  const box = $('sg-mon'), ms = INFO.mons || [];
  $('row-mon').hidden = ms.length < 2;
  box.innerHTML = '';
  ms.forEach((m, i) => {
    const b = document.createElement('button');
    b.textContent = (i + 1) + (m.p ? t(' (ana)') : '');
    if (i === INFO.mon) b.className = 'sel';
    b.addEventListener('click', () => { S.mon = i; save(); send('n,' + i); dropFrames(); resetView(); });
    box.appendChild(b);
  });
  $('foot').textContent = ms.map((m, i) => t('Monitör ') + (i + 1) + ': ' + m.w + '×' + m.h + (m.p ? t(' (ana)') : '')).join(' · ') +
    (INFO.be ? t(' · Yakalama: ') + INFO.be : '');
}

/* ---------- mode ---------- */
let streaming = false;
function startStream() {
  if (!online) return;
  if (!INFO.ok) { onInfo(JSON.stringify(INFO)); return; }
  const q = QUALITY[S.quality] || QUALITY[1];
  send('n,' + S.mon); send('q,' + q.join(',')); lastView = ''; sendView(); send('s,1');
  streaming = true;
  if (!cur && !bg) showMsg(t('Görüntü bekleniyor…'), false, true);
}
function stopStream() { if (streaming) send('s,0'); streaming = false; dropFrames(); hideMsg(); }
let swT = 0;
function tabs() { $$('#modeseg button').forEach((b, i) => { const on = b.dataset.m === S.mode; b.classList.toggle('sel', on); if (on) $('modeseg').style.setProperty('--i', i); }); }
function setMode(m) {
  if (m === 'player' && kbActive()) document.activeElement.blur();
  S.mode = m; save();
  tabs(); closeSheets();
  app.classList.add('sw'); clearTimeout(swT); swT = setTimeout(() => app.classList.remove('sw'), 200);
  layout();
  const de = document.documentElement;
  if (m === 'screen') {
    startStream(); wake(true); firstHint(); tbWake();
    try { const f = de.requestFullscreen || de.webkitRequestFullscreen; if (f && !document.fullscreenElement) f.call(de).catch?.(() => {}); } catch (e) {}
  } else {
    cancelFwd(); stopStream(); wake(false);
    try { if (document.fullscreenElement) document.exitFullscreen(); } catch (e) {}
  }
  pill();
}
function firstHint() {
  if (S.vhint >= 2) return;
  S.vhint++; save();
  setTimeout(() => {
    if (S.mode !== 'screen') return;
    showMsg(R(S.vstyle === 'direct' ? 'hdirect' : 'hpointer'), true);
    clearTimeout(hintT); hintT = setTimeout(hideMsg, 5000);
  }, 500);
}
let rotT = 0;
function rotHint() {
  const el = $('rot');
  if (S.mode !== 'screen' || mqL.matches || (S.rot || 0) >= 3) { el.classList.remove('on'); return; }
  if (el.classList.contains('on')) return;
  S.rot = (S.rot || 0) + 1; save();
  el.classList.add('on'); clearTimeout(rotT); rotT = setTimeout(() => el.classList.remove('on'), 3500);
}
$$('#modeseg button').forEach(b => b.addEventListener('click', () => { setMode(b.dataset.m); haptic(); }));
let wl = null;
async function wake(on) {
  try {
    if (on && !wl && navigator.wakeLock) { wl = await navigator.wakeLock.request('screen'); wl.addEventListener('release', () => { wl = null; }); }
    else if (!on && wl) { const w = wl; wl = null; await w.release(); }
  } catch (e) {}
}

/* ---------- layout ---------- */
const mqL = matchMedia('(orientation: landscape)');
function layout() {
  const land = mqL.matches, scr = S.mode === 'screen';
  app.classList.toggle('land', land); app.classList.toggle('port', !land); app.classList.toggle('screen', scr); app.classList.toggle('player', S.mode === 'player');
  app.classList.toggle('nr', window.orientation === -90);   // notch on the right: toolbar goes left
  fitArt();
  measure();
  rotHint();
}
if (mqL.addEventListener) mqL.addEventListener('change', layout); else mqL.addListener(layout);
window.addEventListener('resize', layout);
if (window.ResizeObserver) new ResizeObserver(measure).observe(vbox);

/* ---------- mouse math ---------- */
let rx = 0, ry = 0, wx = 0, wy = 0, inert = 0, lastTap = null;
function move(dx, dy) {
  const f = S.sens * (1 + Math.min(Math.hypot(dx, dy), 40) * 0.05);
  rx += dx * f; ry += dy * f;
  const ix = Math.trunc(rx), iy = Math.trunc(ry);
  if (ix || iy) { rx -= ix; ry -= iy; send('m,' + ix + ',' + iy); }
}
function wheel(dx, dy) {
  if (Math.abs(dx) > Math.abs(dy) * 1.5) dy = 0; else dx = 0;
  const k = S.scroll * (S.natural ? 1 : -1);
  wy += dy * k; wx -= dx * k;
  const iy = Math.trunc(wy), ix = Math.trunc(wx);
  if (iy || ix) { wy -= iy; wx -= ix; send('w,' + iy + ',' + ix); }
}
function sendAbs(n) { send('a,' + Math.round(n[0] * 10000) + ',' + Math.round(n[1] * 10000)); cpos = n; if (curShape <= 0) setShape(1); placeCursor(); }
function stopInertia() { if (inert) cancelAnimationFrame(inert); inert = 0; }
function startInertia(v, lt) {
  if (now() - lt > 70 || Math.hypot(v[0], v[1]) < 0.35) return;
  const iv = v.slice(); let t = now();
  const step = () => {
    const n = now(), dt = Math.min(n - t, 40); t = n;
    const k = Math.pow(0.9955, dt); iv[0] *= k; iv[1] *= k;
    if (Math.hypot(iv[0], iv[1]) < 0.04) { inert = 0; return; }
    wheel(iv[0] * dt, iv[1] * dt);
    inert = requestAnimationFrame(step);
  };
  inert = requestAnimationFrame(step);
}

/* ---------- real touches on the PC (like a touch monitor) ---------- */
const fwd = new Map();   // touch.identifier -> { slot, n }
const ent = (k, v) => k + ':' + v.slot + ':' + Math.round(v.n[0] * 10000) + ':' + Math.round(v.n[1] * 10000);
const fwdSend = l => { if (l.length) send('T,' + l.join(';')); };
function freeSlot() {
  const used = new Set(); fwd.forEach(v => used.add(v.slot));
  for (let i = 0; i < 10; i++) if (!used.has(i)) return i;
  return -1;
}
function cancelFwd() { const l = []; fwd.forEach(v => l.push(ent('c', v))); fwd.clear(); fwdSend(l); }
let touchAct = 0;
// Keep a touch alive while the finger is still, but cancel it after 2.5 s without any touch event (iOS
// may have missed reporting the lift), so it doesn't stay pressed on the PC.
setInterval(() => {
  if (!fwd.size) return;
  if (now() - touchAct > 2500) { cancelFwd(); return; }
  const l = []; fwd.forEach(v => l.push(ent('m', v))); fwdSend(l);
}, 400);
// On every touch event, drop fingers that are no longer on the screen
function reconcile(e) {
  touchAct = now();
  if (!fwd.size) return;
  const alive = new Set();
  for (let i = 0; i < e.touches.length; i++) alive.add(e.touches[i].identifier);
  const l = [];
  fwd.forEach((v, id) => { if (!alive.has(id)) { l.push(ent('u', v)); fwd.delete(id); } });
  fwdSend(l);
}
['touchstart', 'touchmove', 'touchend', 'touchcancel'].forEach(t => document.addEventListener(t, reconcile, { passive: true }));
document.addEventListener('visibilitychange', () => { if (document.hidden) cancelFwd(); });

/* ---------- touch surface (shared by touchpad and live screen) ---------- */
function surface(el, ring, isVideo) {
  const last = new Map(), pool = [];
  let g = null, rect = null;
  const pt = t => [t.clientX - rect.left, t.clientY - rect.top];
  const two = tt => { const a = pt(tt[0]), b = pt(tt[1]); return { c: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], d: Math.hypot(a[0] - b[0], a[1] - b[1]) }; };
  const normPt = p => { const n = toNorm(p[0], p[1]); return [clamp(n[0], 0, 0.9999), clamp(n[1], 0, 0.9999)]; };
  function dots(tt) {
    const show = !isVideo || (g && g.ts && !g.intercept);
    for (let i = 0; i < 3; i++) {
      let d = pool[i];
      if (!d) { d = document.createElement('div'); d.className = 'dotf'; el.appendChild(d); pool.push(d); }
      if (show && i < tt.length) { const p = pt(tt[i]); d.style.transform = 'translate3d(' + p[0] + 'px,' + p[1] + 'px,0)'; d.style.opacity = 1; }
      else d.style.opacity = 0;
    }
  }
  function ringAt(p, cls) {
    ring.className = 'ring'; void ring.offsetWidth;
    ring.style.transform = 'translate3d(' + p[0] + 'px,' + p[1] + 'px,0)'; ring.className = 'ring ' + cls;
  }
  const ringOff = () => { if (!/tap/.test(ring.className)) ring.className = 'ring'; };
  function vel(dx, dy) {
    const n = now(), dt = Math.max(4, n - g.lt); g.lt = n;
    g.vel = [g.vel[0] * 0.5 + dx / dt * 0.5, g.vel[1] * 0.5 + dy / dt * 0.5];
  }
  el.addEventListener('touchstart', e => {
    e.preventDefault();
    stopInertia();
    if (isVideo) tbIdle();
    const tt = e.targetTouches;
    if (!g) {
      rect = el.getBoundingClientRect();
      const p = pt(e.changedTouches[0]);
      const direct = isVideo && S.vstyle === 'direct';
      g = { t0: now(), max: 0, dist: 0, live: false, armed: false, drag: false, p0: p, two: null, scroll: false,
            vel: [0, 0], lt: now(), pdx: 0, pdy: 0, direct, zoomed: false, ts: direct && !!INFO.touch, intercept: false };
      rx = ry = 0;
      if (!g.ts) {
        if (direct) {
          let n = normPt(p);
          if (lastTap && now() - lastTap.t < 450 && Math.hypot(p[0] - lastTap.p[0], p[1] - lastTap.p[1]) < 30) n = lastTap.n;
          g.n0 = n;
        }
        const gg = g;
        gg.timer = setTimeout(() => {
          if (g === gg && gg.max === 1 && !gg.live) { gg.armed = true; if (gg.direct) sendAbs(gg.n0); haptic(); ringAt(gg.p0, 'armed'); }
        }, 600);
        ringAt(p, 'charge');
      }
    }
    for (const t of e.changedTouches) last.set(t.identifier, pt(t));
    g.max = Math.max(g.max, tt.length);
    if (g.ts && !g.intercept && tt.length < 2) {
      const l = [];
      for (const t of e.changedTouches) {
        const slot = freeSlot(); if (slot < 0) continue;
        const v = { slot, n: normPt(pt(t)) }; fwd.set(t.identifier, v); l.push(ent('d', v));
      }
      fwdSend(l);
    }
    if (tt.length >= 2) {
      if (g.ts && !g.intercept) { g.intercept = true; cancelFwd(); }   // two fingers: zoom / move around on the phone
      clearTimeout(g.timer); ringOff();
      const s = two(tt);
      g.two = { c0: s.c, d0: s.d, c: s.c, d: s.d, mode: g.two ? g.two.mode : null, moved: g.two ? g.two.moved : 0 };
      if (isVideo) vgest = true;
    }
    dots(tt);
  }, opt);
  el.addEventListener('touchmove', e => {
    e.preventDefault();
    if (!g) return;
    const tt = e.targetTouches;
    dots(tt);
    if (g.ts && !g.intercept) {
      const l = [];
      for (const t of e.changedTouches) { const v = fwd.get(t.identifier); if (v) { v.n = normPt(pt(t)); l.push(ent('m', v)); } }
      fwdSend(l);
      return;
    }
    if (tt.length === 1 && g.max === 1 && !g.ts) {
      const t = tt[0], p = last.get(t.identifier);
      if (!p) return;
      const q = pt(t), dx = q[0] - p[0], dy = q[1] - p[1];
      last.set(t.identifier, q);
      g.dist += Math.abs(dx) + Math.abs(dy);
      if (!g.live) {
        g.pdx += dx; g.pdy += dy;
        if (g.dist <= TAP) return;
        g.live = true;
        if (!g.armed) { clearTimeout(g.timer); ringOff(); }
      }
      if (g.direct) {
        if (g.armed) {
          if (!g.drag) { g.drag = true; send('b,l,1'); }
          sendAbs(normPt(q));
          ring.style.transform = 'translate3d(' + q[0] + 'px,' + q[1] + 'px,0)';
        } else {
          if (!g.scroll) { g.scroll = true; sendAbs(g.n0); vel(g.pdx, g.pdy); wheel(g.pdx, g.pdy); }
          else { vel(dx, dy); wheel(dx, dy); }
        }
      } else {
        if (g.armed && !g.drag) { g.drag = true; send('b,l,1'); }
        if (g.pdx || g.pdy) { const a = g.pdx, b = g.pdy; g.pdx = g.pdy = 0; move(a, b); }
        else move(dx, dy);
        if (g.drag) ring.style.transform = 'translate3d(' + q[0] + 'px,' + q[1] + 'px,0)';
      }
    } else if (tt.length >= 2 && g.two) {
      const s = two(tt), T = g.two;
      const dc = [s.c[0] - T.c[0], s.c[1] - T.c[1]];
      T.moved += Math.abs(dc[0]) + Math.abs(dc[1]) + Math.abs(s.d - T.d);
      if (!T.mode) {
        const dd0 = Math.abs(s.d - T.d0), dc0 = Math.hypot(s.c[0] - T.c0[0], s.c[1] - T.c0[1]);
        if (isVideo && dd0 > 18 && dd0 > dc0 * 0.6) T.mode = 'pinch';
        else if (dc0 > 10) T.mode = (isVideo && g.direct && view.z > 1.02) ? 'pan' : 'scroll';
      }
      if (T.mode === 'pinch') { zoomAt(s.c, s.d / (T.d || s.d)); panBy(dc); g.zoomed = true; }
      else if (T.mode === 'pan') { panBy(dc); g.zoomed = true; }
      else if (T.mode === 'scroll') {
        if (!g.scroll && isVideo) sendAbs(normPt(s.c));   // the wheel goes to the window under the fingers
        g.scroll = true; vel(dc[0], dc[1]); wheel(dc[0], dc[1]);
      }
      T.c = s.c; T.d = s.d;
    }
  }, opt);
  function end(e, cancel) {
    e.preventDefault();
    for (const t of e.changedTouches) last.delete(t.identifier);
    if (!g) return;
    const tt = e.targetTouches;
    if (g.ts && !g.intercept) {
      const l = [];
      for (const t of e.changedTouches) { const v = fwd.get(t.identifier); if (v) { fwd.delete(t.identifier); l.push(ent(cancel ? 'c' : 'u', v)); } }
      fwdSend(l);
      if (!tt.length) g = null;
      dots(tt);
      return;
    }
    dots(tt);
    if (tt.length >= 2) { const s = two(tt); g.two.c = s.c; g.two.d = s.d; return; }
    if (tt.length === 1) { if (g.two) { const s = pt(tt[0]); g.two.c = s; g.two.d = 0; } return; }
    clearTimeout(g.timer);
    const dt = now() - g.t0;
    if (g.ts) {
      if (!cancel && dt < 320 && g.max === 2 && g.two && g.two.moved < 18) { sendAbs(normPt(g.p0)); send('c,r'); haptic(); }
      if (!cancel && g.scroll && S.inertia) startInertia(g.vel, g.lt);
    } else if (g.drag) { send('b,l,0'); ring.className = 'ring'; }
    else if (!cancel) {
      if (g.armed && !g.live) { send('c,r'); ring.className = 'ring'; }
      else if (dt < 320 && (g.max === 1 ? g.dist <= TAP * 1.5 : (!g.two || g.two.moved < 18))) {
        if (g.direct) sendAbs(g.n0);
        if (g.max === 1) {
          send('c,l');
          if (g.direct) { lastTap = { t: now(), p: g.p0, n: g.n0 }; ringAt(g.p0, 'tap'); } else ring.className = 'ring';
        } else { send(g.max === 2 ? 'c,r' : 'c,m'); ring.className = 'ring'; }
        haptic();
      } else ring.className = 'ring';
      if (g.scroll && S.inertia) startInertia(g.vel, g.lt);
    } else ring.className = 'ring';
    if (isVideo) { vgest = false; if (g.zoomed) { clearTimeout(vt); sendView(); } }
    g = null;
  }
  el.addEventListener('touchend', e => end(e, false), opt);
  el.addEventListener('touchcancel', e => end(e, true), opt);
}
surface($('pad'), $('pring'), false);
$('pad').addEventListener('touchstart', () => $('pad').classList.add('used'), { passive: true });   // the help text goes away on the first touch
surface(vbox, $('vring'), true);
const zc = $('zchip');
zc.addEventListener('touchstart', e => e.stopPropagation(), { passive: true });
zc.addEventListener('touchend', e => { e.preventDefault(); e.stopPropagation(); resetView(); haptic(); }, opt);
zc.addEventListener('click', resetView);

/* ---------- Ctrl / Alt / Shift: applied to the next key ---------- */
const mods = new Set(), modBtns = $$('[data-mod]');
function takeMods() {
  const m = [...mods].join('+');
  if (mods.size) { mods.clear(); modBtns.forEach(b => b.classList.remove('act')); }
  return m;
}
modBtns.forEach(b => b.addEventListener('touchstart', e => {
  e.preventDefault(); haptic();
  const m = b.dataset.mod;
  if (mods.has(m)) { mods.delete(m); b.classList.remove('act'); } else { mods.add(m); b.classList.add('act'); }
}, opt));

/* ---------- keys that can be held down ---------- */
function hold(el, down, up, repeat) {
  let t1 = 0, t2 = 0;
  el.addEventListener('touchstart', e => {
    e.preventDefault(); el.classList.add('on'); haptic(); down();
    if (repeat) t1 = setTimeout(() => { t2 = setInterval(down, 55); }, 380);
  }, opt);
  const stop = e => { e.preventDefault(); el.classList.remove('on'); clearTimeout(t1); clearInterval(t2); if (up) up(); };
  el.addEventListener('touchend', stop, opt);
  el.addEventListener('touchcancel', stop, opt);
}
$$('#keys [data-k], #deck [data-k], #skeys [data-k]').forEach(b => hold(b, () => {
  if (b.dataset.k === 'back' && !mods.size && dropLast()) raw('k,,back');
  else send('k,' + takeMods() + ',' + b.dataset.k);
}, null, b.hasAttribute('data-r')));
hold($('lb'), () => send('b,l,1'), () => send('b,l,0'));
hold($('rb'), () => send('b,r,1'), () => send('b,r,0'));

/* ---------- keyboard ---------- */
const BASE = '\u200B'.repeat(8);   // invisible padding: keeps the field non-empty so Backspace is caught
let composing = false, lastKbTouch = 0;
function resetTxt() { txt.value = BASE; try { txt.setSelectionRange(BASE.length, BASE.length); } catch (e) {} }
function onText() {
  const v = txt.value, o = BASE;
  let p = 0; while (p < o.length && p < v.length && o[p] === v[p]) p++;
  let s = 0; while (s < o.length - p && s < v.length - p && o[o.length - 1 - s] === v[v.length - 1 - s]) s++;
  const removed = o.length - p - s;
  const added = v.slice(p, v.length - s).replace(/\u200B/g, '').replace(/[\u2018\u2019]/g, "'").replace(/[\u201C\u201D]/g, '"');
  for (let i = 0; i < removed; i++) send('k,' + takeMods() + ',back');
  if (added) {
    if (mods.size) { for (const ch of added) send('k,' + takeMods() + ',' + ch); }
    else send('t,' + added);
  }
  resetTxt();
}
txt.addEventListener('compositionstart', () => { composing = true; });
txt.addEventListener('compositionend', () => { composing = false; onText(); });
txt.addEventListener('input', e => { if (!composing && !e.isComposing) onText(); });
txt.addEventListener('keydown', e => {
  if (e.key === 'Enter' || e.keyCode === 13) { e.preventDefault(); send('k,' + takeMods() + ',enter'); }
});

/* ---------- typing with autocorrect ----------
   The text stays in the field so the iPhone can correct it. On every change the common start with the old text is
   found, the rest is deleted on the PC and typed again (the PC caret is always at the end of the text). */
const ZW = '\u200B'.repeat(8), FILL = ZW + ' ';   // padding: catches Backspace when empty; the space acts as a word boundary
let bodyC = '', compC = false, entT = 0;
const segm = window.Intl && Intl.Segmenter ? new Intl.Segmenter() : null;
const units = s => segm ? Array.from(segm.segment(s), x => x.segment) : Array.from(s);
const clean = s => s.replace(/[\u200B\uFFFC]/g, '').replace(/\u00A0/g, ' ').replace(/[\u2018\u2019]/g, "'").replace(/[\u201C\u201D]/g, '"').normalize('NFC');
function setC(b) {
  bodyC = b;
  if (txc.value !== FILL + b) { txc.value = FILL + b; try { txc.setSelectionRange(txc.value.length, txc.value.length); } catch (e) {} }
  $('tph1').classList.toggle('has', !!b);
}
function resetC() { if (bodyC || txc.value !== FILL) setC(''); }
function dropLast() { if (!bodyC) return false; setC(units(bodyC).slice(0, -1).join('')); return true; }
function flushEnter() { if (!entT) return; clearTimeout(entT); entT = 0; raw('k,,enter'); resetC(); }
function onC() {
  if (!online) { resetC(); return; }              // typed while disconnected, never reached the PC: don't track it
  const v = txc.value, old = bodyC;
  let lost = 0, body;
  if (v.startsWith(FILL)) body = clean(v.slice(FILL.length));
  else if (old) body = clean(v).replace(/^ /, '');   // select all + delete/type
  else if (v === ZW + '. ') body = ' ';              // iOS double space -> period, caused by the space in the padding
  else {
    let p = 0; while (p < FILL.length && v[p] === FILL[p]) p++;
    lost = Math.min(8, FILL.length - p); body = clean(v.slice(p));
  }
  const a = units(old), b = units(body);
  let p = 0; while (p < a.length && p < b.length && a[p] === b[p]) p++;
  const back = lost || a.length - p, add = b.slice(p).join('');
  if (!back && !add) { if (body !== old || !v.startsWith(FILL)) setC(body); return; }
  if (entT && !back) {                              // new letter after Enter: send Enter first
    flushEnter(); raw('t,' + add); setC(add); return;
  }
  if (mods.size) {
    if (back) raw('k,' + takeMods() + ',back');
    else for (const ch of add) raw('k,' + takeMods() + ',' + ch);
    setC(''); return;
  }
  if (back && add) raw('R,' + back + ',' + add);
  else if (add) raw('t,' + add);
  else for (let i = 0; i < back; i++) raw('k,,back');
  if (entT) { flushEnter(); return; }               // the correction that came with Enter has been applied
  bodyC = body; $('tph1').classList.toggle('has', !!body);
  if (!v.startsWith(FILL)) setC(body);
  else if (body.length > 400 && body.endsWith(' ')) setC(body.slice(body.indexOf(' ', body.length - 120) + 1));
}
txc.addEventListener('compositionstart', () => { compC = true; });
txc.addEventListener('compositionend', () => { compC = false; onC(); });
txc.addEventListener('input', e => { if (!compC && !e.isComposing) onC(); });
txc.addEventListener('keydown', e => {
  if (e.key !== 'Enter' && e.keyCode !== 13) return;
  if (compC || e.isComposing) return;
  e.preventDefault();
  if (mods.size) { send('k,' + takeMods() + ',enter'); return; }
  flushEnter();
  entT = setTimeout(flushEnter, 40);                // if iOS corrects the last word on Enter, that goes first
});
const kbBtns = [$('kb'), document.querySelector('#ltb [data-act=kb]'), $('skb'), $('tbx')];
let swapping = false;
[txt, txc].forEach(el => {
  el.addEventListener('focus', () => {
    composing = compC = false;
    if (el === txt) resetTxt(); else setC('');
    app.classList.add('typing'); kbBtns.forEach(b => b.classList.add('on'));
  });
  el.addEventListener('blur', () => {
    if (swapping) return;
    app.classList.remove('typing'); kbBtns.forEach(b => b.classList.remove('on'));
  });
});
function openKb() {   // the field must be visible before focus: iOS may not autocorrect an invisible field
  app.classList.toggle('corr', S.corr); app.classList.add('typing');
  if (S.corr) { setC(''); txc.focus({ preventScroll: true }); } else { resetTxt(); txt.focus({ preventScroll: true }); }
}
function toggleKb() { if (kbActive()) document.activeElement.blur(); else { closeSheets(); openKb(); } }
function toggleCorr() {
  S.corr = !S.corr; save();
  swapping = true; app.classList.add('corr'); (S.corr ? txc : txt).focus({ preventScroll: true }); swapping = false;
  app.classList.toggle('corr', S.corr);
}
let lastAcb = 0;
$('acb').addEventListener('touchstart', e => e.preventDefault(), opt);
$('acb').addEventListener('touchend', e => { e.preventDefault(); lastAcb = Date.now(); toggleCorr(); }, opt);
$('acb').addEventListener('mousedown', e => e.preventDefault());
$('acb').addEventListener('click', () => { if (Date.now() - lastAcb > 700) toggleCorr(); });
kbBtns.forEach(b => {
  b.addEventListener('touchend', e => { e.preventDefault(); lastKbTouch = Date.now(); toggleKb(); }, opt);
  b.addEventListener('click', () => { if (Date.now() - lastKbTouch > 700) toggleKb(); });
});

/* ---------- player ---------- */
const pbar = $('pbar'), pvs = $('pvs'), part = $('part');
let NP = null, npAt = 0, npHold = null, npDrag = null, npSt = null, artSrc = '';
const hms = ms => {
  const s = Math.max(0, Math.floor(ms / 1000)), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0');
};
const setIc = (b, n) => { if (b.dataset.cur !== n) { b.dataset.cur = n; icon(b.querySelector('i'), n); } };
function npPos() {
  const b = npHold && now() < npHold.end ? npHold : { pos: NP.pos, at: npAt };   // new position requested: show it until the PC confirms
  return clamp(b.pos + (NP.st ? (now() - b.at) * NP.rate : 0), 0, NP.dur || Infinity);
}
function onMedia(js) {
  let n; try { n = JSON.parse(js); } catch (e) { return; }
  if (!n || !NP || n.t !== NP.t || n.id !== NP.id) { npHold = npSt = null; if (npDrag !== null) { npDrag = null; pbar.classList.remove('on'); } }
  if (n && npSt && now() < npSt.end) n.st = npSt.st;      // don't flip the button back and forth while the PC handles play/pause
  NP = n; npAt = now(); drawMedia();
}
function fitArt() {   // fit the cover without distorting it (small covers are scaled up too)
  if (S.mode !== 'player' || part.hidden || !part.naturalWidth) return;
  const b = $('pab'), r = part.naturalWidth / part.naturalHeight, W = b.clientWidth, H = b.clientHeight;
  let w = Math.min(W, H * r), h = w / r;
  if (w > W * .85) { w = W; h = Math.min(H, W / r); }      // when it almost fits, align its edges with the title
  part.style.width = Math.floor(w) + 'px'; part.style.height = Math.floor(h) + 'px';
}
function noArt(yes) { part.hidden = yes; $('pno').hidden = !yes; $('pbg').classList.toggle('on', !yes); }
part.addEventListener('load', () => { noArt(false); $('pbg').style.backgroundImage = 'url("' + part.src + '")'; fitArt(); });
part.addEventListener('error', () => noArt(true));
if (window.ResizeObserver) new ResizeObserver(fitArt).observe($('pab'));
function drawMedia() {
  const n = NP;
  $('player').classList.toggle('empty', !n);
  $('pt').textContent = n ? n.t : t('Şu an bir şey çalmıyor');
  $('pa').textContent = n ? [n.a, n.al !== n.t && n.al !== n.a ? n.al : '', n.app !== n.t ? n.app : ''].filter(Boolean).join(' · ')
    : t(INFO.mw === 'pkg' ? "PC'de ek paket kurulu değil. PC Remote penceresindeki Oynatıcı satırına bak." : "PC'de bir video ya da müzik başlat, burada çıkar.");
  $('pa').style.whiteSpace = n ? '' : 'normal';
  const src = n && n.art ? '/art?k=' + encodeURIComponent(KEY) + '&v=' + n.art : '';
  if (src !== artSrc) { artSrc = src; if (src) part.src = src; else { part.removeAttribute('src'); noArt(true); } }
  const sk = !!(n && n.sk);
  $('psk').hidden = $('pbk').hidden = $('pfw').hidden = !sk;
  $('ppv').disabled = !!n && !n.pv; $('pnx').disabled = !!n && !n.nx;      // with nothing playing, the media key is sent
  setIc($('pp'), n && n.st ? 'pa' : 'pl');
  const sh = $('psh'), rp = $('prp');
  sh.hidden = !n || n.sh == null; sh.classList.toggle('ac', !!(n && n.sh));
  rp.hidden = !n || n.rp == null; rp.classList.toggle('ac', !!(n && n.rp)); rp.dataset.n = n && n.rp === 1 ? '1' : '';
  $('prt').hidden = !n || !n.rs; $('pks').classList.toggle('five', !$('prt').hidden); if (n && n.rs) $('prt').querySelector('b').textContent = String(+n.rate.toFixed(2)) + '×';
  const box = $('psrc'), many = !!n && n.src && n.src.length > 1, sig = many ? JSON.stringify([n.id, n.src]) : '';
  box.hidden = !many;
  if (box.dataset.sig !== sig) {
    box.dataset.sig = sig; box.textContent = '';
    if (many) n.src.forEach(s => {
      const b = document.createElement('button'); b.className = 'chip' + (s[0] === n.id ? ' sel' : '') + (s[2] ? ' run' : ''); b.textContent = s[1] || '?';
      b.addEventListener('click', () => { haptic(); send('P,src,' + s[0]); }); box.appendChild(b);
    });
  }
  tickMedia();
}
function tickMedia() {
  if (!NP || !NP.sk || S.mode !== 'player' || document.hidden) return;
  const drag = npDrag !== null, p = drag ? npDrag : npPos(), f = NP.dur ? p / NP.dur * 100 : 0;
  pbar.querySelector('.fi').style.width = pbar.querySelector('.do').style.left = f + '%';
  $('p0').textContent = hms(p); $('p1').textContent = S.total ? hms(NP.dur) : '−' + hms(NP.dur - p);
  const e = new Date(Date.now() + (NP.dur - p) / (NP.rate || 1));
  $('pend').textContent = t('Bitiş ') + String(e.getHours()).padStart(2, '0') + ':' + String(e.getMinutes()).padStart(2, '0');
  if (drag) { const w = pbar.clientWidth; $('pbub').textContent = hms(p); $('pbub').style.left = clamp(f / 100 * w, 34, w - 34) + 'px'; }
}
setInterval(tickMedia, 250);
$('p1').addEventListener('click', () => { S.total = !S.total; save(); tickMedia(); });
function seek(ms) {
  if (!NP || !NP.sk) return;
  ms = Math.round(clamp(ms, 0, Math.max(0, NP.dur - 500)));
  npHold = { pos: ms, at: now(), end: now() + 1800 };
  send('P,seek,' + ms); tickMedia();
}
hold($('pp'), () => {
  if (!NP) { send('k,,play'); return; }
  send('P,play'); NP.pos = npPos(); npAt = now(); npHold = null; NP.st = NP.st ? 0 : 1; npSt = { st: NP.st, end: now() + 800 }; drawMedia();
});
hold($('ppv'), () => send(NP ? 'P,prev' : 'k,,prev')); hold($('pnx'), () => send(NP ? 'P,next' : 'k,,next'));
hold($('pbk'), () => { if (NP) seek(npPos() - 10000); }); hold($('pfw'), () => { if (NP) seek(npPos() + 10000); });
hold($('psh'), () => { if (!NP) return; NP.sh = NP.sh ? 0 : 1; send('P,shuffle,' + NP.sh); drawMedia(); });
hold($('prp'), () => { if (!NP) return; NP.rp = { 0: 2, 2: 1, 1: 0 }[NP.rp]; send('P,repeat,' + NP.rp); drawMedia(); });   // off -> all -> one
hold($('prt'), () => {
  if (!NP) return;
  const R_ = [1, 1.25, 1.5, 2, 0.75], i = R_.findIndex(x => Math.abs(x - NP.rate) < 0.01);
  NP.pos = npPos(); npAt = now(); NP.rate = R_[(i + 1) % R_.length]; send('P,rate,' + NP.rate); drawMedia();
});
$$('[data-pk]').forEach(b => hold(b, () => send('k,,' + b.dataset.pk)));
hold($('pout'), () => send('k,win+ctrl,v'));
const frac = (el, x) => { const r = el.getBoundingClientRect(); return clamp((x - r.left) / r.width, 0, 1); };
pbar.addEventListener('touchstart', e => { e.preventDefault(); if (!NP || !NP.sk) return; haptic(); pbar.classList.add('on'); npDrag = frac(pbar, e.touches[0].clientX) * NP.dur; tickMedia(); }, opt);
pbar.addEventListener('touchmove', e => { e.preventDefault(); if (npDrag === null || !NP) return; npDrag = frac(pbar, e.touches[0].clientX) * NP.dur; tickMedia(); }, opt);
pbar.addEventListener('touchend', e => { e.preventDefault(); pbar.classList.remove('on'); if (npDrag === null) return; const p = npDrag; npDrag = null; seek(p); }, opt);
pbar.addEventListener('touchcancel', () => { pbar.classList.remove('on'); npDrag = null; tickMedia(); });

/* volume: doesn't jump on touch, it changes by how far the finger slides (no sudden loud sound) */
let VOL = null, volHold = 0, vDrag = null, vSent = 0, vT = 0;
function onVol(js) {
  let v; try { v = JSON.parse(js); } catch (e) { return; }
  if (vDrag || now() < volHold) { if (v && VOL) VOL.d = v.d; return; }
  VOL = v; drawVol();
}
function drawVol() {
  $('pvl').classList.toggle('off', !VOL);
  const v = VOL ? VOL.v : 0, off = !VOL || VOL.m || !v;
  pvs.querySelector('.fi').style.width = pvs.querySelector('.do').style.left = v + '%';
  pvs.style.opacity = VOL && VOL.m ? .45 : 1;
  $('pvn').textContent = !VOL ? '–' : S.lang === 'en' ? v + '%' : '%' + v;
  $('pvd').textContent = VOL ? VOL.d : '';
  setIc($('pmu'), off ? 'mut' : v < 50 ? 'vdown' : 'vup');
}
function sendVol(force) {
  clearTimeout(vT);
  const d = 45 - (now() - vSent);
  if (d > 0 && !force) { vT = setTimeout(sendVol, d); return; }
  vSent = now(); volHold = now() + 700; raw('V,' + VOL.v);
}
pvs.addEventListener('touchstart', e => { e.preventDefault(); if (!VOL) return; vDrag = { x: e.touches[0].clientX, v: VOL.v }; pvs.classList.add('on'); haptic(); }, opt);
pvs.addEventListener('touchmove', e => {
  e.preventDefault(); if (!vDrag || !VOL) return;
  const v = Math.round(clamp(vDrag.v + (e.touches[0].clientX - vDrag.x) / pvs.clientWidth * 100, 0, 100));
  if (v === VOL.v) return;
  if (VOL.m && v > VOL.v) { VOL.m = 0; raw('V,m0'); }
  VOL.v = v; drawVol(); sendVol();
}, opt);
const vEnd = e => { e.preventDefault(); pvs.classList.remove('on'); if (vDrag && VOL && vDrag.v !== VOL.v) sendVol(true); vDrag = null; };
pvs.addEventListener('touchend', vEnd, opt); pvs.addEventListener('touchcancel', vEnd, opt);
hold($('pmu'), () => { if (!VOL) return; VOL.m = VOL.m ? 0 : 1; volHold = now() + 700; raw('V,m' + VOL.m); drawVol(); });

/* ---------- bottom sheets ---------- */
const scrim = $('scrim');
function openSheet(id) { closeSheets(); if (kbActive()) document.activeElement.blur(); $(id).classList.add('open'); scrim.classList.add('on'); }
function closeSheets() { $$('.sheet.open').forEach(s => s.classList.remove('open')); scrim.classList.remove('on'); }
scrim.addEventListener('click', closeSheets);
$$('[data-close]').forEach(b => b.addEventListener('click', closeSheets));
$$('.sheet').forEach(sh => {
  let y0 = null;
  const gr = sh.querySelector('.grab');
  gr.addEventListener('touchstart', e => { y0 = e.touches[0].clientY; }, { passive: true });
  gr.addEventListener('touchmove', e => { if (y0 !== null && e.touches[0].clientY - y0 > 50) { y0 = null; closeSheets(); } }, { passive: true });
});
$('morebtn').addEventListener('touchstart', e => { e.preventDefault(); haptic(); openSheet('sh-more'); }, opt);
$('gear').addEventListener('click', () => openSheet('sh-set'));
$$('[data-sc]').forEach(b => b.addEventListener('click', () => {
  const i = b.dataset.sc.indexOf(',');
  send('k,' + b.dataset.sc.slice(0, i) + ',' + b.dataset.sc.slice(i + 1));
  haptic(); b.classList.add('on'); setTimeout(() => b.classList.remove('on'), 140);
  if (!b.hasAttribute('data-keep')) setTimeout(closeSheets, 120);
}));
$('taSend').addEventListener('click', () => {
  const v = $('ta').value;
  if (v) send('t,' + v);
  if ($('taEnter').checked) send('k,,enter');
  $('ta').value = ''; haptic();
});

/* ---------- screen mode toolbar ---------- */
const ltb = $('ltb');
let tbT = 0;
function tbWake() { ltb.classList.remove('idle'); clearTimeout(tbT); tbT = setTimeout(tbIdle, 3000); }
function tbIdle() { clearTimeout(tbT); ltb.classList.add('idle'); }
ltb.addEventListener('touchstart', tbWake, { passive: true });
function vsIcon() { const d = S.vstyle === 'direct'; icon(document.querySelector('#ltb [data-act=vs] i'), d ? 'hand' : 'ptr'); $('vsl').textContent = t(d ? 'Dokunmatik' : 'İmleç'); }
$$('#ltb [data-act]').forEach(b => {
  const a = b.dataset.act;
  if (a === 'kb') return;
  b.addEventListener('click', () => {
    haptic(); tbWake();
    if (a === 'more') openSheet('sh-more');
    else if (a === 'set') openSheet('sh-set');
    else if (a === 'pad') setMode('pad');
    else if (a === 'vs') {
      S.vstyle = S.vstyle === 'direct' ? 'pointer' : 'direct'; save(); syncSettings();
      showMsg(R(S.vstyle === 'direct' ? 'vsdirect' : 'vspointer'), true);
      clearTimeout(hintT); hintT = setTimeout(hideMsg, 1400);
    }
  });
});

/* ---------- settings ---------- */
function segBind(id, get, set) {
  const box = $(id);
  const sync = () => box.querySelectorAll('button').forEach(b => b.classList.toggle('sel', b.dataset.v === String(get())));
  box.querySelectorAll('button').forEach(b => b.addEventListener('click', () => { set(b.dataset.v); sync(); haptic(); }));
  return sync;
}
const syncQ = segBind('sg-q', () => S.quality, v => {
  S.quality = +v; save();
  if (S.mode === 'screen') send('q,' + QUALITY[S.quality].join(','));
});
const syncVs = segBind('sg-vs', () => S.vstyle, v => { S.vstyle = v; save(); vsIcon(); });
const syncLang = segBind('sg-lang', () => S.lang, v => { S.lang = v; save(); applyLang(); buildMonitors(); pill(); drawMedia(); drawVol(); vsIcon(); });
const sens = $('sens'), scr = $('scr');
const rng = el => el.style.setProperty('--f', (el.value - el.min) / (el.max - el.min) * 100 + '%');
function syncSettings() {
  syncQ(); syncVs(); syncLang(); vsIcon();
  sens.value = S.sens; scr.value = S.scroll;
  rng(sens); rng(scr);
  $('v-sens').textContent = (+S.sens).toFixed(1); $('v-scr').textContent = (+S.scroll).toFixed(1);
  $('nat').checked = S.natural; $('ine').checked = S.inertia; $('hap').checked = S.haptic; showAddr();
}
sens.addEventListener('input', () => { S.sens = +sens.value; rng(sens); $('v-sens').textContent = S.sens.toFixed(1); save(); });
scr.addEventListener('input', () => { S.scroll = +scr.value; rng(scr); $('v-scr').textContent = S.scroll.toFixed(1); save(); });
$('nat').addEventListener('change', e => { S.natural = e.target.checked; save(); });
$('ine').addEventListener('change', e => { S.inertia = e.target.checked; save(); });
$('hap').addEventListener('change', e => { S.haptic = e.target.checked; save(); });

/* ---------- fit the screen when the keyboard opens ---------- */
const vv = window.visualViewport;
function fit() {
  if (!vv) return;
  const kbo = vv.height < window.innerHeight * 0.8;
  app.classList.toggle('kbo', kbo);
  if (kbo) {   // keyboard open: fit into the visible area
    app.style.bottom = 'auto';
    app.style.height = vv.height + 'px';
    app.style.transform = 'translateY(' + vv.offsetTop + 'px)';
  } else {     // normally full screen (no gap at the bottom in the home screen app)
    app.style.bottom = ''; app.style.height = ''; app.style.transform = '';
  }
  layout();
}
if (vv) { vv.addEventListener('resize', fit); vv.addEventListener('scroll', fit); }
document.addEventListener('gesturestart', e => e.preventDefault());
document.addEventListener('dblclick', e => e.preventDefault());

/* ---------- permanent address: PCNAME.local instead of the IP ----------
   The phone first checks that the name really reaches this PC; if not (some routers block it) it stays on the IP. */
const isApp = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches || matchMedia('(display-mode: fullscreen)').matches;
const isIp = /^\d+\.\d+\.\d+\.\d+$/.test(location.hostname) && !/^127\./.test(location.hostname);
let addrDone = false;
function showAddr() {
  $('faddr').textContent = t('Adres: ') + location.hostname + (/\.local$/.test(location.hostname) ? t(' (kalıcı)') : isIp ? t(' (değişebilir)') : '');
}
async function checkAddr() {
  if (addrDone || !isIp || !INFO.host || !INFO.id) return;
  addrDone = true;
  const base = 'http://' + INFO.host + (location.port ? ':' + location.port : ''), ac = new AbortController(), tm = setTimeout(() => ac.abort(), 5000);
  try {
    const r = await fetch(base + '/_id', { signal: ac.signal, cache: 'no-store' });
    if ((await r.text()) !== INFO.id) return;
  } catch (e) { return; } finally { clearTimeout(tm); }
  if (!isApp) location.replace(base + '/?k=' + encodeURIComponent(KEY));
  else if (!S.permHint) {
    $('inst').querySelector('[data-rich]').dataset.rich = 'perm'; applyLang();
    $('inst').hidden = false; $('instx').onclick = () => { $('inst').hidden = true; S.permHint = true; save(); };
  }
}

/* ---------- home screen app (no address bar) ---------- */
{
  const ml = document.createElement('link'); ml.rel = 'manifest'; ml.href = '/manifest.webmanifest?k=' + encodeURIComponent(KEY);
  document.head.appendChild(ml);
  const standalone = isApp;
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (ios && !standalone && !S.noInst) {
    $('inst').hidden = false;
    $('instx').addEventListener('click', () => { $('inst').hidden = true; S.noInst = true; save(); });
  }
}

/* ---------- start ---------- */
applyLang();
syncSettings(); drawMedia(); drawVol();
tabs();
layout(); if (vv) fit();
pill();
connect();
if (S.mode === 'screen') { wake(true); }
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
