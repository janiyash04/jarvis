@echo off
title JARVIS system check
cd /d "%~dp0.."
venv\Scripts\python.exe evals\system_check.py
timeout /t 15
