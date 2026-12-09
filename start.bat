@echo off
chcp 65001 >nul
title Ketab OCR 98 - Dashboard
cd /d "%~dp0"

rem Use an existing virtual environment if there is one: ..\.venv (the OCR project) or .venv (this folder).
set "PY="
if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if defined PY goto run

echo.
echo  First run: creating .venv and installing ketab-ocr. This happens once and needs internet.
echo.
where py >nul 2>nul
if not errorlevel 1 py -3 -m venv .venv
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if not exist ".venv\Scripts\python.exe" goto nopython
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
set "PY=%~dp0.venv\Scripts\python.exe"

:run
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
"%PY%" "%~dp0server.py" %*
echo.
pause
exit /b 0

:nopython
echo  [!] Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/
echo      and tick "Add python.exe to PATH" during setup, then run this file again.
pause
exit /b 1

:failed
echo  [!] Installing ketab-ocr failed. Check your internet connection and run this file again.
pause
exit /b 1
