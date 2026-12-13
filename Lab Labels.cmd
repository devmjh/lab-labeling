@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Install the Python environment as described in README.md first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" deluxe_label.py --gui
