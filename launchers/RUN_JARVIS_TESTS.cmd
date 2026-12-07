@echo off
title JARVIS tests
cd /d "%~dp0.."
venv\Scripts\python.exe -m evals.run_evals %*
echo.
echo Done. Results are in evals\results\latest.md
timeout /t 30
