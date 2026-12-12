@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

set "ROOT_DIR=%~dp0"
set "BACKEND_DIR=%ROOT_DIR%backend"
set "FRONTEND_DIST=%ROOT_DIR%frontend\dist\index.html"
set "VENV_DIR=%ROOT_DIR%.venv"
if "%LCM_HOST%"=="" set "HOST=127.0.0.1" else set "HOST=%LCM_HOST%"
if "%LCM_PORT%"=="" set "PORT=8000" else set "PORT=%LCM_PORT%"

echo ==================================================
echo   契盾 · 本地智能合同管理系统 (Windows 单机启动)
echo ==================================================

REM 若服务已在运行则直接打开浏览器
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 'http://%HOST%:%PORT%/api/v1/health'; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if %errorlevel%==0 (
  echo 服务已在 http://%HOST%:%PORT% 运行，正在为您打开浏览器...
  start "" "http://%HOST%:%PORT%"
  exit /b 0
)

REM 首次运行或前端尚未构建时，自动查找真实 Python 3.11+（规避 Windows Store 假 stub）并初始化
if not exist "%VENV_DIR%\Scripts\uvicorn.exe" goto :do_bootstrap
if not exist "%FRONTEND_DIST%" goto :do_bootstrap
goto :start_server

:do_bootstrap
echo [1/3] 首次运行：正在初始化 Python 虚拟环境并构建前端（耗时约 1-3 分钟）...
set "PY_CMD="
where py >nul 2>&1 && (
  py -3 -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>&1 && set "PY_CMD=py -3"
)
if "%PY_CMD%"=="" (
  where python >nul 2>&1 && (
    python -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>&1 && set "PY_CMD=python"
  )
)
if "%PY_CMD%"=="" (
  echo 错误：未检测到可用的 Python 3.11+，请先安装 Python 3.11 或 3.12（勾选 Add to PATH）后重试。
  echo 下载地址：https://www.python.org/downloads/
  pause
  exit /b 1
)
%PY_CMD% "%ROOT_DIR%scripts\bootstrap.py"
if errorlevel 1 (
  echo 初始化失败，请检查上方报错信息（如网络慢可先手动执行：python scripts\bootstrap.py --cn-mirror）。
  pause
  exit /b 1
)

:start_server
echo [2/3] 正在启动本地服务 http://%HOST%:%PORT% ...
start "" cmd /c "timeout /t 3 /nobreak >nul && start http://%HOST%:%PORT%"

echo [3/3] 服务已就绪（关闭本窗口即可停止服务）
cd /d "%BACKEND_DIR%"
"%VENV_DIR%\Scripts\uvicorn.exe" app.main:app --host %HOST% --port %PORT%
pause
