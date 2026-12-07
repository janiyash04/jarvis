@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe evals\live_check.py
timeout /t 8
