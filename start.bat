@echo off
rem Double-click to start CreditClarity. Close this window (or press Ctrl+C) to stop it.
cd /d "%~dp0"
title CreditClarity
rem stop any older copy still holding the port
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8070 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }"
rem open the browser a few seconds after the server starts
start "" /min powershell -NoProfile -Command "Start-Sleep 5; Start-Process 'http://127.0.0.1:8070'"
echo Starting CreditClarity at http://127.0.0.1:8070 ...
py -3.11 -W ignore -m app.main
pause
