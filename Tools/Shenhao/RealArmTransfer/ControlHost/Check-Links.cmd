@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
"Python\python.exe" -B -X utf8 control_host.py check
set "checkExit=%ERRORLEVEL%"
pause
exit /b %checkExit%
