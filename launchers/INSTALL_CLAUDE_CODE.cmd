@echo off
title Install Claude Code (for Jarvis skills)
echo This installs Claude Code, Anthropic's command-line Claude, using the official installer.
echo Jarvis uses it in the background to write and fix app skills.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://claude.ai/install.ps1 | iex"
echo.
echo Now sign in: a browser window opens. Log in with your Claude account, then type /exit.
if exist "%USERPROFILE%\.local\bin\claude.exe" ("%USERPROFILE%\.local\bin\claude.exe") else (claude)
echo.
echo Done. Restart Jarvis (launchers\RESTART_JARVIS) so it finds Claude Code.
pause
