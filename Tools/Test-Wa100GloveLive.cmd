@echo off
setlocal
set "WA100_PYTHON=D:\Miniconda3\python.exe"
if not exist "%WA100_PYTHON%" set "WA100_PYTHON=python"
set "PYTHONPATH=%~dp0..\Logs\MuJoCo\u1-runtime;%PYTHONPATH%"
"%WA100_PYTHON%" -B -X utf8 "%~dp0..\Sim\MuJoCo\glove_live_check.py" %*
set "result=%errorlevel%"
if "%~1"=="" pause
exit /b %result%
