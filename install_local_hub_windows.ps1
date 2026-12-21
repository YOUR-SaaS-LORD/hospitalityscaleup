$ErrorActionPreference = "Stop"
$Root = Join-Path $env:ProgramData "HospitalityScaleUp\LocalHub"
$Source = Split-Path -Parent $MyInvocation.MyCommand.Path
New-Item -ItemType Directory -Force -Path $Root | Out-Null
Copy-Item (Join-Path $Source "local_hub.py") $Root -Force
Copy-Item (Join-Path $Source "local_hub_requirements.txt") $Root -Force
Copy-Item (Join-Path $Source "local_hub.env") $Root -Force
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { throw "Install or update App Installer from Microsoft Store, then run this installer again." }
  winget install --id Python.Python.3.12 --exact --silent --accept-package-agreements --accept-source-agreements
}
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw "Python installation did not finish. Restart PowerShell and run this installer again." }
Push-Location $Root
try {
  py -3 -m venv "$Root\.venv"
  & "$Root\.venv\Scripts\python.exe" -m pip install --upgrade pip
  & "$Root\.venv\Scripts\python.exe" -m pip install -r "$Root\local_hub_requirements.txt"
  $Launcher = Join-Path $Root "start-local-hub.cmd"
  @(
    "@echo off",
    "cd /d `"$Root`"",
    "for /f `"usebackq delims=`" %%A in (`"$Root\local_hub.env`") do set `"%%A`"",
    "`"$Root\.venv\Scripts\python.exe`" `"$Root\local_hub.py`""
  ) | Set-Content -Encoding ASCII $Launcher
  $Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument ("/c `"`"$Launcher`"`"")
  $Trigger = New-ScheduledTaskTrigger -AtStartup
  $Principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
  Register-ScheduledTask -TaskName "HospitalityScaleUp Local Hub" -Action $Action -Trigger $Trigger -Principal $Principal -Force | Out-Null
  New-NetFirewallRule -DisplayName "HospitalityScaleUp Local Hub (Private LAN)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -Profile Private -ErrorAction SilentlyContinue | Out-Null
  Start-ScheduledTask -TaskName "HospitalityScaleUp Local Hub"
} finally { Pop-Location }
Write-Host "HospitalityScaleUp Local Hub installed with automatic startup." -ForegroundColor Green
Write-Host "LAN port 8765 is open only on the Windows Private network profile."
Write-Host "Secure HTTPS and automatic phone pairing still need to be configured before browser devices can use the hub."
Write-Host "Keep the installation ZIP private because it contains business credentials."
