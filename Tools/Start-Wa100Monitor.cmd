@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.."
set "PYTHONPATH=%CD%\Logs\MuJoCo\u1-runtime;%PYTHONPATH%"
set "PYTHON=D:\Miniconda3\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
echo 正在启动 MuJoCo 灵巧手工作台，加载右手原始模型。
"%PYTHON%" -B -X utf8 "Sim\MuJoCo\wa100_monitor.py" %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" if "%~1"=="" pause
popd
exit /b %CODE%
