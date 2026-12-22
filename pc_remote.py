#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PC Remote - iPhone'u ayni Wi-Fi uzerinden Windows PC'ye touchpad + klavye + canli ekran yapar.

Calistir:   python pc_remote.py          (baska port icin: python pc_remote.py 9000)
Touchpad/klavye icin ek paket gerekmez. Canli ekran icin ilk acilista
dxcam + opencv-python kurmayi teklif eder (Enter = kur).
"""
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
DEBUG = "--debug" in _ARGS            # python pc_remote.py --debug : PC'ye giden her girdiyi yazdirir
PORT = next((int(a) for a in _ARGS if a.isdigit()), 8765)
FROZEN = getattr(sys, "frozen", False)     # .exe olarak mi calisiyor
HERE = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))


def _data_dir():
    """Ayarlar/anahtar .exe'nin yaninda degil, kullanicinin uygulama verisi klasorunde durur."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "PC Remote")
    else:
        d = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config"), "pc-remote")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        return HERE
    # eski surumler dosyalari .exe'nin yanina yaziyordu: tasi (anahtar ayni kalir, telefondaki link bozulmaz)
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
APP_VERSION = "1.7"
IS_WIN = os.name == "nt"
MAX_INFLIGHT = 2          # telefona ayni anda giden en fazla kare (gecikme birikmesin)

# --------------------------------------------------------------------------
#  Dil (PC tarafi): Turkce / English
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
    "telefondan touchpad, klavye ve ekran": "touchpad, keyboard & screen from your phone",
    "Bağlı": "Connected", "Bağlı değil": "Not connected", "iPhone kamerasıyla okut": "Scan with your iPhone camera",
    "sonra Share → Add to Home Screen": "then Share → Add to Home Screen", "Kopyala": "Copy", "Kopyalandı": "Copied",
    "Telefon": "Phone", "Canlı ekran": "Live screen", "Dokunmatik": "Touch",
    "kapalı — paketler kurulu değil": "off — packages not installed", "hazır (test)": "ready (test)",
    "hazır (DXGI, hızlı)": "ready (DXGI, fast)", "hazır (GDI)": "ready (GDI)", "kuruluyor…": "installing…",
    "hazır": "ready", "fare ile taklit": "mouse emulation", "Kur": "Install", "Olaylar": "Events", "ayrıntılı": "detailed",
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


# Konsola yazma ayri is parcaciginda: pencerede metin secerken sunucu donmasin.
_log_q = queue.Queue()


class T_:
    """Cevrilebilir kayit metni: her gosterildiginde o anki dile cevrilir."""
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


CLIENTS = {}          # telefon IP -> acik baglanti sayisi (arayuzde gosterilir)
UI_Q = queue.Queue()  # pencereye komutlar ("show" vb.)


# --------------------------------------------------------------------------
#  Ekran modu icin opsiyonel paketler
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
        SCREEN_WHY = "opencv-python kurulu değil"
        return
    if IS_WIN:
        try:
            import dxcam as _dx
            dxcam = _dx
        except Exception:
            dxcam = None


def ensure_screen_deps():
    load_screen_libs()
    if not IS_WIN or FROZEN:          # .exe icinde paketler zaten gomulu
        return
    missing = []
    if cv2 is None:
        missing.append("opencv-python")
    if dxcam is None:
        missing.append("dxcam")
    if not missing or os.path.exists(NOINSTALL_FILE):
        return
    print("\n  Canlı ekran modu için şu paketler gerekiyor: " + ", ".join(missing))
    try:
        ans = input("  Şimdi kurulsun mu? [Enter = evet / h = hayır]: ").strip().lower()
    except EOFError:
        ans = "h"
    if ans in ("h", "n", "hayir", "hayır", "no"):
        try:
            with open(NOINSTALL_FILE, "w", encoding="utf-8") as f:
                f.write("Bu dosyayi silersen kurulum sorusu tekrar gelir.\n")
        except OSError:
            pass
        return
    rc = subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade"] + missing)
    if rc != 0:
        print("  Kurulum başarısız oldu; touchpad/klavye yine çalışır.")
    importlib.invalidate_caches()
    load_screen_libs()


# --------------------------------------------------------------------------
#  Fare / klavye / ekran (Windows)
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
            """Son n karakteri sil, s yaz. Hepsi tek SendInput'ta: araya baska girdi giremez.
            Once bir 'x' yazilir: adres cubugu gibi yerlerin secili ekledigi tamamlama metnini
            o ezer; yoksa ilk Backspace harfi degil o metni silerdi."""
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

    # --- monitorler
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

    # --- GDI yakalama (yedek yol)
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
            bmi.bmiHeader.biHeight = -self.h       # ust-alt sirali
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bits = ctypes.c_void_p()
            self.bmp = gdi32.CreateDIBSection(self.mdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            if not self.bmp or not bits.value:
                raise OSError("CreateDIBSection başarısız")
            gdi32.SelectObject(self.mdc, self.bmp)
            buf = (ctypes.c_ubyte * (self.w * self.h * 4)).from_address(bits.value)
            self.arr = np.frombuffer(buf, dtype=np.uint8).reshape(self.h, self.w, 4)

        def grab(self):
            if not gdi32.BitBlt(self.mdc, 0, 0, self.w, self.h, self.sdc, self.l, self.t,
                                0x00CC0020 | 0x40000000):   # SRCCOPY | CAPTUREBLT
                raise OSError("BitBlt başarısız")
            return cv2.cvtColor(self.arr, cv2.COLOR_BGRA2BGR)

    # --- DXGI yakalama (hizli yol, dxcam)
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
                    raise RuntimeError("bu ekran DXGI çıkışlarıyla eşleşmedi")
                self.cam = dxcam.create(device_idx=t[0], output_idx=t[1], output_color="BGR")
            if self.cam is None:
                raise RuntimeError("dxcam.create boş döndü")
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
                raise RuntimeError("DXGI çözünürlüğü ekranla uyuşmadı")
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
                k32.SetConsoleMode(h, mode.value | 0x0004)   # renkli cikti (QR)
            k32.SetConsoleTitleW("PC Remote")
        except Exception:
            pass

    # --- gercek dokunmatik girdi (Windows 8+ InjectTouchInput)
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
        """items: [(pointerId, x, y, flags)] -> (ok, hata_kodu)"""
        arr = (POINTER_TOUCH_INFO * len(items))()
        for i, (pid, x, y, fl) in enumerate(items):
            t = arr[i]
            t.pointerInfo.pointerType = 2                               # PT_TOUCH
            t.pointerInfo.pointerId = pid
            t.pointerInfo.pointerFlags = fl
            t.pointerInfo.ptPixelLocation.x = x
            t.pointerInfo.ptPixelLocation.y = y
            t.touchMask = 0x7                                           # alan | yon | basinc
            t.rcContact.left, t.rcContact.top, t.rcContact.right, t.rcContact.bottom = x - 2, y - 2, x + 2, y + 2
            t.orientation = 90
            t.pressure = 32000
        err = 0
        for _ in range(40):
            if user32.InjectTouchInput(len(items), arr):
                return True, 0
            err = ctypes.get_last_error()
            if err != 21:                                               # ERROR_NOT_READY -> tekrar dene
                break
            time.sleep(0.001)
        return False, err

    # --- imlec gorunur mu, hangi sekil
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
        shape = CURSOR_SHAPES.get(ci.hCursor or 0, 1) if ci.flags & 1 else 0   # 0 = gizli (dokunurken Windows gizler)
        return ci.ptScreenPos.x, ci.ptScreenPos.y, shape

else:
    # ---- Windows disi: test icin sahte giris + sahte ekran ----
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
#  Dokunmatik ekran: telefondaki parmaklar PC'ye gercek dokunus olarak gider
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
        self.c = {}        # pointerId -> [x, y, son_istemci_zamani, anahtar, update_gitti_mi]
        self.keys = {}     # (baglanti, telefondaki_slot) -> pointerId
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
                    self.c[pid] = [x, y, now, key, False, None, None]   # ..., son gonderilen x, y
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
                # Windows: parmak kalkmadan once ayni noktada en az bir UPDATE karesi gitmis olmali
                self._frame({p: P_DOWN for p in downs})
                downs = []
            touched = {p: P_DOWN for p in downs}
            touched.update(ends)
            if touched or moved:
                self._frame(touched)

    def release(self, owner):
        """Baglanti kopunca o telefonun parmaklarini iptal et (takili dokunus kalmasin)."""
        evs = [("c", slot, 0, 0) for (o, slot) in list(self.keys) if o == owner]
        if evs:
            self.apply(owner, evs)

    def _frame(self, touched):
        # Her karede masaustundeki TUM aktif dokunuslar bulunmali; degismeyenler UPDATE olarak gider.
        # Parmak kalkarken (UP) Windows'a en son gonderilen konum kullanilmali.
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
            # Windows'ta basili kalmis olabilecek her dokunusu son bilinen yerinde iptal et
            clean = [(pid, ct[5], ct[6], P_CANCEL) for pid, ct in sorted(self.c.items()) if ct[5] is not None]
            if clean:
                touch_inject(clean)
            ended = list(self.c)
        for pid in ended:
            ct = self.c.pop(pid, None)
            if ct:
                self.keys.pop(ct[3], None)

    def _keepalive(self):
        # Parmak hareketsizken de kare gonder (basili tutma iptal olmasin); telefondan haber
        # kesilen dokunuslari 1.5 sn sonra iptal et (telefon kilitlenirse PC'de takili kalmasin).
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
#  Ekran yakalama merkezi: her monitor icin tek yakalayici, izleyiciler paylasir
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
    """Gorunur bolgeyi kirp, telefona uygun boyuta indir, JPEG yap."""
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
        if k >= 2:   # once tam sayi oranla hizli kucult (INTER_AREA hizli yol), sonra ince ayar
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
#  Baglanti durumu
# --------------------------------------------------------------------------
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
             "touch": bool(TOUCH and TOUCH.ok),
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
    """Telefondan gelen tek mesaji isler; cevap (bytes) ya da None dondurur."""
    c = msg[:1]
    try:
        if c == "f":                                    # kare alindi
            with conn.cv:
                conn.inflight = max(0, conn.inflight - 1)
                conn.cv.notify_all()
            return None
        if c == "m":
            _, x, y = msg.split(",")
            INJ.move(_clamp(int(x), -3000, 3000), _clamp(int(y), -3000, 3000))
            return conn.cursor_msg(True) if conn.streaming else b""
        if c == "a":                                    # mutlak konum (ekrana dokunma)
            _, x, y = msg.split(",")
            m = conn.mon
            INJ.set_pos(m["l"] + _clamp(int(x), 0, 9999) * m["w"] // 10000,
                        m["t"] + _clamp(int(y), 0, 9999) * m["h"] // 10000)
            return conn.cursor_msg(True) if conn.streaming else b""
        if c == "T":                                    # dokunmatik: "T,d:slot:x:y;m:...;u:..."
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
#  HTTP + WebSocket sunucusu (sadece standart kutuphane)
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
ICON_ICO = base64.b64decode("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")   # .exe ikonu (exe_yap.bat buradan yazar)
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

    def _reply(self, code, body, ctype="text/html; charset=utf-8"):
        body = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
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
        if u.path in ("/_show", "/_hello", "/_quit"):   # ayni PC'de ikinci kez acilinca
            if not (ok and self.client_address[0] == "127.0.0.1"):
                return self._reply(403, "forbidden", "text/plain")
            if u.path == "/_show":
                UI_Q.put("show")
            elif u.path == "/_quit":
                UI_Q.put("quit")
            return self._reply(200, APP_VERSION, "text/plain")
        if u.path in ("/icon.png", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
            return self._reply(200, ICON_PNG, "image/png")
        if u.path == "/manifest.webmanifest":
            if not ok:
                return self._reply(403, "forbidden", "text/plain")
            man = {"name": "PC Remote", "short_name": "PC Remote", "start_url": "/?k=" + KEY, "scope": "/",
                   "display": "standalone", "background_color": "#0a0a0c", "theme_color": "#0a0a0c",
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
                    # Her mesaja minik cevap: telefonun TCP'si ACK beklerken mesaj biriktirmesin.
                    if reply is not None:
                        conn.send(reply)
        except (OSError, ValueError, struct.error):
            pass
        finally:
            conn.close()
            if TOUCH is not None:
                TOUCH.release(id(conn))
            for b in list(conn.held):                # baglanti koparsa basili tus kalmasin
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
#  QR kod (ek paket olmadan; byte modu, M seviyesi, surum 1-6)
# --------------------------------------------------------------------------
_ECC_M = [0, 10, 16, 26, 18, 24, 16]      # blok basina hata duzeltme kelimesi
_BLK_M = [0, 1, 1, 1, 2, 2, 4]            # blok sayisi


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
    # --- veri bitleri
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
    # --- hata duzeltme + bloklari harmanla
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
    # --- matris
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
        d = (0 << 3) | mask                       # M seviyesi = 00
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
        apply(m)                                  # geri al
    apply(best)
    format_bits(best)
    return mod


def qr_text(text, border=2):
    """QR'i yarim blok karakterlerle konsola cizer (siyah zemin ustune beyaz)."""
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
#  Baslatma: masaustu penceresi (varsayilan) ya da konsol (--console)
# --------------------------------------------------------------------------
def start_server():
    try:
        srv = Server(("0.0.0.0", PORT), Handler)
    except OSError as e:
        return None, str(e)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, None


def screen_status():
    if cv2 is None:
        return False, L("kapalı — paketler kurulu değil")
    if not IS_WIN:
        return True, L("hazır (test)")
    return True, L("hazır (DXGI, hızlı)") if dxcam is not None else L("hazır (GDI)")


# --- Windows acilisinda baslat (kayit defteri, sadece bu kullanici)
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
    """Windows 10/11: baslik cubugunu pencereyle ayni renge boya (beyaz bar olmasin)."""
    if not IS_WIN:
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        dwm = ctypes.windll.dwmapi
        one = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(one), 4)            # koyu mod (Win10 20H1+)
        cref = lambda h: ctypes.c_int(int(h[5:7], 16) << 16 | int(h[3:5], 16) << 8 | int(h[1:3], 16))
        for attr, col in ((35, bg_hex), (34, bg_hex), (36, fg_hex)):         # baslik, kenar, yazi rengi (Win11)
            c = cref(col)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(c), 4)
    except Exception:
        pass


def _make_tray(cmd):
    """Saat yanindaki tepsi ikonu. pystray yoksa None (o zaman carpi programi kapatir)."""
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

    # Sakin palet: yumusak koyu zemin, adacayi yesili, kirik beyaz
    BG, CARD, LINE = "#1d201e", "#252926", "#30352f"
    TX, MUTE, FAINT = "#e8e6df", "#9a9d93", "#6b6f66"
    SAGE, SAGE_SOFT, INK, ROSE = "#a9c9a4", "#b9d4b2", "#1d201e", "#d9a3a0"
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
    MONO = next((f for f in ("Cascadia Mono", "Consolas", "DejaVu Sans Mono") if f in fams), "TkFixedFont")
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
    ui = {}                      # dil degisince yeniden kurulan arayuz parcalari
    history = []                 # olay kaydi (yeniden kurulunca korunur)
    installing = [False]
    auto = tk.BooleanVar(value=autostart_get())
    dbg = tk.BooleanVar(value=DEBUG)

    def rrect(c, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return c.create_polygon(pts, smooth=True, **kw)

    def pill_button(parent, text, cmd, bg_parent, fill=CARD, fg=TX, hover="#2e332f", width_of=None):
        f = (SANS, 10)
        meas = tk.font.Font(root, font=f)
        w = px(14) * 2 + max(meas.measure(t) for t in ([text] + (width_of or [])))
        h = px(32)
        c = tk.Canvas(parent, width=w, height=h, bg=bg_parent, highlightthickness=0, cursor="hand2")
        shape = rrect(c, 1, 1, w - 1, h - 1, h // 2, fill=fill, outline="")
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
            rrect(c, 1, 1, w - 1, h - 1, h // 2, fill=SAGE if on else "#3a3f39", outline="")
            r = h // 2 - px(3)
            cx = w - h // 2 - 1 if on else h // 2 + 1
            c.create_oval(cx - r, h // 2 - r, cx + r, h // 2 + r, fill=INK if on else "#c9c7bf", outline="")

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
            box.insert("end", item[0] + render(parts).strip() + "\n")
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
        b = ui["rows"]["scr"][0].__dict__.get("btn")
        if b:
            b.pack_forget()

        def job():
            rc = subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade", "dxcam", "opencv-python",
                                  "pystray", "pillow"], creationflags=0x08000000 if IS_WIN else 0)
            importlib.invalidate_caches()
            load_screen_libs()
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
        wrap = tk.Frame(root, bg=BG, padx=px(22), pady=px(20))
        wrap.pack(fill="both", expand=True)
        ui["wrap"] = wrap

        # --- ust: logo, ad, baglanti hapi
        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x")
        if icon is not None:
            small = icon.subsample(5 if sc < 1.4 else 4)
            tk.Label(head, image=small, bg=BG).pack(side="left")
            head.small = small
        tt = tk.Frame(head, bg=BG)
        tt.pack(side="left", padx=(px(11), 0))
        tk.Label(tt, text="PC Remote", bg=BG, fg=TX, font=(DISP, 15, "bold")).pack(anchor="w")
        tk.Label(tt, text=L("telefondan touchpad, klavye ve ekran"), bg=BG, fg=MUTE, font=(SANS, 9)).pack(anchor="w")
        f10 = tk.font.Font(root, font=(SANS, 10, "bold"))
        sw_, sh_ = px(40) + max(f10.measure(L("Bağlı değil")), f10.measure(L("Bağlı"))), px(30)
        st = tk.Canvas(head, width=sw_, height=sh_, bg=BG, highlightthickness=0)
        st.pack(side="right")
        dr = px(4)
        ui["st"] = (st, rrect(st, 1, 1, sw_ - 1, sh_ - 1, sh_ // 2, fill=CARD, outline=""),
                    st.create_oval(px(14) - dr, sh_ // 2 - dr, px(14) + dr, sh_ // 2 + dr, fill=FAINT, outline=""),
                    st.create_text(px(26), sh_ // 2, text=L("Bağlı değil"), anchor="w", fill=MUTE, font=(SANS, 10)))
        ui["st_on"] = None

        # --- QR karti
        m = qr_matrix(url)
        n = len(m)
        cell = max(4, px(212) // n)
        qside = cell * n
        pad = px(22)
        cw = max(qside + 2 * pad, px(356))
        ch = qside + 2 * pad + px(52)
        qc = tk.Canvas(wrap, width=cw, height=ch, bg=BG, highlightthickness=0)
        qc.pack(pady=(px(18), px(14)))
        rrect(qc, 0, 0, cw, ch, px(22), fill=SAGE_SOFT, outline="")
        ox = (cw - qside) // 2
        rrect(qc, ox - px(10), pad - px(10), ox + qside + px(10), pad + qside + px(10), px(12), fill="#f3f1ea", outline="")
        for y in range(n):
            for x in range(n):
                if m[y][x]:
                    qc.create_rectangle(ox + x * cell, pad + y * cell, ox + (x + 1) * cell, pad + (y + 1) * cell,
                                        fill=INK, width=0)
        qc.create_text(cw // 2, pad + qside + px(26), text=L("iPhone kamerasıyla okut"), fill=INK, font=(DISP, 11, "bold"))
        qc.create_text(cw // 2, pad + qside + px(45), text=L("sonra Share → Add to Home Screen"), fill="#46573f", font=(SANS, 9))

        # --- link
        lr = tk.Frame(wrap, bg=CARD, padx=px(14), pady=px(10))
        lr.pack(fill="x")
        tk.Label(lr, text=url.replace("http://", ""), bg=CARD, fg=MUTE, font=(MONO, 9)).pack(side="left")
        ui["cbtn"] = pill_button(lr, L("Kopyala"), copy, CARD, fill="#323831", fg=TX, hover="#3b423a",
                                 width_of=[L("Kopyalandı")])
        ui["cbtn"].pack(side="right")

        # --- durum
        rows = {}
        stf = tk.Frame(wrap, bg=BG)
        stf.pack(fill="x", pady=(px(14), px(4)))
        for key, title in (("dev", L("Telefon")), ("scr", L("Canlı ekran")), ("tch", L("Dokunmatik"))):
            r = tk.Frame(stf, bg=BG)
            r.pack(fill="x", pady=px(4))
            tk.Label(r, text=title, bg=BG, fg=MUTE, font=(SANS, 10)).pack(side="left")
            v = tk.Label(r, text="", bg=BG, fg=TX, font=(SANS, 10))
            v.pack(side="right")
            rows[key] = (r, v)
        ui["rows"] = rows
        if not screen_status()[0] and not FROZEN and IS_WIN and not installing[0]:
            b = pill_button(rows["scr"][0], L("Kur"), install_libs, BG, fill=SAGE, fg=INK, hover=SAGE_SOFT)
            b.pack(side="right", padx=(px(10), 0))
            rows["scr"][0].btn = b
        tk.Frame(wrap, bg=LINE, height=1).pack(fill="x", pady=(px(8), px(10)))

        # --- olaylar
        lh = tk.Frame(wrap, bg=BG)
        lh.pack(fill="x", pady=(0, px(4)))
        tk.Label(lh, text=L("Olaylar"), bg=BG, fg=MUTE, font=(SANS, 10)).pack(side="left")
        switch(lh, dbg, set_dbg).pack(side="right")
        tk.Label(lh, text=L("ayrıntılı"), bg=BG, fg=FAINT, font=(SANS, 9)).pack(side="right", padx=(0, px(8)))
        box = tk.Text(wrap, height=6, bg=BG, fg="#b7b9b0", font=(MONO, 8), bd=0, highlightthickness=0,
                      wrap="word", padx=0, pady=px(2))
        box.pack(fill="both", expand=True)
        box.insert("end", "".join(t + render(p).strip() + "\n" for t, p in history))
        box.see("end")
        box.config(state="disabled")
        ui["log"] = box
        tk.Frame(wrap, bg=LINE, height=1).pack(fill="x", pady=(px(8), px(12)))

        # --- alt: baslangic, dil, cikis
        foot = tk.Frame(wrap, bg=BG)
        foot.pack(fill="x")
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
                     font=(SANS, 8)).pack(anchor="w", pady=(px(10), 0))
        refresh()

    def breathe():
        st = ui.get("st")
        if st and ui.get("st_on") and st[0].winfo_exists():
            t = (1 - math.cos(time.time() * 2 * math.pi / 3.2)) / 2      # 3.2 sn'lik yumusak dalga
            st[0].itemconfig(st[1], fill=mix("#2b3a2a", "#34483a", t))
            st[0].itemconfig(st[2], fill=mix(SAGE, "#d8ead2", t))
        root.after(60, breathe)

    def refresh():
        peers = [p for p, k in CLIENTS.items() if k > 0]
        on = bool(peers)
        st = ui.get("st")
        if st and ui.get("st_on") != on:
            ui["st_on"] = on
            if on:
                st[0].itemconfig(st[3], text=L("Bağlı"), fill=SAGE_SOFT, font=(SANS, 10, "bold"))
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
            rows["tch"][1].config(text=L("hazır") if t_ok else L("fare ile taklit"), fg=SAGE if t_ok else MUTE)
        if tray:
            try:
                tray.title = "PC Remote — " + (L("bağlı: ") + ", ".join(peers) if peers else L("bağlı değil"))
            except Exception:
                pass

    # --- tepsi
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
    if not ("--min" in _ARGS and tray):          # Windows acilisinda dogrudan tepside basla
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
    """Program zaten aciksa: ayni surumse onun penceresini one getir (False = biz cikalim).
    Eski bir surumse onu kapat, yerine biz acilalim (True)."""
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
    if IS_WIN and FROZEN:    # cok eski surum (_quit bilmiyor): ayni adli diger kopyalari kapat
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
        print(f"Port {PORT} açılamadı ({err}). Program zaten açık olabilir.")
        input("Kapatmak için Enter...")
        return
    ips = lan_ips()
    url = f"http://{ips[0]}:{PORT}/?k={KEY}"
    print()
    try:
        print(qr_text(url))
    except Exception:
        pass
    print("  PC Remote çalışıyor")
    print("  iPhone kamerasıyla QR'ı okut, çıkan linke dokun. Ya da linki elle aç:\n")
    print(f"     {url}\n")
    if copy_to_clipboard(url):
        print("  (Link panoya da kopyalandı.)")
    print("  Canlı ekran: " + screen_status()[1])
    print("  Dokunmatik ekran: " + ("hazır" if TOUCH.ok else "yok (fare ile taklit edilecek)"))
    print("  Kapatmak için bu pencereyi kapat.\n", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def main():
    global TOUCH
    if "--write-icon" in _ARGS:          # exe_yap.bat: guncel logoyu .ico olarak yaz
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
    if IS_WIN and FROZEN:                # Explorer'a "ikonlar degisti" de (eski logo onbellekte kalmasin)
        try:
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x1000, None, None)
        except Exception:
            pass
    load_screen_libs()
    TOUCH = TouchInjector()
    run_gui()


# --------------------------------------------------------------------------
#  Telefon arayuzu
# --------------------------------------------------------------------------
BAD_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>PC Remote</title></head>
<body style="background:#0a0a0c;color:#ddd;font:17px -apple-system,sans-serif;padding:24px">
<h3>Link eksik ya da yanlış</h3><p>PC'deki PC Remote penceresindeki QR'ı okut ya da oradaki linki aynen aç
(sonundaki <b>?k=...</b> kısmı dahil).</p></body></html>"""

PAGE = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="PC Remote">
<meta name="theme-color" content="#0a0a0c">
<link rel="apple-touch-icon" sizes="180x180" href="/icon.png?v=1.6">
<link rel="icon" type="image/png" href="/icon.png?v=1.6">
<title>PC Remote</title>
<style>
:root{--bg:#0a0a0c;--s1:#141418;--s2:#1d1d22;--s3:#2b2b32;--line:rgba(255,255,255,.07);--tx:#f2f2f7;--tx2:#8d8d96;
  --ac:#0a84ff;--warn:#ff9f0a;--ok:#30d158;--bad:#ff453a}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
*:not(input):not(textarea){-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
html,body{margin:0;height:100%;background:var(--bg);color:var(--tx);overflow:hidden;overscroll-behavior:none;
  font:15px/1.25 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif}
[hidden]{display:none!important}
button{font:inherit;color:inherit;border:0;background:none;padding:0;margin:0;touch-action:manipulation;cursor:pointer}
svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;display:block}
i[data-ic]{display:grid;place-items:center}

#app{position:fixed;inset:0;display:grid;gap:8px;
  padding:calc(env(safe-area-inset-top) + 6px) calc(env(safe-area-inset-right) + 10px) calc(env(safe-area-inset-bottom) + 8px) calc(env(safe-area-inset-left) + 10px);
  grid-template-columns:minmax(0,1fr);grid-template-rows:auto auto auto minmax(0,1fr) auto;
  grid-template-areas:"top" "video" "keys" "pad" "btns"}
/* dikeyde duzeni asagi kaydir, ekranda ortala (ust bar basparmaga yakin olsun) */
#app.port:not(.screen):not(.kbo){padding-top:calc(env(safe-area-inset-top) + 46px);padding-bottom:calc(env(safe-area-inset-bottom) + 20px)}
#app.kbo{padding-bottom:6px}
#top{grid-area:top}#vbox{grid-area:video}#keys{grid-area:keys}#pad{grid-area:pad}#btns{grid-area:btns}
#app:not(.screen) #vbox{display:none}
#ltb{display:none}
#app.land:not(.screen){grid-template-columns:minmax(300px,44%) minmax(0,1fr);grid-template-rows:auto auto minmax(0,1fr) auto;
  grid-template-areas:"top pad" "keys pad" ". pad" "btns pad"}
/* ekran modu: her yonde tam ekran */
#app.screen{display:block;padding:0}
#app.screen>#top,#app.screen>#keys,#app.screen>#pad,#app.screen>#btns{display:none}
#app.screen #vbox{position:absolute;inset:0;border-radius:0;border:0}
#app.screen #ltb{display:flex}
#app.screen.kbo #ltb{display:none}
#app.screen.kbo #skeys{display:grid}
#app.screen.kbo.land #vbox{bottom:52px}
#app.screen.kbo.port #vbox{bottom:98px}

/* ust cubuk */
#top{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:8px}
#pill{display:flex;align-items:center;gap:6px;height:34px;padding:0 11px;border-radius:999px;background:var(--s1);
  border:1px solid var(--line);font-size:12px;font-weight:600;color:var(--tx2);font-variant-numeric:tabular-nums;white-space:nowrap}
#dot{width:8px;height:8px;border-radius:50%;background:var(--bad);box-shadow:0 0 0 3px rgba(255,69,58,.18);transition:.3s}
#dot.on{background:var(--ok);box-shadow:0 0 0 3px rgba(48,209,88,.18)}
.seg{display:flex;background:var(--s1);border:1px solid var(--line);border-radius:12px;padding:3px;gap:3px}
.seg button{flex:1;height:30px;border-radius:9px;font-size:13px;font-weight:600;color:var(--tx2);display:flex;
  align-items:center;justify-content:center;gap:6px;transition:background .2s,color .2s;padding:0 8px;white-space:nowrap}
.seg button svg{width:16px;height:16px}
.seg button.sel{background:var(--s3);color:var(--tx);box-shadow:0 1px 3px rgba(0,0,0,.35)}
#modeseg{justify-self:center;width:100%;max-width:260px}
.ib{width:38px;height:38px;border-radius:12px;background:var(--s1);border:1px solid var(--line);display:grid;place-items:center;
  transition:transform .1s,background .15s}
.ib:active,.ib.on{background:var(--ac);transform:scale(.94)}

/* tuslar */
#keys{display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:6px}
.k{height:40px;border-radius:12px;background:var(--s2);display:grid;place-items:center;font-size:13px;font-weight:600;
  color:#e5e5ea;transition:transform .08s,background .12s,color .12s}
.k svg{width:18px;height:18px}
.k.on{background:var(--ac);color:#fff;transform:scale(.93)}
.k.act{background:var(--warn);color:#1a1200}

/* touchpad */
#pad{position:relative;border-radius:22px;background:var(--s1);border:1px solid var(--line);touch-action:none;overflow:hidden;
  background-image:radial-gradient(rgba(255,255,255,.045) 1px,transparent 1.2px);background-size:22px 22px;min-height:90px}
#hint{position:absolute;left:0;right:0;bottom:12px;text-align:center;font-size:11px;line-height:1.6;color:#4a4a52;padding:0 14px;pointer-events:none}
#hint b{color:#6a6a74;font-weight:600}
#app.screen.port #hint{display:none}
.dotf{position:absolute;left:-30px;top:-30px;width:60px;height:60px;border-radius:50%;pointer-events:none;opacity:0;
  background:radial-gradient(circle,rgba(10,132,255,.42),rgba(10,132,255,0) 68%);transition:opacity .18s}
.ring{position:absolute;left:-32px;top:-32px;width:64px;height:64px;pointer-events:none;z-index:3}
.ring::after{content:'';position:absolute;inset:0;border-radius:50%;border:3px solid var(--ac);opacity:0;transform:scale(.3)}
.ring.charge::after{animation:chg .36s ease-out .12s both}
.ring.armed::after{opacity:1;transform:scale(1);background:rgba(10,132,255,.2);transition:background .2s}
.ring.tap::after{animation:tap .38s ease-out both}
@keyframes chg{to{opacity:.85;transform:scale(1)}}
@keyframes tap{from{opacity:.9;transform:scale(.35)}to{opacity:0;transform:scale(1.25)}}

/* alt butonlar */
#btns{display:grid;grid-template-columns:1fr 64px 1fr;gap:8px;height:60px}
.mb{border-radius:18px;background:var(--s2);font-weight:600;font-size:15px;color:#e5e5ea;display:grid;place-items:center;
  transition:transform .08s,background .12s}
.mb.on{background:var(--ac);color:#fff;transform:scale(.96)}
.kbb.on{background:var(--ac);color:#fff}
.kbb svg{width:24px;height:24px}
#app.land #btns{height:64px}

/* canli ekran */
#vbox{position:relative;background:#000;border-radius:16px;border:1px solid var(--line);overflow:hidden;touch-action:none}
#cv{position:absolute;inset:0;width:100%;height:100%;display:block}
#cur{position:absolute;left:0;top:0;width:24px;height:24px;pointer-events:none;opacity:0;z-index:2;will-change:transform;
  filter:drop-shadow(0 1px 1.5px rgba(0,0,0,.55))}
#cur svg{width:24px;height:24px;overflow:visible}
#cur .cw{transform-origin:12px 12px;animation:sp .9s linear infinite}
#vmsg{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;
  text-align:center;padding:20px;color:var(--tx2);font-size:13px;line-height:1.5;pointer-events:none;z-index:4}
#vmsg.hint{background:rgba(0,0,0,.55);color:#fff;font-size:14px}
#vmsg b{color:#fff}
.vmc{max-width:340px}
#vmsg code{background:var(--s2);padding:2px 6px;border-radius:6px;color:#fff}
.spin{width:26px;height:26px;border-radius:50%;border:3px solid rgba(255,255,255,.15);border-top-color:#fff;animation:sp 0.8s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
#zchip{position:absolute;top:8px;left:calc(env(safe-area-inset-left)*0 + 8px);z-index:5;display:none;align-items:center;gap:6px;height:30px;
  padding:0 10px;border-radius:999px;background:rgba(20,20,24,.72);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
  font-size:12px;font-weight:700;font-variant-numeric:tabular-nums}
#zchip svg{width:14px;height:14px}
#zchip.on{display:flex}
#app.screen #zchip{left:calc(env(safe-area-inset-left) + 10px);top:calc(env(safe-area-inset-top) + 10px)}

/* ekran modu arac cubugu: yatayda sagda, dikeyde altta */
#ltb{position:absolute;z-index:6;gap:7px;align-items:center;transition:opacity .45s}
#app.land #ltb{right:calc(env(safe-area-inset-right) + 8px);top:50%;transform:translateY(-50%);flex-direction:column}
#app.port #ltb{left:50%;bottom:calc(env(safe-area-inset-bottom) + 14px);transform:translateX(-50%);flex-direction:row;
  padding:6px 8px;border-radius:24px;background:rgba(28,28,32,.55);border:1px solid rgba(255,255,255,.07);
  backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px)}
#ltb.idle{opacity:.35}
#ltb .ib{width:42px;height:42px;border-radius:14px;background:rgba(28,28,32,.62);border:1px solid rgba(255,255,255,.08);
  backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px)}
#app.port #ltb .ib{background:transparent;border-color:transparent;backdrop-filter:none;-webkit-backdrop-filter:none}
#app.port #ltb .ib.on{background:var(--ac)}
#lst{font-size:10px;font-weight:700;color:#ddd;background:rgba(28,28,32,.62);border-radius:999px;padding:3px 7px;min-width:42px;white-space:nowrap;
  text-align:center;font-variant-numeric:tabular-nums;backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px)}
#app.port #lst{background:transparent;backdrop-filter:none;-webkit-backdrop-filter:none}
#lst.off{color:var(--bad)}
/* klavye acikken ust seride tuslar */
#skeys{display:none;position:absolute;left:0;right:0;bottom:0;gap:6px;z-index:7;background:#0c0c0f;border-top:1px solid var(--line);
  padding:6px calc(env(safe-area-inset-right) + 8px) 6px calc(env(safe-area-inset-left) + 8px)}
#app.land #skeys{grid-template-columns:repeat(12,minmax(0,1fr))}
#app.port #skeys{grid-template-columns:repeat(6,minmax(0,1fr))}
#skeys .k{height:38px}
#rot{position:absolute;left:50%;top:calc(env(safe-area-inset-top) + 14px);transform:translateX(-50%);z-index:8;display:flex;
  align-items:center;gap:8px;padding:9px 15px;border-radius:999px;background:rgba(28,28,32,.82);font-size:13px;font-weight:600;
  backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);pointer-events:none;opacity:0;transition:opacity .4s;white-space:nowrap}
#rot.on{opacity:1}
#rot svg{width:18px;height:18px}

/* alt sayfalar */
#scrim{position:absolute;inset:0;background:rgba(0,0,0,.45);opacity:0;pointer-events:none;transition:opacity .25s;z-index:20}
#scrim.on{opacity:1;pointer-events:auto}
.sheet{position:absolute;left:0;right:0;bottom:0;margin:0 auto;width:min(620px,100%);max-height:80%;overflow-y:auto;
  -webkit-overflow-scrolling:touch;overscroll-behavior:contain;z-index:21;
  background:rgba(26,26,30,.94);backdrop-filter:blur(24px) saturate(1.4);-webkit-backdrop-filter:blur(24px) saturate(1.4);
  border-radius:22px 22px 0 0;border-top:1px solid var(--line);
  padding:6px 16px calc(env(safe-area-inset-bottom) + 18px);transform:translateY(105%);
  transition:transform .3s cubic-bezier(.2,.85,.25,1);visibility:hidden}
.sheet.open{transform:none;visibility:visible}
.grab{display:flex;justify-content:center;padding:6px 0 4px}
.grab::before{content:'';width:38px;height:5px;border-radius:3px;background:#48484f}
.sh-h{display:flex;align-items:center;justify-content:space-between;margin:4px 2px 6px}
.sh-h h2{margin:0;font-size:19px;font-weight:700}
.sec{font-size:12px;font-weight:600;color:var(--tx2);text-transform:uppercase;letter-spacing:.06em;margin:16px 4px 8px}
.tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.tile{background:var(--s2);border-radius:14px;padding:10px 8px;min-height:56px;display:flex;flex-direction:column;align-items:center;
  justify-content:center;gap:3px;text-align:center;transition:transform .08s,background .12s}
.tile b{font-size:13px;font-weight:600;color:var(--tx)}
.tile small{font-size:11px;color:var(--tx2)}
.tile.on{background:var(--ac);transform:scale(.96)}
.tile.on small{color:#dfe9ff}
.mini{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:6px}
.mini .tile{min-height:40px;padding:6px 2px}
.group{background:var(--s2);border-radius:14px;overflow:hidden}
.row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:11px 14px;min-height:48px}
.row+.row{border-top:1px solid var(--line)}
.row.col{flex-direction:column;align-items:stretch;gap:8px}
.row.col>span{display:flex;justify-content:space-between}
.row>span{font-size:15px}
.row b{color:var(--tx2);font-weight:500;font-variant-numeric:tabular-nums}
.row .seg{background:var(--s1);flex:none}
.row .seg button{height:30px;padding:0 10px}
input[type=range]{width:100%;accent-color:var(--ac);margin:0}
.sw{appearance:none;-webkit-appearance:none;width:51px;height:31px;border-radius:99px;background:var(--s3);position:relative;
  transition:background .2s;flex:none;margin:0;cursor:pointer}
.sw::after{content:'';position:absolute;top:2px;left:2px;width:27px;height:27px;border-radius:50%;background:#fff;
  transition:transform .22s cubic-bezier(.3,1.3,.5,1);box-shadow:0 2px 5px rgba(0,0,0,.35)}
.sw:checked{background:var(--ok)}
.sw:checked::after{transform:translateX(20px)}
textarea{width:100%;min-height:76px;resize:none;border:0;border-radius:14px;background:var(--s2);color:var(--tx);
  font:16px/1.35 -apple-system,system-ui,sans-serif;padding:12px;outline:none}
.sendrow{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:8px}
.sendrow label{display:flex;align-items:center;gap:10px;font-size:14px;color:var(--tx2)}
.pbtn{height:40px;padding:0 18px;border-radius:12px;background:var(--ac);color:#fff;font-weight:600;display:flex;align-items:center;gap:6px}
.pbtn svg{width:18px;height:18px}
.foot{font-size:12px;color:var(--tx2);margin:14px 4px 0;line-height:1.5}
#txt{position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;border:0;padding:0;font-size:16px;caret-color:transparent}
/* yazma cubugu: klavye acikken gorunur; duzeltilen metin ve ac/kapa dugmesi */
#tbar{display:none;grid-area:video;align-items:center;gap:8px;height:40px;min-width:0}
#app.typing #tbar{display:flex}
#tw{position:relative;flex:1;min-width:0;height:40px;border-radius:12px;background:var(--s2);border:1px solid var(--line);overflow:hidden}
#txc{width:100%;height:100%;border:0;border-radius:0;background:none;color:var(--tx);font:16px/1.25 -apple-system,system-ui,sans-serif;
  padding:0 10px 0 6px;margin:0;outline:none;-webkit-appearance:none;appearance:none}
#tw span{position:absolute;left:14px;right:8px;top:0;line-height:38px;font-size:13px;color:var(--tx2);pointer-events:none;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#tph1.has,#app.corr #tph0,#app:not(.corr) #tph1,#app:not(.corr) #txc{display:none}
#acb{flex:none;height:40px;padding:0 12px;border-radius:12px;background:var(--s2);border:1px solid var(--line);color:var(--tx2);
  font-size:13px;font-weight:600;display:flex;align-items:center;gap:7px}
#acb::before{content:'';width:8px;height:8px;border-radius:50%;background:var(--tx2);opacity:.6}
#app.corr #acb{color:var(--tx)}
#app.corr #acb::before{background:var(--ok);opacity:1}
#app.land:not(.screen) #tbar{grid-area:pad;align-self:start;margin:8px;z-index:4}
#app.screen #tbar{position:absolute;z-index:7}
#app.screen.port #tbar{left:10px;right:10px;top:calc(env(safe-area-inset-top) + 8px)}
#app.screen.port.typing #vbox{top:calc(env(safe-area-inset-top) + 56px)}
#app.screen.land #tbar{left:50%;top:6px;width:min(400px,58%);transform:translateX(-50%);opacity:.93}
#app.typing #rot{display:none!important}
#hapl{position:fixed;left:-200px;top:0;opacity:0;pointer-events:none}
#inst{position:absolute;left:10px;right:10px;bottom:calc(env(safe-area-inset-bottom) + 10px);z-index:19;display:flex;gap:12px;
  align-items:center;padding:14px;border-radius:18px;background:rgba(30,30,36,.96);border:1px solid var(--line);
  box-shadow:0 10px 40px rgba(0,0,0,.5);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px)}
#app.screen #inst{display:none}
#inst img{width:48px;height:48px;border-radius:12px;flex:none}
#inst div{flex:1;font-size:13.5px;line-height:1.4;color:var(--tx2)}
#inst b{color:var(--tx)}
#inst svg{display:inline;width:15px;height:15px;vertical-align:-2px;color:var(--ac)}
</style>
</head>
<body>
<div id="app" class="port">
  <header id="top">
    <div id="pill"><span id="dot"></span><span id="ptx">bağlanıyor</span></div>
    <div class="seg" id="modeseg">
      <button data-m="pad"><i data-ic="pad"></i>Touchpad</button>
      <button data-m="screen"><i data-ic="mon"></i><span data-t>Ekran</span></button>
    </div>
    <button class="ib" id="gear" aria-label="Ayarlar"><i data-ic="set"></i></button>
  </header>

  <div id="tbar">
    <div id="tw">
      <input id="txc" type="text" autocomplete="off" autocorrect="on" autocapitalize="off" spellcheck="true" enterkeyhint="enter">
      <span id="tph1" data-t>Yaz, PC'ye gider</span><span id="tph0" data-t>Düzeltme kapalı: harfler aynen gider</span>
    </div>
    <button id="acb" aria-label="Otomatik düzeltme"><span data-t>Düzeltme</span></button>
  </div>

  <div id="vbox">
    <canvas id="cv"></canvas>
    <div id="cur"></div>
    <div class="ring" id="vring"></div>
    <div id="vmsg" hidden></div>
    <button id="zchip"><i data-ic="zoomout"></i><span id="ztx">1.0×</span></button>
  </div>

  <div id="keys">
    <button class="k" data-k="esc">Esc</button>
    <button class="k" data-k="tab">Tab</button>
    <button class="k" data-k="win"><i data-ic="win"></i></button>
    <button class="k" data-mod="ctrl">Ctrl</button>
    <button class="k" data-mod="alt">Alt</button>
    <button class="k" data-mod="shift"><i data-ic="shift"></i></button>
    <button class="k" data-k="back" data-r><i data-ic="bksp"></i></button>
    <button class="k" data-k="enter"><i data-ic="enter"></i></button>
    <button class="k" data-k="left" data-r><i data-ic="left"></i></button>
    <button class="k" data-k="up" data-r><i data-ic="up"></i></button>
    <button class="k" data-k="down" data-r><i data-ic="down"></i></button>
    <button class="k" data-k="right" data-r><i data-ic="right"></i></button>
    <button class="k" data-k="vdown" data-r><i data-ic="vdown"></i></button>
    <button class="k" data-k="vup" data-r><i data-ic="vup"></i></button>
    <button class="k" data-k="play"><i data-ic="play"></i></button>
    <button class="k" id="morebtn"><i data-ic="more"></i></button>
  </div>

  <div id="pad">
    <div class="ring" id="pring"></div>
    <div id="hint" data-rich="hint"></div>
  </div>

  <div id="btns">
    <button class="mb" id="lb"><span data-t>Sol</span></button>
    <button class="mb kbb" id="kb" aria-label="Klavye"><i data-ic="kbd"></i></button>
    <button class="mb" id="rb"><span data-t>Sağ</span></button>
  </div>

  <nav id="ltb">
    <span id="lst">—</span>
    <button class="ib" data-act="kb" aria-label="Klavye"><i data-ic="kbd"></i></button>
    <button class="ib" data-act="vs" aria-label="Dokunma şekli"><i data-ic="hand"></i></button>
    <button class="ib" data-act="more" aria-label="Kısayollar"><i data-ic="more"></i></button>
    <button class="ib" data-act="set" aria-label="Ayarlar"><i data-ic="set"></i></button>
    <button class="ib" data-act="pad" aria-label="Touchpad'e dön"><i data-ic="pad"></i></button>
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


  <div id="scrim"></div>
  <div id="inst" hidden>
    <img src="/icon.png" alt="">
    <div data-rich="inst"></div>
    <button class="ib" id="instx" aria-label="Kapat"><i data-ic="x"></i></button>
  </div>

  <section class="sheet" id="sh-more">
    <div class="grab"></div>
    <div class="sh-h"><h2><span data-t>Kısayollar</span></h2><button class="ib" data-close><i data-ic="x"></i></button></div>
    <div class="sec"><span data-t>Metin gönder</span></div>
    <textarea id="ta" data-tp="Buraya yaz (otomatik düzeltme açık), sonra Gönder"></textarea>
    <div class="sendrow">
      <label><input type="checkbox" class="sw" id="taEnter"><span data-t>Sonra Enter'a bas</span></label>
      <button class="pbtn" id="taSend"><i data-ic="send"></i><span data-t>Gönder</span></button>
    </div>
    <div class="sec"><span data-t>Düzen</span></div>
    <div class="tiles">
      <button class="tile" data-sc="ctrl,c"><b><span data-t>Kopyala</span></b><small>Ctrl+C</small></button>
      <button class="tile" data-sc="ctrl,v"><b><span data-t>Yapıştır</span></b><small>Ctrl+V</small></button>
      <button class="tile" data-sc="ctrl,x"><b><span data-t>Kes</span></b><small>Ctrl+X</small></button>
      <button class="tile" data-sc="ctrl,z"><b><span data-t>Geri al</span></b><small>Ctrl+Z</small></button>
      <button class="tile" data-sc="ctrl,a"><b><span data-t>Tümünü seç</span></b><small>Ctrl+A</small></button>
      <button class="tile" data-sc="ctrl,f"><b><span data-t>Bul</span></b><small>Ctrl+F</small></button>
    </div>
    <div class="sec"><span data-t>Pencere</span></div>
    <div class="tiles">
      <button class="tile" data-sc="win,d"><b><span data-t>Masaüstü</span></b><small>Win+D</small></button>
      <button class="tile" data-sc="alt,tab"><b><span data-t>Pencere değiştir</span></b><small>Alt+Tab</small></button>
      <button class="tile" data-sc="win,tab"><b><span data-t>Görev görünümü</span></b><small>Win+Tab</small></button>
      <button class="tile" data-sc="alt,f4"><b><span data-t>Kapat</span></b><small>Alt+F4</small></button>
      <button class="tile" data-sc="ctrl+shift,esc"><b><span data-t>Görev Yöneticisi</span></b><small>Ctrl+Shift+Esc</small></button>
      <button class="tile" data-sc="win,p"><b><span data-t>Ekran yansıt</span></b><small>Win+P</small></button>
      <button class="tile" data-sc="win,e"><b><span data-t>Dosya Gezgini</span></b><small>Win+E</small></button>
      <button class="tile" data-sc="win,s"><b><span data-t>Ara</span></b><small>Win+S</small></button>
      <button class="tile" data-sc="win,up"><b><span data-t>Büyüt</span></b><small>Win+↑</small></button>
    </div>
    <div class="sec"><span data-t>Tarayıcı</span></div>
    <div class="tiles">
      <button class="tile" data-sc="alt,left" data-keep><b><span data-t>Geri</span></b><small>Alt+←</small></button>
      <button class="tile" data-sc="alt,right" data-keep><b><span data-t>İleri</span></b><small>Alt+→</small></button>
      <button class="tile" data-sc=",f5"><b><span data-t>Yenile</span></b><small>F5</small></button>
      <button class="tile" data-sc="ctrl,t"><b><span data-t>Yeni sekme</span></b><small>Ctrl+T</small></button>
      <button class="tile" data-sc="ctrl,w" data-keep><b><span data-t>Sekmeyi kapat</span></b><small>Ctrl+W</small></button>
      <button class="tile" data-sc="ctrl,l"><b><span data-t>Adres çubuğu</span></b><small>Ctrl+L</small></button>
      <button class="tile" data-sc="ctrl,add" data-keep><b><span data-t>Yakınlaştır</span></b><small>Ctrl +</small></button>
      <button class="tile" data-sc="ctrl,sub" data-keep><b><span data-t>Uzaklaştır</span></b><small>Ctrl −</small></button>
      <button class="tile" data-sc=",f11"><b><span data-t>Tam ekran</span></b><small>F11</small></button>
    </div>
    <div class="sec"><span data-t>Medya</span></div>
    <div class="tiles">
      <button class="tile" data-sc=",prev" data-keep><b><span data-t>Önceki</span></b><small>⏮</small></button>
      <button class="tile" data-sc=",play" data-keep><b><span data-t>Oynat / Duraklat</span></b><small>⏯</small></button>
      <button class="tile" data-sc=",next" data-keep><b><span data-t>Sonraki</span></b><small>⏭</small></button>
      <button class="tile" data-sc=",mute" data-keep><b><span data-t>Sessiz</span></b><small>🔇</small></button>
      <button class="tile" data-sc=",vdown" data-keep><b><span data-t>Ses −</span></b><small>🔉</small></button>
      <button class="tile" data-sc=",vup" data-keep><b><span data-t>Ses +</span></b><small>🔊</small></button>
      <button class="tile" data-sc="win+ctrl,v"><b><span data-t>Ses çıkışı</span></b><small>Win+Ctrl+V</small></button>
    </div>
    <div class="sec"><span data-t>Tuşlar</span></div>
    <div class="mini">
      <button class="tile" data-sc=",f1" data-keep><b>F1</b></button><button class="tile" data-sc=",f2" data-keep><b>F2</b></button>
      <button class="tile" data-sc=",f3" data-keep><b>F3</b></button><button class="tile" data-sc=",f4" data-keep><b>F4</b></button>
      <button class="tile" data-sc=",f5" data-keep><b>F5</b></button><button class="tile" data-sc=",f6" data-keep><b>F6</b></button>
      <button class="tile" data-sc=",f7" data-keep><b>F7</b></button><button class="tile" data-sc=",f8" data-keep><b>F8</b></button>
      <button class="tile" data-sc=",f9" data-keep><b>F9</b></button><button class="tile" data-sc=",f10" data-keep><b>F10</b></button>
      <button class="tile" data-sc=",f11" data-keep><b>F11</b></button><button class="tile" data-sc=",f12" data-keep><b>F12</b></button>
      <button class="tile" data-sc=",del" data-keep><b>Del</b></button><button class="tile" data-sc=",home" data-keep><b>Home</b></button>
      <button class="tile" data-sc=",end" data-keep><b>End</b></button><button class="tile" data-sc=",pgup" data-keep><b>PgUp</b></button>
      <button class="tile" data-sc=",pgdn" data-keep><b>PgDn</b></button><button class="tile" data-sc=",space" data-keep><b><span data-t>Boşluk</span></b></button>
      <button class="tile" data-sc=",ins" data-keep><b>Ins</b></button><button class="tile" data-sc=",prtsc" data-keep><b>PrtSc</b></button>
    </div>
  </section>

  <section class="sheet" id="sh-set">
    <div class="grab"></div>
    <div class="sh-h"><h2><span data-t>Ayarlar</span></h2><button class="ib" data-close><i data-ic="x"></i></button></div>
    <div class="group" style="margin-top:6px"><div class="row"><span>Dil · Language</span>
      <div class="seg" id="sg-lang"><button data-v="tr">Türkçe</button><button data-v="en">English</button></div></div></div>
    <div class="sec"><span data-t>Canlı ekran</span></div>
    <div class="group">
      <div class="row"><span><span data-t>Görüntü</span></span>
        <div class="seg" id="sg-q"><button data-v="0"><span data-t>Akıcı</span></button><button data-v="1"><span data-t>Dengeli</span></button><button data-v="2"><span data-t>Net</span></button></div></div>
      <div class="row" id="row-mon"><span><span data-t>Monitör</span></span><div class="seg" id="sg-mon"></div></div>
      <div class="row"><span><span data-t>Ekrana dokununca</span></span>
        <div class="seg" id="sg-vs"><button data-v="direct"><span data-t>Dokunmatik</span></button><button data-v="pointer"><span data-t>İmleç</span></button></div></div>
    </div>
    <div class="sec"><span data-t>Dokunma</span></div>
    <div class="group">
      <label class="row col"><span><span data-t>İmleç hızı </span><b id="v-sens"></b></span><input type="range" id="sens" min="0.5" max="5" step="0.1"></label>
      <label class="row col"><span><span data-t>Kaydırma hızı </span><b id="v-scr"></b></span><input type="range" id="scr" min="1" max="12" step="0.5"></label>
      <label class="row"><span><span data-t>Doğal kaydırma (telefondaki gibi)</span></span><input type="checkbox" class="sw" id="nat"></label>
      <label class="row"><span><span data-t>Kaydırma kayarak dursun</span></span><input type="checkbox" class="sw" id="ine"></label>
      <label class="row"><span><span data-t>Titreşim</span></span><input type="checkbox" class="sw" id="hap"></label>
    </div>
    <p class="foot" id="foot"></p>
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
/* ---------- dil / language ---------- */
const EN = {
  'Sol': 'Left', 'Sağ': 'Right', 'Daha büyük görüntü için telefonu yan çevir': 'Rotate your phone for a bigger view',
  'Kısayollar': 'Shortcuts', 'Metin gönder': 'Send text', "Sonra Enter'a bas": 'Press Enter after', 'Gönder': 'Send',
  'Düzen': 'Edit', 'Kopyala': 'Copy', 'Yapıştır': 'Paste', 'Kes': 'Cut', 'Geri al': 'Undo', 'Tümünü seç': 'Select all', 'Bul': 'Find',
  'Pencere': 'Window', 'Masaüstü': 'Desktop', 'Pencere değiştir': 'Switch window', 'Görev görünümü': 'Task view', 'Kapat': 'Close',
  'Görev Yöneticisi': 'Task Manager', 'Ekran yansıt': 'Project screen', 'Dosya Gezgini': 'File Explorer', 'Ara': 'Search',
  'Büyüt': 'Maximize', 'Tarayıcı': 'Browser', 'Geri': 'Back', 'İleri': 'Forward', 'Yenile': 'Reload', 'Yeni sekme': 'New tab',
  'Sekmeyi kapat': 'Close tab', 'Adres çubuğu': 'Address bar', 'Yakınlaştır': 'Zoom in', 'Uzaklaştır': 'Zoom out',
  'Tam ekran': 'Fullscreen', 'Medya': 'Media', 'Önceki': 'Previous', 'Oynat / Duraklat': 'Play / Pause', 'Sonraki': 'Next',
  'Sessiz': 'Mute', 'Ses çıkışı': 'Sound output', 'Ses −': 'Volume −', 'Ses +': 'Volume +', 'Tuşlar': 'Keys', 'Boşluk': 'Space', 'Ayarlar': 'Settings',
  'Canlı ekran': 'Live screen', 'Görüntü': 'Quality', 'Akıcı': 'Smooth', 'Dengeli': 'Balanced', 'Net': 'Sharp',
  'Monitör': 'Monitor', 'Ekrana dokununca': 'Touching the screen', 'Dokunmatik': 'Touch', 'İmleç': 'Pointer', 'Dokunma': 'Touch input',
  'İmleç hızı': 'Pointer speed', 'Kaydırma hızı': 'Scroll speed', 'Doğal kaydırma (telefondaki gibi)': 'Natural scrolling (like a phone)',
  'Kaydırma kayarak dursun': 'Scroll momentum', 'Titreşim': 'Haptics', 'Ekran': 'Screen',
  'Buraya yaz (otomatik düzeltme açık), sonra Gönder': 'Type here (autocorrect on), then Send',
  "Yaz, PC'ye gider": 'Type, it goes to the PC', 'Düzeltme kapalı: harfler aynen gider': 'Autocorrect off: sent as typed', 'Düzeltme': 'Autocorrect',
  'bağlantı yok': 'disconnected', 'yok': 'off', "PC'ye yeniden bağlanılıyor…": 'Reconnecting to PC…',
  'Görüntü bekleniyor…': 'Waiting for picture…', ' (ana)': ' (main)', 'Monitör ': 'Monitor ', ' · Yakalama: ': ' · Capture: '
};
const RICH = {
  hint: ['<b>Kaydır</b> imleç · <b>Dokun</b> tık · <b>Basılı tut</b> sağ tık<br><b>Tut + kaydır</b> sürükle · <b>2 parmak</b> kaydırma · <b>2 parmak dokun</b> sağ tık',
         '<b>Slide</b> move · <b>Tap</b> click · <b>Hold</b> right-click<br><b>Hold + slide</b> drag · <b>2 fingers</b> scroll · <b>2-finger tap</b> right-click'],
  inst: ['<b>Adres çubuğundan kurtul:</b> aşağıdaki Paylaş ' + '%S' + ' düğmesine bas → <b>Add to Home Screen</b> → <b>Add</b>. Sonra ana ekrandaki PC Remote ikonundan aç: tam ekran açılır.',
         '<b>Get rid of the address bar:</b> tap the Share ' + '%S' + ' button below → <b>Add to Home Screen</b> → <b>Add</b>. Then open PC Remote from your home screen: it runs full screen.'],
  needpkg: ["<b>Canlı ekran için PC'de ek paket lazım.</b>PC'deki PC Remote penceresinde Canlı ekran satırındaki <b>Kur</b>'a bas.",
            '<b>Live screen needs extra packages on the PC.</b>In the PC Remote window, press <b>Install</b> on the Live screen row.'],
  hdirect: ['<b>Dokun:</b> tıklar · <b>Kaydır:</b> sayfayı kaydırır<br><b>Basılı tut:</b> sağ tık · <b>İki parmakla dokun:</b> sağ tık<br><b>İki parmak aç/kapa:</b> yakınlaştır, sonra iki parmakla gezin',
            '<b>Tap:</b> click · <b>Slide:</b> scroll the page<br><b>Hold:</b> right-click · <b>Two-finger tap:</b> right-click<br><b>Pinch:</b> zoom, then move around with two fingers'],
  hpointer: ['<b>Kaydır:</b> imleci oynatır · <b>Dokun:</b> tıklar<br><b>İki parmak:</b> kaydırır · <b>Aç/kapa:</b> yakınlaştırır<br><b>Basılı tut + kaydır:</b> sürükle-bırak',
             '<b>Slide:</b> move the pointer · <b>Tap:</b> click<br><b>Two fingers:</b> scroll · <b>Pinch:</b> zoom<br><b>Hold + slide:</b> drag and drop'],
  vsdirect: ['<b>Dokunmatik</b><br>Dokunduğun yer tıklanır', '<b>Touch</b><br>Where you tap gets clicked'],
  vspointer: ['<b>İmleç</b><br>Ekran touchpad gibi çalışır', '<b>Pointer</b><br>The screen works like a touchpad']
};
const SHARE_SVG = '<svg viewBox="0 0 24 24"><path d="M12 15V3M7.5 7.5 12 3l4.5 4.5M5 11v8a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-8"/></svg>';
const t = k => (S.lang === 'en' ? (EN[k] !== undefined ? EN[k] : (EN[k.trim()] !== undefined ? EN[k.trim()] + (k.endsWith(' ') ? ' ' : '') : k)) : k);
const R = k => RICH[k][S.lang === 'en' ? 1 : 0].replace('%S', SHARE_SVG);
$$('[data-t]').forEach(el => { el.dataset.t = el.textContent; });
function applyLang() {
  document.documentElement.lang = S.lang;
  $$('[data-t]').forEach(el => { el.textContent = t(el.dataset.t); });
  $$('[data-rich]').forEach(el => { el.innerHTML = R(el.dataset.rich); });
  $$('[data-tp]').forEach(el => { el.placeholder = t(el.dataset.tp); });
}


/* ---------- ikonlar ---------- */
const IC = {
  pad: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 15h18M12 15v5"/>',
  mon: '<rect x="2.5" y="4" width="19" height="12.5" rx="2"/><path d="M8 20.5h8M12 16.5v4"/>',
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
  play: '<path d="M4 5.5l8 6.5-8 6.5z" fill="currentColor"/><path d="M16 6v12M20 6v12"/>',
  hand: '<path d="M9 11.5V5.2a1.7 1.7 0 0 1 3.4 0V11M12.4 10.5V8.7a1.7 1.7 0 0 1 3.4 0v2.8M15.8 11.2a1.7 1.7 0 0 1 3.4 0v3.3a6.8 6.8 0 0 1-6.8 6.8h-.8a6.8 6.8 0 0 1-5.4-2.7l-2.4-3.2a1.8 1.8 0 0 1 2.8-2.3L9 15"/>',
  ptr: '<path d="M5 3.5l13 7.4-5.6 1.7-2.9 5.9z"/>',
  zoomout: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M7.5 10.5h6M20 20l-4.6-4.6"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>', send: '<path d="M4 12h15M13 6l6 6-6 6"/>',
  rot: '<rect x="7.5" y="3" width="9" height="15" rx="2" transform="rotate(-90 12 10.5)"/><path d="M5 17.5a8 8 0 0 0 6 3.5M3.5 15.5l1.5 2 2-1.5"/>',
  kbdx: '<rect x="2" y="3.5" width="20" height="11" rx="2.5"/><path d="M6 7.5h.01M10 7.5h.01M14 7.5h.01M18 7.5h.01M8 11h8M9 18.5l3 2.5 3-2.5"/>'
};
function icon(el, n) { el.innerHTML = '<svg viewBox="0 0 24 24">' + (IC[n] || '') + '</svg>'; }
$$('[data-ic]').forEach(el => icon(el, el.dataset.ic));

/* ---------- titresim (iOS 18+: gizli switch hilesi) ---------- */
const hapl = $('hapl');
function haptic() { if (!S.haptic || kbActive() || document.activeElement === $('ta')) return; try { hapl.click(); } catch (e) {} }

/* ---------- baglanti ---------- */
let ws = null, retry = 0, lastSeen = 0, rtt = 0, fps = 0, fcount = 0, online = false;
let INFO = { ok: true, mons: [], mon: 0, be: '' };
const raw = m => { if (ws && ws.readyState === 1) ws.send(m); };
// tik, dokunma ve tuslar PC'deki yazma yerini degistirebilir: duzeltme takibini sifirla ki yanlis yer silinmesin
const send = m => { if (/^[cbTkt],/.test(m)) { flushEnter(); resetC(); } raw(m); };
function pill() {
  $('dot').className = online ? 'on' : '';
  $('ptx').textContent = !online ? t('bağlantı yok') : (S.mode === 'screen' ? fps + ' fps · ' + rtt + ' ms' : rtt + ' ms');
  $('lst').textContent = online ? fps + ' fps' : t('yok'); $('lst').classList.toggle('off', !online);
}
function connect() {
  clearTimeout(retry);
  if (ws && ws.readyState <= 1) return;
  const s = new WebSocket('ws://' + location.host + '/ws?k=' + encodeURIComponent(KEY));
  s.binaryType = 'arraybuffer';
  ws = s;
  s.onopen = () => {
    online = true; lastSeen = now(); pill(); resetC();
    if (S.mode === 'screen' && (cur || bg)) hideMsg();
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
  };
  s.onclose = () => {
    if (ws !== s) return;
    ws = null; online = false; pill(); retry = setTimeout(connect, 800);
    if (S.mode === 'screen') showMsg(t("PC'ye yeniden bağlanılıyor…"), false, true);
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

/* ---------- canli ekran: cizim ve gorunum ---------- */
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
  buildMonitors();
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

/* ---------- mod ---------- */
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
function setMode(m) {
  S.mode = m; save();
  $$('#modeseg button').forEach(b => b.classList.toggle('sel', b.dataset.m === m));
  closeSheets();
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

/* ---------- yerlesim ---------- */
const mqL = matchMedia('(orientation: landscape)');
function layout() {
  const land = mqL.matches, scr = S.mode === 'screen';
  app.classList.toggle('land', land); app.classList.toggle('port', !land); app.classList.toggle('screen', scr);
  measure();
  rotHint();
}
if (mqL.addEventListener) mqL.addEventListener('change', layout); else mqL.addListener(layout);
window.addEventListener('resize', layout);
if (window.ResizeObserver) new ResizeObserver(measure).observe(vbox);

/* ---------- fare matematigi ---------- */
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

/* ---------- PC'ye gercek dokunuslar (dokunmatik monitor gibi) ---------- */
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
// Parmak hareketsiz dururken dokunusu canli tut; ama 2.5 sn hic dokunma olayi gelmediyse (iOS
// parmagin kalktigini bildirmeyi kacirdiysa) iptal et ki PC'de basili kalmasin.
setInterval(() => {
  if (!fwd.size) return;
  if (now() - touchAct > 2500) { cancelFwd(); return; }
  const l = []; fwd.forEach(v => l.push(ent('m', v))); fwdSend(l);
}, 400);
// Ekranda artik olmayan parmaklari her dokunma olayinda kaldir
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

/* ---------- dokunma yuzeyi (touchpad ve canli ekran ortak) ---------- */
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
      if (g.ts && !g.intercept) { g.intercept = true; cancelFwd(); }   // iki parmak: telefonda yakinlastir/gezin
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
        if (!g.scroll && isVideo) sendAbs(normPt(s.c));   // tekerlek parmaklarin altindaki pencereye gitsin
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
surface(vbox, $('vring'), true);
const zc = $('zchip');
zc.addEventListener('touchstart', e => e.stopPropagation(), { passive: true });
zc.addEventListener('touchend', e => { e.preventDefault(); e.stopPropagation(); resetView(); haptic(); }, opt);
zc.addEventListener('click', resetView);

/* ---------- Ctrl / Alt / Shift: bir sonraki tusa uygulanir ---------- */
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

/* ---------- basili tutulabilen tuslar ---------- */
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
$$('#keys [data-k], #skeys [data-k]').forEach(b => hold(b, () => {
  if (b.dataset.k === 'back' && !mods.size && dropLast()) raw('k,,back');
  else send('k,' + takeMods() + ',' + b.dataset.k);
}, null, b.hasAttribute('data-r')));
hold($('lb'), () => send('b,l,1'), () => send('b,l,0'));
hold($('rb'), () => send('b,r,1'), () => send('b,r,0'));

/* ---------- klavye ---------- */
const BASE = '\u200B'.repeat(8);   // gorunmez dolgu: alan bos kalmasin ki Backspace yakalansin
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

/* ---------- otomatik duzeltmeli yazma ----------
   iPhone duzeltebilsin diye metin alanda kalir. Her degisiklikte eski metinle ortak bas kisim bulunur,
   PC'de gerisi silinip yenisi yazilir (PC imleci hep metnin sonundadir). */
const ZW = '\u200B'.repeat(8), FILL = ZW + ' ';   // dolgu: bosken Backspace yakalansin; bosluk kelime siniri olsun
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
  if (!online) { resetC(); return; }              // baglanti yokken yazilan PC'ye gitmedi: takip etme
  const v = txc.value, old = bodyC;
  let lost = 0, body;
  if (v.startsWith(FILL)) body = clean(v.slice(FILL.length));
  else if (old) body = clean(v).replace(/^ /, '');   // tumunu sec + sil/yaz
  else if (v === ZW + '. ') body = ' ';              // iOS cift bosluk -> nokta, dolgudaki bosluk yuzunden
  else {
    let p = 0; while (p < FILL.length && v[p] === FILL[p]) p++;
    lost = Math.min(8, FILL.length - p); body = clean(v.slice(p));
  }
  const a = units(old), b = units(body);
  let p = 0; while (p < a.length && p < b.length && a[p] === b[p]) p++;
  const back = lost || a.length - p, add = b.slice(p).join('');
  if (!back && !add) { if (body !== old || !v.startsWith(FILL)) setC(body); return; }
  if (entT && !back) {                              // Enter'dan sonra gelen yeni harf: once Enter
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
  if (entT) { flushEnter(); return; }               // Enter'la birlikte gelen duzeltme uygulandi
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
  entT = setTimeout(flushEnter, 40);                // iOS son kelimeyi Enter'la duzeltirse o once gitsin
});
const kbBtns = [$('kb'), document.querySelector('#ltb [data-act=kb]'), $('skb')];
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
function openKb() {   // alan odaklanmadan once gorunur olmali: iOS gorunmeyen alanda duzeltme yapmayabilir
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

/* ---------- alt sayfalar ---------- */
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

/* ---------- ekran modu arac cubugu ---------- */
const ltb = $('ltb');
let tbT = 0;
function tbWake() { ltb.classList.remove('idle'); clearTimeout(tbT); tbT = setTimeout(tbIdle, 3000); }
function tbIdle() { clearTimeout(tbT); ltb.classList.add('idle'); }
ltb.addEventListener('touchstart', tbWake, { passive: true });
function vsIcon() { icon(document.querySelector('#ltb [data-act=vs] i'), S.vstyle === 'direct' ? 'hand' : 'ptr'); }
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

/* ---------- ayarlar ---------- */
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
const syncLang = segBind('sg-lang', () => S.lang, v => { S.lang = v; save(); applyLang(); buildMonitors(); pill(); });
const sens = $('sens'), scr = $('scr');
function syncSettings() {
  syncQ(); syncVs(); syncLang(); vsIcon();
  sens.value = S.sens; scr.value = S.scroll;
  $('v-sens').textContent = (+S.sens).toFixed(1); $('v-scr').textContent = (+S.scroll).toFixed(1);
  $('nat').checked = S.natural; $('ine').checked = S.inertia; $('hap').checked = S.haptic;
}
sens.addEventListener('input', () => { S.sens = +sens.value; $('v-sens').textContent = S.sens.toFixed(1); save(); });
scr.addEventListener('input', () => { S.scroll = +scr.value; $('v-scr').textContent = S.scroll.toFixed(1); save(); });
$('nat').addEventListener('change', e => { S.natural = e.target.checked; save(); });
$('ine').addEventListener('change', e => { S.inertia = e.target.checked; save(); });
$('hap').addEventListener('change', e => { S.haptic = e.target.checked; save(); });

/* ---------- klavye acilinca ekrana sigdir ---------- */
const vv = window.visualViewport;
function fit() {
  if (!vv) return;
  const kbo = vv.height < window.innerHeight * 0.8;
  app.classList.toggle('kbo', kbo);
  if (kbo) {   // klavye acikken gorunen alana sigdir
    app.style.bottom = 'auto';
    app.style.height = vv.height + 'px';
    app.style.transform = 'translateY(' + vv.offsetTop + 'px)';
  } else {     // normalde tam ekran (ana ekran uygulamasinda altta bosluk kalmasin)
    app.style.bottom = ''; app.style.height = ''; app.style.transform = '';
  }
  layout();
}
if (vv) { vv.addEventListener('resize', fit); vv.addEventListener('scroll', fit); }
document.addEventListener('gesturestart', e => e.preventDefault());
document.addEventListener('dblclick', e => e.preventDefault());

/* ---------- ana ekran uygulamasi (adres cubugu olmadan) ---------- */
{
  const ml = document.createElement('link'); ml.rel = 'manifest'; ml.href = '/manifest.webmanifest?k=' + encodeURIComponent(KEY);
  document.head.appendChild(ml);
  const standalone = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches || matchMedia('(display-mode: fullscreen)').matches;
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (ios && !standalone && !S.noInst) {
    $('inst').hidden = false;
    $('instx').addEventListener('click', () => { $('inst').hidden = true; S.noInst = true; save(); });
  }
}

/* ---------- basla ---------- */
applyLang();
syncSettings();
$$('#modeseg button').forEach(b => b.classList.toggle('sel', b.dataset.m === S.mode));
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
