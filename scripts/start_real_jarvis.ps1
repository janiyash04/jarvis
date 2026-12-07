# Starts the REAL Jarvis (C:\dev\jarvis) and closes any old copy that is running
# from another folder (e.g. the OneDrive Desktop copy) -- 2026-10-30.
$Root = Split-Path -Parent $PSScriptRoot
$procs = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*main.py*" }
$old  = $procs | Where-Object { $_.CommandLine -notlike "*$Root*" }
foreach ($p in $old) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
$real = $procs | Where-Object { $_.CommandLine -like "*$Root*" }
if (-not $real) { Start-Process wscript.exe -ArgumentList "`"$Root\start_jarvis.vbs`"" }
