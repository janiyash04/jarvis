# move_off_onedrive.ps1 -- ROADMAP Tier 0.1 + 0.2 (2026-10-08)
#
# Copies JARVIS out of OneDrive to C:\dev\jarvis, builds a fresh venv there,
# installs requirements, runs the test suite, and re-points the Windows
# Startup launcher if you had one. The OneDrive copy is NOT deleted -- once
# you've confirmed the new one works, delete it yourself.
#
# Run from PowerShell:
#   powershell -ExecutionPolicy Bypass -File "C:\Users\janiy\OneDrive\Desktop\jarvis\scripts\move_off_onedrive.ps1"

param([string]$Destination = "C:\dev\jarvis")

$ErrorActionPreference = "Stop"
$Source = Split-Path -Parent $PSScriptRoot

Write-Host "== JARVIS: $Source  ->  $Destination"

# 1. Refuse to copy a live database: JARVIS must not be running.
$running = Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*jarvis*main.py*" }
if ($running) {
    Write-Host "JARVIS is running (PID $($running.ProcessId -join ', ')). Quit it from the tray icon, then run this again." -ForegroundColor Yellow
    exit 1
}

# 2. Copy everything except the broken venv, caches and leftovers.
if (Test-Path "$Destination\main.py") {
    Write-Host "$Destination already has JARVIS in it -- refusing to overwrite. Pick another -Destination or remove it first." -ForegroundColor Yellow
    exit 1
}
New-Item -ItemType Directory -Force -Path $Destination | Out-Null
robocopy $Source $Destination /E /R:1 /W:1 /NFL /NDL /NP `
    /XD venv _to_delete __pycache__ .pytest_cache "Jarvis_ui - Copy" "voices - Copy" "# JARVIS Project Analysis - Copy" `
    /XF *.zip | Out-Host
if ($LASTEXITCODE -ge 8) { Write-Host "robocopy failed ($LASTEXITCODE)" -ForegroundColor Red; exit 1 }

# 3. Fresh venv (Python 3.12) + requirements.
Set-Location $Destination
$py = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
if (-not (Test-Path $py)) { $py = "py"; $pyArgs = @("-3.12") } else { $pyArgs = @() }
& $py @pyArgs -m venv venv
if ($LASTEXITCODE -ne 0) { Write-Host "Couldn't create the venv." -ForegroundColor Red; exit 1 }
$vpy = "$Destination\venv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip
& $vpy -m pip install -r requirements.txt -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { Write-Host "Some packages failed to install -- read the error above (JARVIS still falls back gracefully for optional ones)." -ForegroundColor Yellow }

# 4. Verify.
& $vpy -m compileall -q . -x "(venv|_to_delete)" | Out-Null
& $vpy -m pytest -q
$testsOk = ($LASTEXITCODE -eq 0)

# 5. Pre-download the offline wake-word model (one time).
& $vpy -c "import openwakeword; openwakeword.utils.download_models(model_names=['hey_jarvis'])" 2>$null

# 6. Re-point Start-with-Windows if it was on.
$status = & $vpy -c "from release import StartupManager; print(StartupManager().status().enabled)"
if ($status -eq "True") {
    & $vpy scripts\install_startup.py --install-root $Destination
}

Write-Host ""
if ($testsOk) { Write-Host "Done. Tests pass." -ForegroundColor Green } else { Write-Host "Copied and installed, but some tests failed -- see above." -ForegroundColor Yellow }
Write-Host "Start JARVIS from: $Destination\start_jarvis.vbs"
Write-Host "When you're happy with it, delete the OneDrive copy: $Source"
