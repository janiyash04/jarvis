@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe -m evals.run_evals --only computer_use
timeout /t 20
