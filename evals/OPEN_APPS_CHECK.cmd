@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe evals\open_apps_check.py
timeout /t 5
