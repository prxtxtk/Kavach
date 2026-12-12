@echo off
rem Start the Kavach server (HTTPS on :8443, certificate help on :8080). Double-click to run; close this window to stop.
title Kavach server
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment not found. Run setup first ^(see README.md^).
  pause
  exit /b 1
)
echo Starting Kavach... open https://localhost:8443/ in your browser once it is ready.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
echo.
echo Kavach server stopped.
pause
