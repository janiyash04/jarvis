@echo off
REM Start the real Jarvis and close any old copy that is running.
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0..\scripts\start_real_jarvis.ps1"
