@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_local_hub_windows.ps1"
if errorlevel 1 (
  echo.
  echo Local Hub installation did not complete. Read the error above.
  pause
)
