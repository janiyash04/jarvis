@echo off
REM Double-click: stop JARVIS, install missing packages, run tests, start JARVIS.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\scripts\update_and_restart.ps1"
