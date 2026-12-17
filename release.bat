@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (echo .venv mancante & exit /b 1)
.venv\Scripts\python scripts\release.py %*
