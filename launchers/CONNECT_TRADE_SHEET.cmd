@echo off
REM One-time: connect the trade journal to a Google Sheet (only files JARVIS creates).
cd /d "%~dp0.."
venv\Scripts\python.exe -m trader sheets-connect
pause
