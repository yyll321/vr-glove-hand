@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.."
set "PYTHONPATH=%CD%\Logs\MuJoCo\u1-runtime;%PYTHONPATH%"
set "PYTHON=D:\Miniconda3\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
echo 正在打开原版 MuJoCo 电流试验。F8 切换面板，F9 调节透明度，F10 切换通道。
"%PYTHON%" -B -X utf8 "Sim\MuJoCo\view_current.py" --current-ui %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" if "%~1"=="" pause
popd
exit /b %CODE%
