@echo off
REM Double-click: restart JARVIS (no installs, no tests).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\scripts\update_and_restart.ps1" -RestartOnly
