@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  start "" http://127.0.0.1:8765
  python app.py
) else (
  start "" http://127.0.0.1:8765
  py -3 app.py
)
pause
