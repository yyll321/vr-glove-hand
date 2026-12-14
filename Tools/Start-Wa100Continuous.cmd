@echo off
setlocal
set "WA100_ROOT=%~dp0.."
set "WA100_PYTHON=D:\Miniconda3\python.exe"
if not exist "%WA100_PYTHON%" set "WA100_PYTHON=python"
set "WA100_RUNTIME=%WA100_ROOT%\Logs\MuJoCo\u1-runtime"
if defined PYTHONPATH (
    set "PYTHONPATH=%WA100_RUNTIME%;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%WA100_RUNTIME%"
)

echo Starting WA100 continuous mapping. Keep this window open. Press Ctrl+C to stop.
"%WA100_PYTHON%" -B "%WA100_ROOT%\Sim\MuJoCo\object_bridge.py" --continuous-retarget --viewer %*
if errorlevel 1 (
    echo WA100 could not start or stopped with an error. Check the message above.
    if "%~1"=="" pause
    exit /b 1
)
