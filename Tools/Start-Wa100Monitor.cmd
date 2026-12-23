@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.."
set "PYTHONPATH=%CD%\Logs\MuJoCo\u1-runtime;%PYTHONPATH%"
set "PYTHON=D:\Miniconda3\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
echo 正在启动灵巧手工作台，请保留本窗口。
"%PYTHON%" -B -X utf8 "Sim\MuJoCo\wa100_monitor.py" %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" pause
popd
exit /b %CODE%
