@echo off
rem Start InvTrack (backend + web app). Double-click, or run from a terminal.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-invtrack.ps1" %*
set RC=%ERRORLEVEL%
rem Keep the window open only when started by double-click (not from a terminal).
echo %cmdcmdline% | find /i "%~nx0" >nul && pause
exit /b %RC%
