@echo off
chcp 65001 >nul
cd /d "%~dp0"
title PC Remote - fixing icon / ikon duzeltiliyor
if not exist "PC Remote.exe" (
  echo Put this file next to "PC Remote.exe" and run it again.
  pause
  exit /b 1
)
for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"`) do set "DESK=%%D"

echo [1/3] Closing PC Remote...
taskkill /F /IM "PC Remote.exe" >nul 2>&1
timeout /t 1 /nobreak >nul

echo [2/3] Updating desktop...
if exist "%DESK%\PC Remote.exe" (
  rem Replace the old copy on the desktop with the new version
  copy /y "PC Remote.exe" "%DESK%\PC Remote.exe" >nul
  echo     Replaced the old PC Remote.exe on the desktop.
) else (
  powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\PC Remote.lnk'); $s.TargetPath='%~dp0PC Remote.exe'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0PC Remote.exe,0'; $s.Save()"
  echo     Created a PC Remote shortcut on the desktop.
)

echo [3/3] Clearing the Windows icon cache (the taskbar disappears for a few seconds)...
taskkill /F /IM explorer.exe >nul 2>&1
timeout /t 1 /nobreak >nul
del /a /q "%LOCALAPPDATA%\IconCache.db" >nul 2>&1
del /a /q "%LOCALAPPDATA%\Microsoft\Windows\Explorer\iconcache_*.db" >nul 2>&1
start "" explorer.exe
timeout /t 2 /nobreak >nul
ie4uinit.exe -show >nul 2>&1

echo.
echo Done. If the old icon still shows, sign out and back in once.
pause
