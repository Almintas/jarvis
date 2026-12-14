@echo off
rem Jarvis: serveris, balso klientas, savaiminis atnaujinimas ir atsargines kopijos viename lange.
rem Paleidimas kartu su Windows: zr. README, skyrius „Savaiminis atnaujinimas“.
title JARVIS - neuzdaryti
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
:start
"%PY%" -m jarvis.run %*
if %errorlevel%==3 goto start
if not %errorlevel%==0 pause
