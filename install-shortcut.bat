@echo off
rem Sukuria JARVIS nuorodas su ikona (darbalaukis, Start meniu, Ctrl+Alt+J). Zr. README, skyrius „Paleidimas vienu paspaudimu“.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\install-shortcut.ps1" %*
pause
