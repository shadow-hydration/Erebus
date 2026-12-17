@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0libs\wizwalker;%~dp0libs\wizsprinter;%PYTHONPATH%"
if not exist .venv\Scripts\python.exe (echo .venv mancante & exit /b 1)
.venv\Scripts\python -m pip install -q pyinstaller pillow || exit /b 1
if not exist locales\en.json (echo locales\en.json mancante & exit /b 1)
if not exist locales\it.json (echo locales\it.json mancante & exit /b 1)
if not exist assets\icon.ico (echo assets\icon.ico mancante: eseguire scripts\make_logo.py ^<sorgente^> & exit /b 1)
.venv\Scripts\python -m PyInstaller --noconfirm --clean erebus.spec || exit /b 1
echo OK: dist\erebus\erebus.exe
