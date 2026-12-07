@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe evals\latency_profile.py
timeout /t 10
