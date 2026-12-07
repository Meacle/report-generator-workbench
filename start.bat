@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 轻工产品测试报告自动生成工作台 (SGS Report Workbench)

echo ==============================================================
echo     轻工产品测试报告自动生成工作台  一键启动 (8002)
echo ==============================================================
echo.

rem ---------- 1. 查找 Python 3.9+ ----------
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto have_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto have_python
goto no_python

:have_python
echo [1/3] 已找到 Python 环境
if exist "venv\Scripts\python.exe" goto have_venv
echo       首次运行：正在创建独立虚拟环境 venv，约需 10-30 秒……
%PY% -m venv venv
if errorlevel 1 goto venv_fail

:have_venv
set "VPY=venv\Scripts\python.exe"

rem ---------- 2. 安装依赖（仅在 requirements.txt 变动时执行） ----------
fc /b requirements.txt "venv\.installed_requirements" >nul 2>nul
if not errorlevel 1 goto deps_ok
echo [2/3] 正在安装依赖库，首次约需 1-2 分钟，请耐心等待……
"%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
if not errorlevel 1 goto deps_installed
echo       国内镜像连接失败，正在自动切换官方源重试……
"%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto pip_fail
:deps_installed
copy /y requirements.txt "venv\.installed_requirements" >nul
:deps_ok
echo [2/3] 依赖库已就绪

rem ---------- 3. 检查端口并启动服务 ----------
netstat -ano | findstr /r /c:"127.0.0.1:8002 .*LISTENING" >nul
if errorlevel 1 goto start_server
echo.
echo [提示] 端口 8002 已被占用，报告生成工作台可能已在后台运行，正在直接打开浏览器……
start "" http://127.0.0.1:8002
pause
exit /b 0

:start_server
echo [3/3] 正在启动工作台，浏览器将自动打开 http://127.0.0.1:8002
echo.
echo       *** 使用期间请保持本窗口开启；关闭本窗口即退出服务 ***
echo.
set "OPEN_BROWSER=http://127.0.0.1:8002"
"%VPY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8002 --timeout-keep-alive 300 --log-level warning
echo.
echo [错误] 工作台服务已停止。如上方有红色报错，请截图联系支持人员。
pause
exit /b 1

:no_python
echo [错误] 未检测到 Python 3.9 或更高版本。请安装 Python 3.11/3.12 并勾选 Add python.exe to PATH。
pause
exit /b 1

:venv_fail
echo [错误] 创建虚拟环境 venv 失败。请检查目录写入权限。
pause
exit /b 1

:pip_fail
echo [错误] 依赖库安装失败。请检查网络或代理设置后重试。
pause
exit /b 1
