@echo off
rem Jarvio testine aplinka: netikras LG televizorius narsykleje (tikras televizorius nelieciamas).
title JARVIS testine aplinka
cd /d "%~dp0"
set PY=python
if exist ".venv\Scripts\python.exe" set PY=.venv\Scripts\python.exe
"%PY%" -m jarvis.testenv %*
if not %errorlevel%==0 pause