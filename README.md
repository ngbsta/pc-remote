<p align="center"><img src="logo.png" width="96" alt="PC Remote logo"></p>

<h1 align="center">PC Remote</h1>

<p align="center">Turn your iPhone into a touchpad, keyboard, player remote and <b>live touchscreen</b> for your Windows PC over Wi‑Fi.<br>
Nothing to install on the phone. It runs in Safari or from your home screen.</p>

<p align="center">
<img src="docs/phone-touchpad.png" height="400" alt="Touchpad tab">
&nbsp;
<img src="docs/phone-player.png" height="400" alt="Player tab">
&nbsp;
<img src="docs/phone-screen.png" height="400" alt="Screen tab">
</p>
<p align="center"><img src="docs/phone-screen-landscape.png" width="640" alt="Screen tab in landscape"></p>
<p align="center"><img src="docs/pc-window.png" height="420" alt="PC window"></p>

## Features

**Touchpad**
- Slide to move, tap to click, hold for right‑click, hold then slide to drag, two fingers to scroll with momentum, two‑finger tap for right‑click.
- Volume, play / pause and Esc sit next to your thumb. Tab, Win, Ctrl, Alt, Shift, arrows and Enter are above the pad.
- Typing uses the iPhone keyboard with its own autocorrect, suggestions, swipe typing and dictation. Corrections are applied on the PC as you type. Turn autocorrect off with one tap for passwords and addresses.

**Player**
- Shows what Windows reports as playing (Spotify, browser video and more): cover, title, seek bar with end time, ±10 seconds, previous / next.
- PC volume and output device, a source picker when several apps play, and shuffle, repeat and speed when the app supports them.
- Full screen and subtitle keys (F and C) go to the active window.

**Screen**
- Full‑screen live view of the PC in portrait or landscape.
- Fingers are sent as real Windows touch input, or the screen can work like a touchpad.
- Pinch to zoom: the PC then streams only that region at full resolution, so small text stays sharp.

**Everything else**
- Shortcuts for editing, windows, the browser, media and F1–F12, plus a box for sending longer text.
- PC window with a QR code, connection status and event log. It lives in the system tray and can start with Windows.
- When the network supports it, the phone switches from the IP to `http://<pc-name>.local`, so the home‑screen shortcut survives IP changes.
- Turkish and English on both sides.
- Works only on your local network, and every link carries a random key.

## Quick start

1. Install [Python 3.10+](https://www.python.org/downloads/) and tick *Add python.exe to PATH*.
2. Double‑click **`build_exe.bat`** once to get a standalone `PC Remote.exe`, or run `python pc_remote.py`.
3. Scan the QR code with the iPhone camera, open the link in Safari, then **Share → Add to Home Screen**.

Touchpad and keyboard work with plain Python. The Screen tab needs `dxcam` and `opencv-python`, and the Player tab needs the `winrt-*` packages.
`build_exe.bat` puts them all into the exe; when you run the script directly, the window offers to install them.

`python pc_remote.py --console` runs without the window, `--debug` logs every touch and click.
Settings and the connection key are stored in `%APPDATA%\PC Remote`.
If Windows keeps showing an old icon after rebuilding, run **`fix_icon.bat`** next to the exe.

---

## Türkçe

iPhone'u aynı Wi‑Fi üzerinden Windows PC için touchpad, klavye, oynatıcı kumandası ve **canlı dokunmatik ekran** yapar. Telefona uygulama kurulmaz.

1. Python'u kur (python.org, *Add python.exe to PATH* işaretli).
2. **`build_exe.bat`**'a bir kez çift tıkla, `PC Remote.exe` oluşur. İstersen doğrudan `python pc_remote.py` de çalışır.
3. iPhone kamerasıyla QR'ı okut, linki Safari'de aç, sonra **Paylaş → Add to Home Screen**.

Dil, PC penceresinin altından ve telefonda Ayarlar'dan değişir.
