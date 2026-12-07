@echo off
title Reconnect Jarvis to Google
cd /d "%~dp0.."
echo A browser window will open. Sign in with your Google account and click Allow.
venv\Scripts\python.exe -c "import google_services as g; g._get_credentials(); print('Google is connected.')"
timeout /t 15
