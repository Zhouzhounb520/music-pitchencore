@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Create .venv and install the project first. See README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m guitar_practice studio
if errorlevel 1 pause
