@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"Python\python.exe" -B -X utf8 control_host.py real
set "gatewayExit=%ERRORLEVEL%"
pause
exit /b %gatewayExit%
