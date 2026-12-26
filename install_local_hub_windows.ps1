$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-File",("`"" + $PSCommandPath + "`""))
  exit
}
$ErrorActionPreference = "Stop"
$Root = Join-Path $env:ProgramData "Sellence\LocalHub"
$Source = Split-Path -Parent $MyInvocation.MyCommand.Path
$CaddyRoot = Join-Path $env:windir "System32\config\systemprofile\AppData\Roaming\Caddy\pki\authorities\local\root.crt"
New-Item -ItemType Directory -Force -Path $Root | Out-Null
Copy-Item (Join-Path $Source "local_hub.py") $Root -Force
Copy-Item (Join-Path $Source "customer_menu.html") $Root -Force
Copy-Item (Join-Path $Source "local_hub_requirements.txt") $Root -Force
Copy-Item (Join-Path $Source "local_hub.env") $Root -Force
$EnvFile = Join-Path $Root "local_hub.env"
$envLines = Get-Content $EnvFile
$envLines = $envLines | Where-Object { $_ -notmatch "^SELLENCE_HUB_(HOST|ROOT_CERT|LAN_HOSTNAME)=" }
$envLines += "SELLENCE_HUB_HOST=127.0.0.1"
$envLines += "SELLENCE_HUB_LAN_HOSTNAME=sellence-hub.local"
$envLines += "SELLENCE_HUB_ROOT_CERT=$CaddyRoot"
$envLines | Set-Content -Encoding ASCII $EnvFile
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { throw "Install or update App Installer from Microsoft Store, then run this installer again." }
  winget install --id Python.Python.3.12 --exact --silent --accept-package-agreements --accept-source-agreements
  $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")
}
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw "Python installation did not finish. Restart Windows and run this installer again." }
if (-not (Get-Command caddy -ErrorAction SilentlyContinue)) {
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { throw "Windows Package Manager is required to install Caddy HTTPS." }
  winget install --id CaddyServer.Caddy --exact --silent --accept-package-agreements --accept-source-agreements
  $env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")
}
$Caddy = Get-Command caddy -ErrorAction SilentlyContinue
if (-not $Caddy) { throw "Caddy installation did not finish. Restart PowerShell and run this installer again." }
$CaddyExe = Join-Path $Root "caddy.exe"
Copy-Item $Caddy.Source $CaddyExe -Force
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
  $Caddyfile = Join-Path $Root "Caddyfile"
  @(
    "{",
    "    admin off",
    "}",
    "http://sellence-hub.local {",
    "    @customer path / /menu /api/public/menu /api/v1/orders",
    "    reverse_proxy @customer 127.0.0.1:8765",
    "    @root path /setup/root.crt",
    "    reverse_proxy @root 127.0.0.1:8765",
    "    respond `"Not found.`" 404",
    "}",
    "https://sellence-hub.local {",
    "    tls internal",
    "    reverse_proxy 127.0.0.1:8765",
    "}"
  ) | Set-Content -Encoding ASCII $Caddyfile
  $HubAction = New-ScheduledTaskAction -Execute "$env:ComSpec" -Argument ('/c "' + $Launcher + '"' )
  $CaddyAction = New-ScheduledTaskAction -Execute $CaddyExe -Argument ("run --config `"$Caddyfile`" --adapter caddyfile")
  $Trigger = New-ScheduledTaskTrigger -AtStartup
  $Principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
  Register-ScheduledTask -TaskName "Sellence Local Hub" -Action $HubAction -Trigger $Trigger -Principal $Principal -Force | Out-Null
  Register-ScheduledTask -TaskName "Sellence Local Hub HTTPS" -Action $CaddyAction -Trigger $Trigger -Principal $Principal -Force | Out-Null
  Get-NetFirewallRule -DisplayName "Sellence Local Hub mDNS" -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
  New-NetFirewallRule -DisplayName "Sellence Local Hub mDNS" -Direction Inbound -Action Allow -Protocol UDP -LocalPort 5353 -Profile Any -RemoteAddress "LocalSubnet,224.0.0.251" | Out-Null
  foreach ($port in @(80,443)) {
    Get-NetFirewallRule -DisplayName "Sellence Local Hub HTTPS $port" -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule -DisplayName "Sellence Local Hub HTTPS $port" -Direction Inbound -Action Allow -Protocol TCP -LocalPort $port -Profile Any -RemoteAddress LocalSubnet | Out-Null
  }
  Start-ScheduledTask -TaskName "Sellence Local Hub"
  Start-ScheduledTask -TaskName "Sellence Local Hub HTTPS"
  Start-Sleep -Seconds 8
  & curl.exe -k --resolve "sellence-hub.local:443:127.0.0.1" "https://sellence-hub.local/health" | Out-Null
  for ($i=0; $i -lt 30 -and -not (Test-Path $CaddyRoot); $i++) { Start-Sleep -Seconds 2 }
  if (-not (Test-Path $CaddyRoot)) { throw "Caddy HTTPS started, but its local root certificate was not created. Check the HTTPS scheduled task." }
  certutil.exe -addstore -f Root $CaddyRoot | Out-Null
} finally { Pop-Location }
Write-Host ""
Write-Host "Sellence Local Hub and HTTPS are installed." -ForegroundColor Green
Write-Host "Staff hub address: https://sellence-hub.local"
Write-Host "Customer menu (no certificate installation needed): http://sellence-hub.local/menu"
Write-Host "Automatic startup is configured for both hub and HTTPS."
Write-Host "On each phone or other computer, join the same Wi-Fi and open http://sellence-hub.local/setup/root.crt to install the CA certificate once."
Write-Host "Then scan the customer or department QR code on the admin Local Hub page."
Write-Host "The certificate installation on phones requires the device owner to approve the OS security prompt."
Write-Host "Keep the setup ZIP private because it contains business credentials."
