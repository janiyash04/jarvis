@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe evals\search_check.py
timeout /t 5
