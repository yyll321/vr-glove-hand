@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.."
set "PYTHONPATH=%CD%\Logs\MuJoCo\GloveVision\runtime;%CD%\Logs\MuJoCo\u1-runtime;%CD%\Sim\MuJoCo;%CD%\Tools"
set "PYTHON=D:\Miniconda3\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
"%PYTHON%" -B -X utf8 Tools\wa100_wearable_menu.py %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" pause
popd
exit /b %CODE%
