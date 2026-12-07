@echo off
powershell -NoProfile -Command "Get-Content -Raw -Encoding UTF8 '%~dp0..\relay\worker.js' | Set-Clipboard"
