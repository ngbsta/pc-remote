<p align="center"><img src="logo.png" width="96" alt="PC Remote logo"></p>

<h1 align="center">PC Remote</h1>

<p align="center">Turn your iPhone into a touchpad, keyboard and <b>live touchscreen</b> for your Windows PC over Wi‑Fi.<br>
No app to install on the phone — it runs in Safari / from your home screen.</p>

<p align="center">
<img src="docs/pc-window.png" height="420" alt="PC window">
&nbsp;&nbsp;
<img src="docs/phone-touchpad.png" height="420" alt="Phone touchpad">
</p>

## Features

- **Touchpad** – move, tap to click, hold for right‑click, hold + slide to drag, two‑finger scroll with momentum, two‑finger tap for right‑click.
- **Keyboard** – the iPhone keyboard types straight into the PC (Turkish characters included), plus Esc / Tab / Win / Ctrl / Alt / Shift / arrows / media keys.
- **Autocorrect** – uses the iPhone keyboard's own corrections, suggestions, swipe typing and dictation; fixes are applied on the PC as you type. Turn it off with one tap for passwords and addresses.
- **Live screen mode** – full‑screen live view of the PC in portrait or landscape.
  - Fingers are sent as **real Windows touch input** (native scrolling, press‑and‑hold right‑click, window dragging).
  - Pinch to zoom: the PC then streams just that region at full resolution, so small text stays sharp.
  - Fast capture via DXGI Desktop Duplication (`dxcam`), JPEG stream with flow control so latency never piles up.
  - Mirrors the Windows cursor (visibility and shape).
- **Shortcuts sheet** – copy/paste, Alt+Tab, Win+D, Task Manager, browser and media keys, F1–F12, and a "send text" box with autocorrect.
- **Desktop app** – QR code to connect, connection status, event log, tray icon, start with Windows.
- **Turkish / English** on both the PC and the phone.
- Private: works only on your local network and every link carries a random key.

## Quick start

1. Install [Python 3.10+](https://www.python.org/downloads/) (tick *Add python.exe to PATH*).
2. Run `python pc_remote.py` – or double‑click **`build_exe.bat`** once to get a standalone `PC Remote.exe`.
3. Scan the QR code with the iPhone camera, open the link, then **Share → Add to Home Screen** for a full‑screen app.

Touchpad and keyboard work with plain Python. Live screen needs `dxcam` and `opencv-python`
(the window offers to install them; `build_exe.bat` bundles them into the exe).

`python pc_remote.py --console` runs without the window, `--debug` logs every touch and click.

Settings and the connection key are stored in `%APPDATA%\PC Remote` (not next to the exe).

If Windows keeps showing an old icon after rebuilding, run **`fix_icon.bat`** next to the exe.

---

## Türkçe

iPhone'u aynı Wi‑Fi üzerinden Windows PC için touchpad, klavye ve **canlı dokunmatik ekran** yapar. Telefona uygulama kurulmaz.

1. Python'u kur (python.org, *Add python.exe to PATH* işaretli).
2. `python pc_remote.py` çalıştır ya da bir kere **`build_exe.bat`**'a çift tıklayıp `PC Remote.exe` oluştur.
3. iPhone kamerasıyla QR'ı okut, linki aç, sonra **Share → Add to Home Screen**.

Dil PC penceresinde (TR · EN) ve telefonda Ayarlar'dan değiştirilir.
