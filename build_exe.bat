@echo off
chcp 65001 >nul
cd /d "%~dp0"
title PC Remote - building exe / exe hazirlaniyor
set PY=python
where python >nul 2>nul || set PY=py -3
%PY% --version >nul 2>nul || (echo Python not found / bulunamadi. Install from python.org and tick "Add python.exe to PATH". & pause & exit /b 1)

echo [1/3] Closing running PC Remote / acik PC Remote kapatiliyor...
taskkill /F /IM "PC Remote.exe" >nul 2>&1
timeout /t 1 /nobreak >nul

echo [2/3] Installing packages (first time takes a few minutes) / paketler kuruluyor...
%PY% -m pip install --upgrade pyinstaller dxcam opencv-python pystray pillow || goto failed
rem For the Player tab; if this fails only the now playing info is missing
set MEDIA=--collect-all winrt
%PY% -m pip install --upgrade winrt-runtime winrt-Windows.Media.Control winrt-Windows.Media winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams || set MEDIA=

echo [3/3] Building PC Remote.exe / olusturuluyor...
%PY% pc_remote.py --write-icon logo.ico || goto failed
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name "PC Remote" --icon logo.ico --collect-all dxcam %MEDIA% --hidden-import pystray._win32 pc_remote.py || goto failed

del /f /q "PC Remote.exe" >nul 2>&1
if exist "PC Remote.exe" (
  echo.
  echo Old "PC Remote.exe" could not be replaced, it may still be running. Quit it from the tray and run this again.
  pause
  exit /b 1
)
copy /y "dist\PC Remote.exe" "PC Remote.exe" >nul || goto failed
rmdir /s /q build dist 2>nul
del /q "PC Remote.spec" 2>nul
rem Refresh the Windows icon cache (so the old logo doesn't show)
ie4uinit.exe -ClearIconCache >nul 2>&1
ie4uinit.exe -show >nul 2>&1
echo.
echo Done / Hazir: "PC Remote.exe" is in this folder.
pause
exit /b 0

:failed
echo.
echo Something went wrong / bir hata oldu. See the messages above.
pause
exit /b 1
