@echo off
cd /d "%~dp0.."
powershell -NoProfile -Command "Get-Content -Raw -Encoding UTF8 relay\worker.js | Set-Clipboard"
start "" "https://dash.cloudflare.com/?to=/:account/workers/services/view/jarvis-relay/production/edit"
echo The new relay code is on your clipboard.
echo In the Cloudflare editor: click into worker.js, press Ctrl+A, Ctrl+V, then click Deploy.
pause
