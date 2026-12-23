@echo off
rem Atsarginiu kopiju ir Gmail nustatymas klausimais (zr. README, skyrius „Atsargines kopijos“).
title JARVIS nustatymas
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -m jarvis.setup_wizard %*
pause
