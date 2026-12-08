@echo off
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo Install the environment first: powershell -File scripts\windows\install.ps1
  pause
  exit /b 1
)
start "T265 Recorder" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0t265_capture.py" --gui
