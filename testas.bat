@echo off
rem Jarvio testine aplinka narsykleje: tikras LG televizorius (testas.bat --fake - netikras).
title JARVIS testine aplinka
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -m jarvis.testenv %*
if not %errorlevel%==0 pause