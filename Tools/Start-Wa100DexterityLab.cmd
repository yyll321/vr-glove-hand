@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0.."
set "PYTHONPATH=%CD%\Logs\MuJoCo\u1-runtime"
set "PYTHON=D:\Miniconda3\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
set "LAB=Sim\MuJoCo\dexterity_lab.py"
if not "%~1"=="" goto arguments

:menu
echo.
echo  WA100  /  MuJoCo 桌面实验
echo  1   夹持并旋转瓶盖
echo  2   固定轴滚笔
echo  3   拇食指间距与轻触
echo  4   拇指对掌和单指动作
echo  5   运行整套仿真验收
echo  6   重新拟合候选参数，保留固定程序
echo  7   导出预览图与动画
echo  0   退出
echo  观看时按空格暂停，关闭仿真窗口后返回。
choice /c 12345670 /n /m "请选择 1-7 或 0  "
if errorlevel 8 goto done
if errorlevel 7 goto render
if errorlevel 6 goto train
if errorlevel 5 goto test
if errorlevel 4 goto axes
if errorlevel 3 goto gap
if errorlevel 2 goto pen
if errorlevel 1 goto cap
goto done
:cap
set "ARGS=--view cap"
goto run
:pen
set "ARGS=--view pen"
goto run
:gap
set "ARGS=--view gap"
goto run
:axes
set "ARGS=--view axes"
goto run
:test
set "ARGS="
goto run
:train
set "ARGS=--fit"
goto run
:render
set "ARGS=--preview"
:run
"%PYTHON%" -B -X utf8 "%LAB%" %ARGS%
if "%errorlevel%"=="2" echo 有工况未通过，详见 Logs\MuJoCo\DexterityLab\report.json
goto menu

:arguments
"%PYTHON%" -B -X utf8 "%LAB%" %*
set "RESULT=%errorlevel%"
popd
exit /b %RESULT%
:done
popd
exit /b 0
