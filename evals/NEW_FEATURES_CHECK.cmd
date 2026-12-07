@echo off
cd /d "%~dp0.."
venv\Scripts\python.exe evals\new_features_check.py
timeout /t 8
