@echo off
setlocal
cd /d "%~dp0"
if not exist Caddyfile (
  echo Missing Caddyfile. Copy Caddyfile.example and replace its hostname first.
  pause
  exit /b 1
)
where caddy >nul 2>nul
if errorlevel 1 (
  echo Caddy was not found in PATH. Install Caddy and reopen this window.
  pause
  exit /b 1
)
caddy run --config Caddyfile --adapter caddyfile
pause
