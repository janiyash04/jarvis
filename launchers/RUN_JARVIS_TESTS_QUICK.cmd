@echo off
title JARVIS quick tests
cd /d "%~dp0.."
venv\Scripts\python.exe check_keys.py
venv\Scripts\python.exe -m evals.run_evals --skip computer_use
echo.
echo Done. Results are in evals\results\latest.md
timeout /t 30
