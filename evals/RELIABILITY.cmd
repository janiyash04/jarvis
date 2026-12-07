@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe evals\reliability_check.py
timeout /t 5
