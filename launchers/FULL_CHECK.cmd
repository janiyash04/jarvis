@echo off
title JARVIS full check
cd /d "%~dp0.."
echo [1/2] System check (about 2 minutes)...
venv\Scripts\python.exe evals\system_check.py > evals\results\system_check_console.txt 2>&1
echo [2/2] Behaviour tests (about 25 minutes, Jarvis will use the screen near the end)...
venv\Scripts\python.exe -m evals.run_evals
echo.
echo Done. Starting Jarvis...
start "" wscript.exe "%~dp0..\start_jarvis.vbs"
timeout /t 15
