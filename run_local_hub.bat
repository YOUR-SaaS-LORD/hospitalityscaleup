@echo off
setlocal
cd /d "%~dp0"
if not exist local_hub.env (
  echo Missing local_hub.env. Copy local_hub.env.example and configure it first.
  pause
  exit /b 1
)
for /f "usebackq eol=# tokens=1,* delims==" %%A in ("local_hub.env") do (
  if not "%%A"=="" set "%%A=%%B"
)
python -m pip install -r local_hub_requirements.txt
if errorlevel 1 (
  echo Dependency installation failed.
  pause
  exit /b 1
)
python local_hub.py
pause
