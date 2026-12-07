# update_and_restart.ps1 -- 2026-10-09
# Stops JARVIS, installs anything missing from requirements.txt into its venv,
# runs the test suite, and starts JARVIS again.
param([switch]$RestartOnly)
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$vpy = Join-Path $Root "venv\Scripts\python.exe"

Write-Host "== Stopping JARVIS (cleanly)"
function Get-Jarvis {
    Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*$Root*main.py*" }
}
if (Get-Jarvis) {
    Set-Content -Path (Join-Path $Root ".stop_request") -Value "stop"
    for ($i = 0; $i -lt 20 -and (Get-Jarvis); $i++) { Start-Sleep -Seconds 1 }
    $left = Get-Jarvis
    if ($left) {
        Write-Host "JARVIS didn't exit in 20 s -- forcing it." -ForegroundColor Yellow
        foreach ($p in $left) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    }
    Remove-Item (Join-Path $Root ".stop_request") -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 1

if (-not $RestartOnly) {
Write-Host "== Installing requirements"
& $vpy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host "Some packages failed to install -- see above." -ForegroundColor Yellow }

Write-Host "== Tests"
& $vpy -m pytest -q
$ok = ($LASTEXITCODE -eq 0)
} else { $ok = $true }

Write-Host "== Starting JARVIS"
Start-Process -FilePath "wscript.exe" -ArgumentList "`"$Root\start_jarvis.vbs`""
if ($ok) { Write-Host "Done. Tests pass and JARVIS is starting." -ForegroundColor Green }
else { Write-Host "JARVIS is starting, but some tests failed -- see above." -ForegroundColor Yellow }
Start-Sleep -Seconds 8
